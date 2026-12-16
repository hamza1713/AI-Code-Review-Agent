"""Step 2: only defensible findings are posted.

Model-only claims must survive an adversarial verifier that sees the real code;
scanner evidence is never put to a model vote; the security stage can use a
stronger model; signature-change checks skip test modules.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from code_review_agent.crews.code_review_crew.adversarial_verifier import (
    AdversarialVerifier,
)
from code_review_agent.llm_factory import LLMResponse
from code_review_agent.models import ReviewAPIResponse, SastFinding
from code_review_agent.review_policy import apply_finding_policy

DIFF = """diff --git a/src/werkzeug/datastructures/file_storage.py b/src/werkzeug/datastructures/file_storage.py
--- a/src/werkzeug/datastructures/file_storage.py
+++ b/src/werkzeug/datastructures/file_storage.py
@@ -110,3 +110,3 @@ class FileStorage:
         if isinstance(dst, (str, os.PathLike)):
-            dst = open(dst, "wb")
+            with open(dst, "wb") as fh:
                 close_dst = True
"""
SOURCE = "import os\n" + "\n" * 108 + '        if isinstance(dst, (str, os.PathLike)):\n            with open(dst, "wb") as fh:\n                close_dst = True\n'


def _finding(description, rule="CREW-ADVISORY-001", source="llm-crew", line=111, **extra):
    data = {
        "rule_id": rule,
        "cwe": "",
        "category": "QUALITY",
        "name": description[:50],
        "description": description,
        "severity": "HIGH",
        "file_path": "src/werkzeug/datastructures/file_storage.py",
        "line_number": line,
        "snippet": 'with open(dst, "wb") as fh:',
        "fix_recommendation": "Import os at module level before using os.PathLike here.",
        "analyzer_source": source,
    }
    data.update(extra)
    return SastFinding(**data)


def _llm(evaluations):
    llm = MagicMock()
    llm.call_response.return_value = LLMResponse(
        text=json.dumps({"evaluations": evaluations}), model="gemini/test"
    )
    return llm


# ── 2a: verifier ─────────────────────────────────────────────────────────────


def test_verdicts_are_per_finding_even_when_rule_ids_are_shared():
    hallucination = _finding("NameError: os is not imported in this module")
    real = _finding("Opening dst without closing it leaks a file handle on error")
    llm = _llm(
        [
            {"id": "F1", "verdict": "REFUTED", "reason": "os is imported on line 1"},
            {"id": "F2", "verdict": "AGREED", "reason": "handle leaks if write raises"},
        ]
    )
    AdversarialVerifier(llm=llm).verify_findings(DIFF, [hallucination, real])
    assert hallucination.evidence_provenance["consensus"] == "ADVERSARIAL_DIVERGENCE"
    assert real.evidence_provenance["consensus"] == "CONSENSUS_AGREED"


def test_ambiguous_legacy_rule_id_verdict_is_not_applied_to_every_finding():
    a, b = _finding("claim a"), _finding("claim b")
    llm = _llm([{"rule_id": "CREW-ADVISORY-001", "verdict": "REFUTED", "reason": "x"}])
    AdversarialVerifier(llm=llm).verify_findings(DIFF, [a, b])
    assert {a.evidence_provenance["consensus"], b.evidence_provenance["consensus"]} == {"UNVERIFIED"}


def test_unanswered_findings_and_unreachable_verifier_are_unverified():
    a, b = _finding("claim a"), _finding("claim b")
    AdversarialVerifier(llm=_llm([{"id": "F1", "verdict": "AGREED"}])).verify_findings(DIFF, [a, b])
    assert (a.evidence_provenance["consensus"], b.evidence_provenance["consensus"]) == (
        "CONSENSUS_AGREED",
        "UNVERIFIED",
    )
    broken = MagicMock()
    broken.call_response.side_effect = RuntimeError("HTTP 503")
    c = _finding("claim c")
    verifier = AdversarialVerifier(llm=broken)
    verifier.verify_findings(DIFF, [c])
    assert c.evidence_provenance["consensus"] == "UNVERIFIED"
    assert "503" in verifier.last_error


def test_verifier_sees_the_real_code_around_the_flagged_line():
    llm = _llm([{"id": "F1", "verdict": "REFUTED"}])
    finding = _finding("NameError: os is not imported")
    AdversarialVerifier(llm=llm).verify_findings(
        DIFF, [finding], sources={finding.file_path: SOURCE}
    )
    prompt = llm.call_response.call_args.args[0][0]["content"]
    assert ">  111 |             with open(dst" in prompt
    assert "ID: F1" in prompt


def test_default_verifier_model_is_the_configured_review_model(monkeypatch):
    monkeypatch.delenv("SECONDARY_REVIEW_MODEL", raising=False)
    monkeypatch.delenv("REVIEW_MODEL", raising=False)
    monkeypatch.setenv("LLM_MODEL", "gemini/gemini-3.8-flash")
    assert AdversarialVerifier().verifier_model_name == "gemini/gemini-3.8-flash"
    monkeypatch.setenv("SECONDARY_REVIEW_MODEL", "gemini/gemini-3.6-flash")
    assert AdversarialVerifier().verifier_model_name == "gemini/gemini-3.6-flash"


# ── policy ───────────────────────────────────────────────────────────────────


def _policy(findings):
    response = ReviewAPIResponse(
        verdict="COMMENT", confidence_score=60, summary="s", reviewed_diff=DIFF, findings=findings
    )
    apply_finding_policy(response)
    return {f.fingerprint[0]: f for f in response.findings}


def test_policy_posts_only_verifier_approved_model_findings():
    base = {"fingerprint": "a" * 16}
    agreed = _finding("Handle leaks when write raises an exception", **base)
    agreed.evidence_provenance["consensus"] = "CONSENSUS_AGREED"
    refuted = _finding("NameError: os missing", fingerprint="b" * 16)
    refuted.evidence_provenance["consensus"] = "ADVERSARIAL_DIVERGENCE"
    unverified = _finding("Handle may leak on exception paths", fingerprint="c" * 16)
    unverified.evidence_provenance["consensus"] = "UNVERIFIED"
    verifier_off = _finding("Handle may leak on exception paths too", fingerprint="d" * 16)
    scanner = _finding(
        "Bandit flagged open() usage that raises on error", source="bandit", fingerprint="e" * 16
    )
    scanner.evidence_provenance["consensus"] = "ADVERSARIAL_DIVERGENCE"
    result = _policy([agreed, refuted, unverified, verifier_off, scanner])
    assert result["a"].publication_status == "ELIGIBLE"
    assert "REFUTED_BY_VERIFIER" in result["b"].publication_reasons
    assert "UNVERIFIED_MODEL_FINDING" in result["c"].publication_reasons
    assert result["d"].publication_status == "WITHHELD"  # no affirmative verification
    assert "REFUTED_BY_VERIFIER" not in result["e"].publication_reasons  # scanners never vetoed


@pytest.mark.parametrize("consensus", ["UNKNOWN", "CONSENSUS_AGREED"])
def test_unknown_or_disabled_verification_cannot_publish(monkeypatch, consensus):
    monkeypatch.setenv("REVIEW_ENABLE_ADVERSARIAL_VERIFIER", str(consensus == "UNKNOWN"))
    finding = _finding("Handle leaks when write raises an exception", fingerprint="a" * 16)
    finding.evidence_provenance["consensus"] = consensus
    assert "UNVERIFIED_MODEL_FINDING" in _policy([finding])["a"].publication_reasons


def test_duplicate_verifier_answers_do_not_authorize_publication():
    finding = _finding("Handle leaks when write raises an exception")
    llm = _llm([{"id": "F1", "verdict": "REFUTED"}, {"id": "F1", "verdict": "AGREED"}])
    AdversarialVerifier(llm=llm).verify_findings(DIFF, [finding])
    assert finding.evidence_provenance["consensus"] == "UNVERIFIED"


@pytest.mark.parametrize("failure", ["init", "partial", "unanswered"])
def test_failed_or_incomplete_verifier_does_not_reuse_agreement(monkeypatch, failure):
    from code_review_agent.main import PRCodeReviewFlow

    monkeypatch.setenv("REVIEW_ENABLE_ADVERSARIAL_VERIFIER", "true")
    flow = PRCodeReviewFlow()
    flow.state.pr_content = DIFF
    flow.state.review_result = {"verdict": "COMMENT", "confidence": 70, "findings": "x"}
    flow.state.sast_findings = [_finding(
        "Handle leaks when write raises an exception", rule="CREW-ADVISORY-001",
        evidence_provenance={"consensus": "CONSENSUS_AGREED"},
    )]

    def verify(self, raw_diff, findings, **kwargs):
        if failure == "partial":
            findings[0].evidence_provenance["consensus"] = "CONSENSUS_AGREED"
            raise RuntimeError("interrupted")
        return findings

    if failure == "init":
        monkeypatch.setattr(AdversarialVerifier, "__init__", MagicMock(side_effect=RuntimeError))
    monkeypatch.setattr(AdversarialVerifier, "verify_findings", verify)
    flow.make_final_decision()
    assert flow.state.findings[0].evidence_provenance["consensus"] == "UNVERIFIED"
    if failure == "unanswered":
        consensus = flow.state.ai_threat_audit["consensus"]
        assert consensus["agreement_score"] == 0 and consensus["status"] == "UNVERIFIED"
    else:
        assert flow.state.analyzer_status["adversarial_verifier"] == "FAILED"


# ── flow wiring ──────────────────────────────────────────────────────────────


def test_flow_sends_only_model_findings_to_the_verifier_by_default(monkeypatch):
    from code_review_agent.main import PRCodeReviewFlow

    monkeypatch.delenv("REVIEW_ENABLE_ADVERSARIAL_VERIFIER", raising=False)
    flow = PRCodeReviewFlow()
    flow.state.pr_content = DIFF
    flow.state.review_result = {"verdict": "COMMENT", "confidence": 70, "findings": "x"}
    flow.state.sast_findings = [
        _finding("Model claim about the file handle leaking on exception", rule="CREW-ADVISORY-001",
                 evidence_provenance={"why": "kept why", "anchor": "UNANCHORED"}),
        # A different file: the reconciler clusters nearby lines into one corroborated finding.
        _finding("Bandit: open() of a user path", rule="BANDIT-B108", source="bandit", file_path="src/other.py"),
    ]
    seen = []

    def fake_verify(self, raw_diff, findings, **kwargs):
        seen.extend(findings)
        for f in findings:
            f.evidence_provenance["consensus"] = "CONSENSUS_AGREED"
        return findings

    with patch.object(AdversarialVerifier, "verify_findings", fake_verify):
        flow.make_final_decision()
    assert seen and all(f.analyzer_source == "llm-crew" for f in seen)
    assert flow.state.analyzer_status["adversarial_verifier"] == "COMPLETED"
    # Provenance from the crew parser survives reconciliation.
    model = next(f for f in flow.state.findings if f.analyzer_source == "llm-crew")
    assert model.evidence_provenance.get("why") == "kept why"
    assert model.evidence_provenance.get("anchor") == "UNANCHORED"


def test_flow_skips_verifier_without_model_findings(monkeypatch):
    from code_review_agent.main import PRCodeReviewFlow

    monkeypatch.delenv("REVIEW_ENABLE_ADVERSARIAL_VERIFIER", raising=False)
    flow = PRCodeReviewFlow()
    flow.state.pr_content = DIFF
    flow.state.review_result = {"verdict": "COMMENT", "confidence": 70, "findings": "x"}
    flow.state.sast_findings = [_finding("Bandit finding", rule="BANDIT-B108", source="bandit")]
    with patch.object(AdversarialVerifier, "verify_findings") as verify:
        flow.make_final_decision()
    verify.assert_not_called()
    assert flow.state.analyzer_status["adversarial_verifier"] == "SKIPPED_NO_MODEL_FINDINGS"


# ── 2c: security model ───────────────────────────────────────────────────────


def test_security_stage_uses_stronger_model_backed_by_review_model(monkeypatch):
    from code_review_agent.crews.code_review_crew.crew import CodeReviewCrew
    from code_review_agent.llm_factory import FallbackProviderLLM, ProviderLLM

    monkeypatch.setenv("LLM_MODEL", "gemini/gemini-3.1-flash-lite")
    monkeypatch.delenv("LLM_FALLBACK_MODEL", raising=False)
    monkeypatch.setenv("SECURITY_REVIEW_MODEL", "gemini/gemini-3.8-pro")
    crew = CodeReviewCrew()
    security = crew._get_llm("review_security")
    other = crew._get_llm("analyze_code_quality")
    assert isinstance(security, FallbackProviderLLM)
    assert security.primary.model == "gemini/gemini-3.8-pro"
    assert security.fallback is other and type(other) is ProviderLLM
    assert other.model == "gemini/gemini-3.1-flash-lite"


def test_security_model_unset_uses_one_llm(monkeypatch):
    from code_review_agent.crews.code_review_crew.crew import CodeReviewCrew

    monkeypatch.delenv("SECURITY_REVIEW_MODEL", raising=False)
    crew = CodeReviewCrew()
    assert crew._get_llm("review_security") is crew._get_llm("summarize_findings")


def test_security_model_enters_profile_only_when_set(monkeypatch):
    from code_review_agent.reviewer_profile import build_profile

    monkeypatch.delenv("SECURITY_REVIEW_MODEL", raising=False)
    unset = build_profile()
    assert "security_review_model" not in unset.configuration
    monkeypatch.setenv("SECURITY_REVIEW_MODEL", "gemini/gemini-3.8-pro")
    with_model = build_profile()
    assert with_model.configuration["security_review_model"] == "gemini/gemini-3.8-pro"
    assert with_model.profile_id != unset.profile_id


# ── 2d: signature checks ─────────────────────────────────────────────────────


def _sig_diff(path):
    return (
        f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
        "@@ -1,2 +1,2 @@\n-def check(x):\n+def check(x, tolerance):\n     return x\n"
    )


@pytest.mark.parametrize(
    "path, flagged",
    [("testing/python/approx.py", False), ("tests/test_api.py", False), ("src/api.py", True)],
)
def test_signature_change_rule_skips_test_modules(path, flagged):
    from code_review_agent.tools.ast_security_scanner import ASTSecurityScanner

    rules = {f.rule_id for f in ASTSecurityScanner.scan_diff(_sig_diff(path))}
    assert ("ARCH-SIG-001" in rules) is flagged
