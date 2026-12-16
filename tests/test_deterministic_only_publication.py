"""When only the AI layer fails, scanner findings are still posted (never an approval).

Owner decision (2026-12-03): on real PRs a provider 429 withheld every finding,
including correct deterministic ones. Now: if every deterministic stage completed
and only model-layer stages failed, scanner findings are posted with an
"AI review unavailable" note, model-only findings stay withheld, the verdict
stays non-approving, and anything else incomplete keeps the old behaviour.
"""

from __future__ import annotations

import pytest

from code_review_agent.models import ReviewAPIResponse, SastFinding
from code_review_agent.review_policy import (
    DETERMINISTIC_ONLY_NOTE,
    advisory_summary,
    apply_finding_policy,
    deterministic_only_publication,
)

DIFF = """diff --git a/app/q.py b/app/q.py
--- a/app/q.py
+++ b/app/q.py
@@ -1,2 +1,2 @@
 def q(args, conditions=""):
-    conditions += " and x = %s"
+    conditions += " and " + args.get("filter")
"""
LINE = 2
CODE = 'conditions += " and " + args.get("filter")'

COMPLETE = {
    "source_coverage": "COMPLETED",
    "ast": "COMPLETED",
    "patterns": "COMPLETED_HEURISTIC",
    "bandit": "COMPLETED",
    "ruff": "COMPLETED",
    "static_analysis": "COMPLETED",
    "synthesis": "COMPLETED",
    "semgrep": "SKIPPED_OPTIONAL_UNAVAILABLE",
}


def _finding(source, fingerprint):
    return SastFinding(
        rule_id="SEC-SQLI-003" if source != "llm-crew" else "CREW-ADVISORY-001",
        cwe="CWE-89",
        category="SECURITY",
        name="SQL fragment",
        description="Clause built from a dynamic value becomes part of the executed query.",
        severity="HIGH",
        file_path="app/q.py",
        line_number=LINE,
        snippet=CODE,
        fix_recommendation="Use bound parameters and an allow-list of columns instead.",
        analyzer_source=source,
        fingerprint=fingerprint,
    )


def _response(statuses, complete=False):
    return ReviewAPIResponse(
        verdict="ESCALATE",
        confidence_score=0,
        summary="s",
        reviewed_diff=DIFF,
        analysis_complete=complete,
        analyzer_status=dict(statuses),
        findings=[
            _finding("ast", "a" * 16),
            _finding("ast,llm-crew", "b" * 16),
            _finding("llm-crew", "c" * 16),
        ],
    )


@pytest.mark.parametrize(
    "model_failure",
    [
        {"crew": "FAILED"},
        {"review": "FAILED"},
        {"crew": "FAILED", "coverage": "TRUNCATED", "semantic_context": "FAILED"},
        {"output_invariants": "FAILED", "response_invariants": "FAILED"},
    ],
)
def test_scanner_findings_post_when_only_the_model_layer_failed(model_failure):
    response = _response(COMPLETE | model_failure)
    assert deterministic_only_publication(response)
    apply_finding_policy(response)
    status = {f.fingerprint[0]: f for f in response.findings}
    assert status["a"].publication_status == "ELIGIBLE"  # scanner
    assert status["b"].publication_status == "ELIGIBLE"  # scanner, model agreed
    assert "INCOMPLETE_ANALYSIS" in status["c"].publication_reasons  # model-only
    assert response.analyzer_status["publication_mode"] == "DETERMINISTIC_ONLY"
    assert response.verdict == "ESCALATE" and not response.analysis_complete
    posted = response.inline_comments
    assert posted and all(DETERMINISTIC_ONLY_NOTE in c.comment_body for c in posted)
    summary = advisory_summary(response, {c.fingerprint for c in posted})
    assert "AI review unavailable" in summary and "incomplete" in summary


@pytest.mark.parametrize(
    "statuses",
    [
        COMPLETE | {"crew": "FAILED", "bandit": "FAILED"},  # a scanner failed too
        COMPLETE | {"crew": "FAILED", "source_coverage": "FAILED"},  # no full source
        {k: v for k, v in COMPLETE.items() if k != "source_coverage"} | {"crew": "FAILED"},
        COMPLETE | {"crew": "FAILED", "synthesis": "FAILED"},
        COMPLETE | {"crew": "FAILED", "reviewer_configuration": "FAILED"},
        COMPLETE,  # incomplete for an unexplained reason: no model failure recorded
    ],
)
def test_anything_else_incomplete_still_withholds_everything(statuses):
    response = _response(statuses)
    assert not deterministic_only_publication(response)
    apply_finding_policy(response)
    assert all("INCOMPLETE_ANALYSIS" in f.publication_reasons for f in response.findings)
    assert response.inline_comments == []
    assert "publication_mode" not in response.analyzer_status


def test_operator_can_restore_the_strict_behaviour(monkeypatch):
    monkeypatch.setenv("REVIEW_POST_DETERMINISTIC_WHEN_MODEL_UNAVAILABLE", "false")
    response = _response(COMPLETE | {"crew": "FAILED"})
    assert not deterministic_only_publication(response)


def test_complete_reviews_are_unchanged():
    response = _response(COMPLETE | {"crew": "COMPLETED"}, complete=True)
    assert not deterministic_only_publication(response)
    apply_finding_policy(response)
    assert "publication_mode" not in response.analyzer_status
    assert all(DETERMINISTIC_ONLY_NOTE not in c.comment_body for c in response.inline_comments)
