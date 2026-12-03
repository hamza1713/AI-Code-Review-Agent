"""Repair or remove individual model outputs before the strict output invariants run.

The invariants (`eval/runtime.py`, `eval/eval_runner.py`) stay exactly as strict:
a published suggestion must compile and a comment must sit on a changed line.
What changes is the unit of failure. Previously one malformed suggestion or one
off-by-two line number marked the *whole* review incomplete and withheld every
comment, including correct security findings (14 of 20 real PRs). Here each
offending item is repaired when that is lossless, or removed on its own.
"""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass, field
from typing import Any

from code_review_agent.diff_parser import DiffParser

# A comment this close to a changed line is treated as an off-by-n model error.
MAX_LINE_SNAP = 3


@dataclass
class SanitizeReport:
    snapped_comments: int = 0
    dropped_comments: int = 0
    dropped_suggestions: int = 0
    normalized_suggestions: int = 0
    dropped_unit_tests: bool = False
    recomputed_confidence: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(
            self.snapped_comments
            or self.dropped_comments
            or self.dropped_suggestions
            or self.normalized_suggestions
            or self.dropped_unit_tests
            or self.recomputed_confidence
        )


def _confidence_from_breakdown(breakdown: str | None) -> int | None:
    """Score implied by '100 - 30 (...) - 15 (...)', using the evaluator's own rule."""
    if not breakdown:
        return None
    deductions = [int(d) for d in re.findall(r"-\s*(\d+)", breakdown)]
    if not deductions:
        return None
    return max(0, 100 - sum(deductions))


def _strip_fences(code: str) -> str:
    """Remove Markdown code fences but keep indentation (dedent decides that)."""
    lines = code.strip("\n").splitlines()
    if lines and lines[0].strip().startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines)


def normalize_suggestion(code: str | None, path: str | None) -> str | None:
    """Return a suggestion that compiles (dedented if that is all it needs), or None.

    Non-Python files are returned unchanged; the invariants only compile Python.
    """
    if not code or not code.strip():
        return code
    if path and not path.endswith(".py"):
        return code
    clean = _strip_fences(code)
    for candidate in (textwrap.dedent(clean), clean):
        if candidate.strip() and _compiles_for_invariant(candidate):
            return candidate
    return None


def _compiles_for_invariant(code: str) -> bool:
    """Same acceptance rule as CodeCompilationEvaluator.evaluate_inline_suggestions."""
    from code_review_agent.eval.deterministic_evaluators import CodeCompilationEvaluator
    from code_review_agent.models import InlineComment

    probe = InlineComment(path="suggestion.py", line=1, comment_body="probe", suggestion_code=code)
    return CodeCompilationEvaluator.evaluate_inline_suggestions([probe]).passed


def _invariant_accepts(comment: Any, suggestion: str) -> bool:
    """The online invariant is the source of truth; never pass what it would reject."""
    from code_review_agent.eval.deterministic_evaluators import CodeCompilationEvaluator

    probe = comment.model_copy(update={"suggestion_code": suggestion})
    return CodeCompilationEvaluator.evaluate_inline_suggestions([probe]).passed


def _unit_tests_accepted(tests: str) -> bool:
    from code_review_agent.eval.deterministic_evaluators import CodeCompilationEvaluator

    return CodeCompilationEvaluator.evaluate_suggested_unit_tests(tests).passed


def _changed_lines(raw_diff: str | None) -> dict[str, list[int]]:
    changed: dict[str, list[int]] = {}
    for fd in DiffParser.parse_diff(raw_diff or "").files:
        changed[fd.target_file] = [
            ln for ln, _ in DiffParser.extract_added_lines_with_numbers(fd)
        ]
    return changed


def anchor_line(path: str, line: int, changed: dict[str, list[int]]) -> int | None:
    """The changed line this comment belongs to, or None if it is not near one."""
    lines = changed.get(path) or []
    if line in lines:
        return line
    nearest = min(lines, key=lambda ln: (abs(ln - line), ln), default=None)
    if nearest is not None and abs(nearest - line) <= MAX_LINE_SNAP:
        return nearest
    return None


def sanitize_summary(summary: Any, raw_diff: str | None) -> tuple[Any, SanitizeReport]:
    """Per-item repair of a SummarizedFindingsJSON: locations, suggestions, unit tests."""
    report = SanitizeReport()
    changed = _changed_lines(raw_diff)
    kept = []
    seen = set()
    for comment in summary.inline_comments or []:
        line = anchor_line(comment.path, comment.line, changed)
        if line is None or comment.side != "RIGHT":
            report.dropped_comments += 1
            report.notes.append(f"dropped comment off changed lines at {comment.path}:{comment.line}")
            continue
        updates: dict[str, Any] = {}
        if line != comment.line:
            report.snapped_comments += 1
            updates["line"] = line
        if comment.suggestion_code:
            fixed = normalize_suggestion(comment.suggestion_code, comment.path)
            if fixed is not None and not _invariant_accepts(comment, fixed):
                fixed = None
            if fixed is None:
                report.dropped_suggestions += 1
                report.notes.append(f"removed non-compiling suggestion at {comment.path}:{line}")
                updates["suggestion_code"] = None
            elif fixed != comment.suggestion_code:
                report.normalized_suggestions += 1
                updates["suggestion_code"] = fixed
        repaired = comment.model_copy(update=updates) if updates else comment
        key = (repaired.path, repaired.line, repaired.comment_body)
        if key in seen:
            continue
        seen.add(key)
        kept.append(repaired)
    summary_updates: dict[str, Any] = {"inline_comments": kept}
    recomputed = _confidence_from_breakdown(getattr(summary, "confidence_breakdown", None))
    if recomputed is not None and recomputed != summary.confidence:
        # The breakdown is the auditable reasoning; its arithmetic is deterministic.
        report.recomputed_confidence = True
        report.notes.append(
            f"confidence {summary.confidence} -> {recomputed} to match its own breakdown"
        )
        summary_updates["confidence"] = recomputed
    tests = getattr(summary, "suggested_unit_tests", None)
    if tests and tests.strip() and not _unit_tests_accepted(tests):
        report.dropped_unit_tests = True
        report.notes.append("removed generated unit tests that do not compile")
        summary_updates["suggested_unit_tests"] = ""
    return summary.model_copy(update=summary_updates), report
