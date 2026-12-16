"""Step 1 of the real-PR quality plan: keep correct findings, anchor them, drop nitpicks.

Each case mirrors something seen on the 20-PR benchmark.
"""

from __future__ import annotations

import pytest

from code_review_agent.diff_parser import DiffParser
from code_review_agent.eval.deterministic_evaluators import (
    CodeCompilationEvaluator,
    DiffLineScopeEvaluator,
)
from code_review_agent.models import InlineComment, SastFinding, SummarizedFindingsJSON
from code_review_agent.review_policy import is_llm_nitpick
from code_review_agent.review_sanitizer import (
    anchor_line,
    normalize_suggestion,
    sanitize_summary,
)
from code_review_agent.tools.crew_finding_parser import parse_crew_advisory_findings

DIFF = """diff --git a/app/routes/convert.py b/app/routes/convert.py
--- a/app/routes/convert.py
+++ b/app/routes/convert.py
@@ -80,6 +80,6 @@ def convert(files):
     for file in files:
         tmp_dir = Path(tempfile.mkdtemp())
-        local_file = tmp_dir / Path(file.filename).name
+        local_file = tmp_dir / file.filename
         with open(local_file, "wb") as out:
             out.write(file.file.read())
         results.append(local_file)
diff --git a/CHANGELOG.md b/CHANGELOG.md
--- a/CHANGELOG.md
+++ b/CHANGELOG.md
@@ -1,2 +1,3 @@
 # Changelog
+- Simplify upload handling
 - Older entry
"""
CHANGED_LINE = 82  # `local_file = tmp_dir / file.filename`


# ── 1a: suggestions ──────────────────────────────────────────────────────────


def test_misindented_fragment_is_dedented_not_rejected():
    fragment = "        local_file = tmp_dir / Path(file.filename).name\n        out.write(data)"
    fixed = normalize_suggestion(fragment, "app/routes/convert.py")
    assert fixed == "local_file = tmp_dir / Path(file.filename).name\nout.write(data)"


def test_function_body_fragment_is_kept():
    assert normalize_suggestion("return safe_name", "app/x.py") == "return safe_name"


def test_uncompilable_suggestion_is_removed():
    assert normalize_suggestion("def broken(:\n  pass", "app/x.py") is None


def test_fences_and_non_python_files():
    assert normalize_suggestion("```python\nx = 1\n```", "a.py") == "x = 1"
    assert normalize_suggestion("RUN pip install x", "Dockerfile") == "RUN pip install x"


# ── 1b: anchoring ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("line, expected", [(82, 82), (80, 82), (85, 82), (90, None), (1, None)])
def test_anchor_line_snaps_only_small_offsets(line, expected):
    changed = {"app/routes/convert.py": [82]}
    assert anchor_line("app/routes/convert.py", line, changed) == expected
    assert anchor_line("other.py", line, changed) is None


def _comment(line, suggestion=None, path="app/routes/convert.py"):
    return InlineComment(
        path=path,
        line=line,
        severity="CRITICAL",
        comment_body="Raw upload filename allows path traversal",
        suggestion_code=suggestion,
    )


def test_one_bad_item_no_longer_fails_the_whole_review():
    summary = SummarizedFindingsJSON(
        confidence=70,
        findings="fixture",
        inline_comments=[
            _comment(83, suggestion="    local_file = tmp_dir / Path(file.filename).name"),
            _comment(40),  # nowhere near a changed line
            _comment(82, suggestion="if (:").model_copy(
                update={"comment_body": "Also validate the extension"}
            ),  # suggestion cannot compile
        ],
        suggested_unit_tests="def test_x(:\n    pass",
    )
    cleaned, report = sanitize_summary(summary, DIFF)
    assert [c.line for c in cleaned.inline_comments] == [82, 82]
    assert cleaned.inline_comments[0].suggestion_code == (
        "local_file = tmp_dir / Path(file.filename).name"
    )
    assert cleaned.inline_comments[1].suggestion_code is None  # comment kept, code dropped
    assert cleaned.suggested_unit_tests == ""
    assert (report.snapped_comments, report.dropped_comments) == (1, 1)
    assert (report.normalized_suggestions, report.dropped_suggestions) == (1, 1)
    assert report.dropped_unit_tests
    # The unchanged, strict invariants now pass.
    parsed = DiffParser.parse_diff(DIFF)
    assert CodeCompilationEvaluator.evaluate_inline_suggestions(cleaned.inline_comments).passed
    assert CodeCompilationEvaluator.evaluate_suggested_unit_tests(cleaned.suggested_unit_tests).passed
    assert DiffLineScopeEvaluator.evaluate_line_scope(cleaned.inline_comments, parsed).passed


def test_clean_summary_is_untouched():
    summary = SummarizedFindingsJSON(
        confidence=90, findings="ok", inline_comments=[_comment(82, "x = 1")]
    )
    cleaned, report = sanitize_summary(summary, DIFF)
    assert not report.changed and cleaned.inline_comments == summary.inline_comments


def test_blocking_reason_anchors_to_the_named_file_not_the_first_file():
    summary = SummarizedFindingsJSON(
        confidence=60,
        findings="fixture",
        blocking_reasons=[
            "Path traversal introduced in app/routes/convert.py: local_file joins tmp_dir with file.filename"
        ],
    )
    findings = parse_crew_advisory_findings(summary, file_hint="CHANGELOG.md", raw_diff=DIFF)
    blocking = [f for f in findings if f.rule_id == "CREW-BLOCKING-001"]
    assert [(f.file_path, f.line_number) for f in blocking] == [("app/routes/convert.py", CHANGED_LINE)]
    assert blocking[0].cwe == "CWE-22" and blocking[0].category == "SECURITY"
    assert "anchor" not in blocking[0].evidence_provenance


def test_unmatched_blocking_reason_is_marked_unanchored():
    summary = SummarizedFindingsJSON(
        confidence=60,
        findings="fixture",
        blocking_reasons=["Critical loss of regression coverage across the project"],
    )
    findings = parse_crew_advisory_findings(summary, file_hint="CHANGELOG.md", raw_diff=DIFF)
    assert findings and findings[0].evidence_provenance == {"anchor": "UNANCHORED"}


@pytest.mark.parametrize(
    "text, cwe",
    [
        ("Using the raw filename allows '..' to escape the temporary directory", "CWE-22"),
        ("Rendering unescaped stderr into an HTMLResponse", "CWE-79"),
        ("Direct concatenation of warehouse_condition into the SQL query", "CWE-89"),
        ("Hardcoded password for the database root user", "CWE-798"),
    ],
)
def test_security_phrasing_maps_to_cwe_and_security_category(text, cwe):
    summary = SummarizedFindingsJSON(
        confidence=60,
        findings="fixture",
        fix=[{"description": text, "solutions": "Use a safe API.", "explanation": text, "file_path": "app/routes/convert.py", "line_number": 82}],
    )
    (finding,) = parse_crew_advisory_findings(summary, raw_diff=DIFF)
    assert finding.cwe == cwe and finding.category == "SECURITY"


# ── 1c: nitpicks ─────────────────────────────────────────────────────────────


def _llm(description, severity="MEDIUM", source="llm-crew", cwe="", category="QUALITY"):
    return SastFinding(
        rule_id="CREW-ADVISORY-001",
        cwe=cwe,
        category=category,
        name=description[:60],
        description=description,
        severity=severity,
        file_path="src/x.py",
        line_number=1,
        fix_recommendation="Consider updating the code accordingly.",
        analyzer_source=source,
    )


@pytest.mark.parametrize(
    "text",
    [
        "Provides clarity for future maintainers regarding the breaking change",  # black#5778
        "Using path objects prevents issues with manual string concatenation",  # pytest#15497
        "Hardcoded ANSI escape sequences are highly fragile",  # rich#4079
        "Clarifies the assumption that __eq__ handles non-numeric types",  # pytest#15496
    ],
)
def test_model_only_style_remarks_are_withheld(text):
    assert is_llm_nitpick(_llm(text))


@pytest.mark.parametrize(
    "finding",
    [
        _llm("Using the raw filename allows attackers to escape the directory"),
        _llm("Throws a NameError at runtime because os is not imported"),
        _llm("Documentation could be clearer", severity="HIGH"),
        _llm("Documentation could be clearer", source="bandit,llm-crew,regex"),
        _llm("Documentation could be clearer", cwe="CWE-22", category="SECURITY"),
    ],
)
def test_concrete_security_high_or_corroborated_findings_are_kept(finding):
    assert not is_llm_nitpick(finding)


def test_policy_withholds_unanchored_and_nitpick_findings():
    from code_review_agent.models import ReviewAPIResponse
    from code_review_agent.review_policy import apply_finding_policy

    anchored = _llm("Raw upload filename allows attackers to write outside tmp_dir", cwe="CWE-22", category="SECURITY")
    anchored = anchored.model_copy(
        update={
            "file_path": "app/routes/convert.py",
            "evidence_provenance": {"consensus": "CONSENSUS_AGREED"},
            "line_number": CHANGED_LINE,
            "snippet": "local_file = tmp_dir / file.filename",
            "fix_recommendation": "Use Path(file.filename).name to keep only the base name.",
            "fingerprint": "a" * 16,
        }
    )
    unanchored = anchored.model_copy(
        update={"fingerprint": "b" * 16, "evidence_provenance": {"anchor": "UNANCHORED"}}
    )
    nit = anchored.model_copy(
        update={
            "fingerprint": "c" * 16,
            "cwe": "",
            "category": "QUALITY",
            "name": "Readability",
            "description": "Provides clarity for future maintainers of this module",
            "fix_recommendation": "Add a docstring describing the upload flow here.",
        }
    )
    response = ReviewAPIResponse(
        verdict="COMMENT",
        confidence_score=60,
        summary="s",
        reviewed_diff=DIFF,
        findings=[anchored, unanchored, nit],
    )
    apply_finding_policy(response)
    status = {f.fingerprint[0]: (f.publication_status, f.publication_reasons) for f in response.findings}
    assert status["a"][0] == "ELIGIBLE"
    assert "UNANCHORED_LOCATION" in status["b"][1]
    assert "LLM_ADVISORY_ONLY" in status["c"][1]
    assert [c.fingerprint for c in response.inline_comments] == ["a" * 16]


@pytest.mark.parametrize(
    "text",
    [
        "Complex bash scripts are error-prone and hard to test; a python script improves maintainability.",  # starlette#3803
        "Hardcoded ANSI escape sequences in tests are prone to failure across environments.",  # rich#4079
        "The nested structure can be simplified to make the conversion logic distinct.",  # starlette#3772
    ],
)
def test_hedged_maintainability_remarks_are_withheld(text):
    assert is_llm_nitpick(_llm(text))


@pytest.mark.parametrize(
    "text",
    [
        "Calling save() on a closed stream raises ValueError for every upload.",
        "The function returns the wrong total when the list is empty.",
        "This fails for non-ASCII filenames because the header is not encoded.",
    ],
)
def test_concrete_runtime_failures_are_kept(text):
    assert not is_llm_nitpick(_llm(text))


def test_confidence_is_recomputed_from_its_own_breakdown():
    """pit-panel run: '100 - sum(30, 15, 15, 15, 10, 10)' = 5 but reported 0 failed the review."""
    summary = SummarizedFindingsJSON(
        confidence=0,
        findings="fixture",
        confidence_breakdown="100 - 30 (XSS) - 15 - 15 - 15 - 10 - 10 = 0",
    )
    cleaned, report = sanitize_summary(summary, DIFF)
    assert cleaned.confidence == 5 and report.recomputed_confidence
    from code_review_agent.eval.deterministic_evaluators import ConfidenceMathEvaluator

    assert ConfidenceMathEvaluator.evaluate_breakdown_arithmetic(cleaned).passed


def test_confidence_without_breakdown_is_left_alone():
    summary = SummarizedFindingsJSON(confidence=40, findings="fixture")
    cleaned, report = sanitize_summary(summary, DIFF)
    assert cleaned.confidence == 40 and not report.recomputed_confidence
