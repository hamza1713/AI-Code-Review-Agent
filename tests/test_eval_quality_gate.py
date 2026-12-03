"""Quality gate and prediction-drift gate for the frozen public PR corpus."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from code_review_agent.eval.gate import (
    compare_predictions,
    evaluate_quality_gate,
    labels_adjudicated,
    load_thresholds,
)

ROOT = Path(__file__).resolve().parents[1]

SET = {
    "thresholds": {
        "min_precision": 0.6,
        "max_clean_pr_false_alarm_rate": 0.2,
        "min_recall": None,
        "min_cohort_kappa": None,
    }
}


def _score(**overrides):
    score = {"precision": 0.8, "recall": 0.5, "clean_pr_false_alarm_rate": 0.1}
    score.update(overrides)
    return score


# ── quality gate ──────────────────────────────────────────────────────────────


def test_awaiting_labels_until_adjudicated():
    assert evaluate_quality_gate(_score(), SET, adjudicated=False).status == "AWAITING_LABELS"
    assert evaluate_quality_gate(None, SET, adjudicated=True).status == "AWAITING_LABELS"


def test_pass_when_metrics_meet_thresholds():
    result = evaluate_quality_gate(_score(), SET, adjudicated=True)
    assert result.status == "PASS"
    assert result.checked["min_precision"]["ok"] is True


@pytest.mark.parametrize(
    "overrides",
    [{"precision": 0.59}, {"clean_pr_false_alarm_rate": 0.21}],
)
def test_fail_on_regression(overrides):
    result = evaluate_quality_gate(_score(**overrides), SET, adjudicated=True)
    assert result.status == "FAIL"
    assert result.failures


def test_unset_required_thresholds_fail_once_labels_exist():
    unset = {"thresholds": dict.fromkeys(SET["thresholds"])}
    result = evaluate_quality_gate(_score(), unset, adjudicated=True)
    assert result.status == "FAIL"
    assert any("min_precision is not set" in f for f in result.failures)
    assert any("max_clean_pr_false_alarm_rate is not set" in f for f in result.failures)


def test_undefined_metric_never_passes():
    result = evaluate_quality_gate(_score(precision=None), SET, adjudicated=True)
    assert result.status == "FAIL"
    assert any("precision is undefined" in f for f in result.failures)


def test_optional_kappa_threshold_is_enforced():
    thresholds = copy.deepcopy(SET)
    thresholds["thresholds"]["min_cohort_kappa"] = 0.6
    assert evaluate_quality_gate(_score(cohort_kappa=0.7), thresholds, True).status == "PASS"
    assert evaluate_quality_gate(_score(cohort_kappa=0.4), thresholds, True).status == "FAIL"
    assert evaluate_quality_gate(_score(), thresholds, True).status == "FAIL"


def test_labels_adjudicated_requires_two_distinct_reviewers_on_every_case():
    good = {"status": "ADJUDICATED", "reviewers": ["Ann", "Bob"]}
    assert labels_adjudicated({"cases": [good, good]})
    assert not labels_adjudicated({"cases": [good, {"status": "UNREVIEWED"}]})
    assert not labels_adjudicated({"cases": [{"status": "ADJUDICATED", "reviewers": ["ann", "Ann "]}]})
    assert not labels_adjudicated({"cases": []})
    assert not labels_adjudicated(None)


def test_committed_threshold_file_loads_and_is_unset():
    data = load_thresholds(ROOT / "evaluation-runs" / "quality-thresholds.json")
    assert set(data["thresholds"]) == set(SET["thresholds"])


@pytest.mark.parametrize("bad", [{"min_precision": 1.5}, {"min_precision": True}, {"bogus": 0.5}])
def test_invalid_threshold_files_are_rejected(tmp_path, bad):
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"thresholds": bad}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_thresholds(path)


def test_committed_dev_labels_are_still_unreviewed_so_gate_awaits():
    labels = json.loads(
        (ROOT / "samples/evaluation/public-pr-v2/labeling/development-adjudication.json").read_text(
            encoding="utf-8"
        )
    )
    assert not labels_adjudicated(labels)


# ── prediction drift gate ─────────────────────────────────────────────────────


def _capture():
    finding = {
        "file_path": "src/a.py",
        "line_number": 10,
        "rule_id": "SEC-001",
        "cwe": "CWE-89",
        "severity": "HIGH",
        "publication_status": "ELIGIBLE",
        "snippet": "x",
    }
    return {
        "corpus_manifest_sha256": "abc",
        "split": "development",
        "mode": "deterministic",
        "reviewer_profile_id": "p1",
        "cases": [
            {"id": "case-1", "analysis_complete": True, "findings": [finding], "telemetry": {"t": 1}},
            {"id": "case-2", "analysis_complete": True, "findings": []},
        ],
    }


def test_identical_captures_have_no_drift_despite_profile_and_timing_noise():
    current = _capture()
    current["reviewer_profile_id"] = "p2"
    current["cases"][0]["telemetry"] = {"t": 99}
    current["cases"][0]["findings"][0]["snippet"] = "changed snippet text"
    assert compare_predictions(_capture(), current) == []


def test_added_removed_or_moved_findings_are_drift():
    current = _capture()
    current["cases"][0]["findings"][0]["line_number"] = 11
    drift = compare_predictions(_capture(), current)
    assert any(line.startswith("case-1: - SEC-001 src/a.py:10") for line in drift)
    assert any(line.startswith("case-1: + SEC-001 src/a.py:11") for line in drift)


def test_publication_status_and_completeness_changes_are_drift():
    current = _capture()
    current["cases"][0]["findings"][0]["publication_status"] = "WITHHELD"
    current["cases"][1]["analysis_complete"] = False
    drift = compare_predictions(_capture(), current)
    assert any("WITHHELD" in line for line in drift)
    assert any("case-2: analysis_complete True -> False" in line for line in drift)


def test_case_set_and_manifest_changes_are_drift():
    current = _capture()
    current["corpus_manifest_sha256"] = "def"
    current["cases"].pop()
    drift = compare_predictions(_capture(), current)
    assert any(line.startswith("corpus_manifest_sha256") for line in drift)
    assert "case-2: missing from current capture" in drift


def test_committed_baseline_matches_lf_corpus_manifest():
    baseline = json.loads(
        (ROOT / "evaluation-runs/development-deterministic-predictions.json").read_text(
            encoding="utf-8"
        )
    )
    manifest = (ROOT / "samples/evaluation/public-pr-v2/manifest.sha256").read_text(
        encoding="utf-8"
    ).strip()
    assert baseline["corpus_manifest_sha256"] == manifest
    assert len(baseline["cases"]) == 20
