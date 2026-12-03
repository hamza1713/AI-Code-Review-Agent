"""Prometheus exposition of operator metrics, and its operator-only access."""

from __future__ import annotations

import hashlib
import secrets
import time

import pytest
from fastapi.testclient import TestClient

from code_review_agent.observability.prometheus import (
    CONTENT_TYPE,
    read_backup_marker,
    render_prometheus,
)
from code_review_agent.webhook_server import app

# Generated per run so no credential-shaped literal lives in the repository.
OPERATOR_TOKEN = secrets.token_urlsafe(32)
TENANT_TOKEN = secrets.token_urlsafe(32)
PATH = "/api/metrics/prometheus"


def _sample():
    return {
        "queued": 2,
        "processing": 1,
        "retrying": 0,
        "completed": 7,
        "failed": 1,
        "cancelled": 0,
        "total": 11,
        "active_workers": 1,
        "avg_duration_seconds": 42.5,
        "queue_oldest_age_seconds": 12.0,
        "publication_reconciliation_required": 0,
        "database_accessible": True,
        "database_errors": 0,
        "worker_running": True,
        "reaction_poll_lag_seconds": None,
        "alerts": [{"code": "FAILED_JOBS_REQUIRE_TRIAGE", "severity": "WARNING"}],
    }


def _lines(text):
    return [line for line in text.splitlines() if line and not line.startswith("#")]


def test_render_exposes_every_operator_metric():
    text = render_prometheus(_sample(), queue_sla_seconds=300, last_offhost_backup=1700000000)
    lines = _lines(text)
    assert 'review_jobs{status="queued"} 2' in lines
    assert 'review_jobs{status="failed"} 1' in lines
    assert "review_jobs_all 11" in lines
    assert "review_avg_job_duration_seconds 42.5" in lines
    assert "review_worker_running 1" in lines
    assert "review_database_accessible 1" in lines
    assert "review_queue_sla_seconds 300" in lines
    assert 'review_alert{code="FAILED_JOBS_REQUIRE_TRIAGE",severity="WARNING"} 1' in lines
    assert "review_last_offhost_backup_timestamp_seconds 1700000000" in lines
    assert "# TYPE review_jobs gauge" in text
    assert text.endswith("\n")


def test_undefined_values_are_omitted_not_zero():
    text = render_prometheus(_sample(), queue_sla_seconds=300)
    assert "review_reaction_poll_lag_seconds" not in text
    assert "review_last_offhost_backup_timestamp_seconds" not in text


def test_false_or_missing_booleans_render_zero():
    metrics = _sample() | {"worker_running": False}
    metrics.pop("database_accessible")
    lines = _lines(render_prometheus(metrics, queue_sla_seconds=60))
    assert "review_worker_running 0" in lines
    assert "review_database_accessible 0" in lines


def test_alert_labels_are_escaped():
    metrics = _sample() | {"alerts": [{"code": 'X"\nY', "severity": "W"}]}
    assert 'review_alert{code="X\\"\\nY",severity="W"} 1' in render_prometheus(metrics, 300)


def test_backup_marker(tmp_path):
    marker = tmp_path / "last-offhost-backup"
    assert read_backup_marker("") is None
    assert read_backup_marker(str(marker)) is None
    marker.write_text("1700000000\n", encoding="utf-8")
    assert read_backup_marker(str(marker)) == 1700000000.0
    marker.write_text("garbage", encoding="utf-8")
    assert read_backup_marker(str(marker)) is None


def test_endpoint_returns_prometheus_text(tmp_path, monkeypatch):
    monkeypatch.setenv("QUEUE_DB_PATH", str(tmp_path / "prom.db"))
    monkeypatch.setenv("REVIEW_REQUIRE_AUTH", "false")
    marker = tmp_path / "marker"
    marker.write_text(str(int(time.time())), encoding="utf-8")
    monkeypatch.setenv("REVIEW_BACKUP_MARKER_FILE", str(marker))
    with TestClient(app) as client:
        response = client.get(PATH)
    assert response.status_code == 200
    assert response.headers["content-type"] == CONTENT_TYPE
    assert "review_jobs_all" in response.text
    assert "review_last_offhost_backup_timestamp_seconds" in response.text


@pytest.fixture
def production_tenancy(monkeypatch, tmp_path):
    monkeypatch.setenv("QUEUE_DB_PATH", str(tmp_path / "prom-prod.db"))
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("REVIEW_REQUIRE_AUTH", "true")
    monkeypatch.setenv("REVIEW_API_TOKEN", OPERATOR_TOKEN)
    monkeypatch.setenv("REVIEW_MULTI_TENANT", "true")
    monkeypatch.setenv(
        "REVIEW_TENANT_TOKENS", "acme:" + hashlib.sha256(TENANT_TOKEN.encode()).hexdigest()
    )


def test_endpoint_requires_operator_token(production_tenancy):
    client = TestClient(app)
    assert client.get(PATH).status_code == 401
    assert client.get(PATH, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert (
        client.get(PATH, headers={"Authorization": f"Bearer {TENANT_TOKEN}"}).status_code
        == 403
    )
    ok = client.get(PATH, headers={"Authorization": f"Bearer {OPERATOR_TOKEN}"})
    assert ok.status_code == 200
    assert "review_jobs" in ok.text
