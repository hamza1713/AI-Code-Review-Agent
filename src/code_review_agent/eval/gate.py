"""Quality and prediction-drift gates for the frozen public PR corpus.

Two independent checks, both fail closed:

* ``evaluate_quality_gate`` enforces owner-chosen thresholds on scored metrics.
  Until every case is independently adjudicated the result is
  ``AWAITING_LABELS``. Once labels exist, thresholds that are still ``null``
  fail the gate, so the owner has to choose them. A metric that cannot be
  computed (for example precision with no emitted findings) never passes.
* ``compare_predictions`` detects any change in deterministic predictions
  against a committed baseline capture, so scanner or policy changes cannot
  silently change what the tool emits.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

GateStatus = Literal["PASS", "FAIL", "AWAITING_LABELS"]

DEFAULT_THRESHOLDS_PATH = Path("evaluation-runs/quality-thresholds.json")

# threshold key -> (metric key in the score, comparison)
_THRESHOLDS: dict[str, tuple[str, Literal["min", "max"]]] = {
    "min_precision": ("precision", "min"),
    "min_recall": ("recall", "min"),
    "max_clean_pr_false_alarm_rate": ("clean_pr_false_alarm_rate", "max"),
    "min_cohort_kappa": ("cohort_kappa", "min"),
}
# The two thresholds the protocol requires before the gate can pass.
REQUIRED_THRESHOLDS = ("min_precision", "max_clean_pr_false_alarm_rate")


@dataclass
class GateResult:
    status: GateStatus
    failures: list[str] = field(default_factory=list)
    checked: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "failures": self.failures, "checked": self.checked}


def load_thresholds(path: str | Path = DEFAULT_THRESHOLDS_PATH) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    unknown = set(data.get("thresholds", {})) - set(_THRESHOLDS)
    if unknown:
        raise ValueError("Unknown quality thresholds: " + ", ".join(sorted(unknown)))
    for key, value in data.get("thresholds", {}).items():
        if value is not None and not (
            isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= 1
        ):
            raise ValueError(f"Threshold {key} must be null or a number in [0, 1]")
    return data


def labels_adjudicated(labels: dict[str, Any] | None) -> bool:
    """True only when every case is ADJUDICATED by two distinct named reviewers."""
    cases = (labels or {}).get("cases") or []
    return bool(cases) and all(
        case.get("status") == "ADJUDICATED"
        and len({r.strip().lower() for r in case.get("reviewers", []) if r and r.strip()}) >= 2
        for case in cases
    )


def evaluate_quality_gate(
    score: dict[str, Any] | None,
    thresholds: dict[str, Any],
    adjudicated: bool,
) -> GateResult:
    if not adjudicated or score is None:
        return GateResult("AWAITING_LABELS")
    values = thresholds.get("thresholds", {})
    result = GateResult("PASS")
    for key in REQUIRED_THRESHOLDS:
        if values.get(key) is None:
            result.failures.append(
                f"{key} is not set; choose it in the thresholds file before labels can gate CI"
            )
    for key, limit in values.items():
        if limit is None:
            continue
        metric, kind = _THRESHOLDS[key]
        actual = score.get(metric)
        ok = actual is not None and (actual >= limit if kind == "min" else actual <= limit)
        result.checked[key] = {"metric": metric, "actual": actual, "limit": limit, "ok": ok}
        if actual is None:
            result.failures.append(f"{metric} is undefined, so {key} cannot pass")
        elif not ok:
            symbol = "<" if kind == "min" else ">"
            result.failures.append(f"{metric} {actual:.4f} {symbol} {key} {limit:.4f}")
    if result.failures:
        result.status = "FAIL"
    return result


def _finding_key(finding: dict[str, Any]) -> tuple:
    return (
        finding.get("file_path"),
        finding.get("line_number"),
        finding.get("rule_id"),
        finding.get("cwe"),
        finding.get("severity"),
        finding.get("publication_status"),
    )


def prediction_signature(predictions: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Stable per-case view of what was emitted, ignoring timing and profile noise."""
    return {
        case["id"]: {
            "analysis_complete": case.get("analysis_complete"),
            "findings": sorted(
                (_finding_key(f) for f in case.get("findings", [])),
                key=lambda k: tuple("" if v is None else str(v) for v in k),
            ),
        }
        for case in predictions.get("cases", [])
    }


def compare_predictions(baseline: dict[str, Any], current: dict[str, Any]) -> list[str]:
    """Human-readable differences; an empty list means no drift."""
    differences: list[str] = []
    for key in ("corpus_manifest_sha256", "split", "mode"):
        if baseline.get(key) != current.get(key):
            differences.append(f"{key}: {baseline.get(key)!r} -> {current.get(key)!r}")
    old, new = prediction_signature(baseline), prediction_signature(current)
    for case_id in sorted(set(old) - set(new)):
        differences.append(f"{case_id}: missing from current capture")
    for case_id in sorted(set(new) - set(old)):
        differences.append(f"{case_id}: not in baseline")
    for case_id in sorted(set(old) & set(new)):
        before, after = old[case_id], new[case_id]
        if before["analysis_complete"] != after["analysis_complete"]:
            differences.append(
                f"{case_id}: analysis_complete {before['analysis_complete']} -> {after['analysis_complete']}"
            )
        removed = [k for k in before["findings"] if k not in after["findings"]]
        added = [k for k in after["findings"] if k not in before["findings"]]
        for key in removed:
            differences.append(f"{case_id}: - {key[2]} {key[0]}:{key[1]} ({key[4]}, {key[5]})")
        for key in added:
            differences.append(f"{case_id}: + {key[2]} {key[0]}:{key[1]} ({key[4]}, {key[5]})")
    return differences
