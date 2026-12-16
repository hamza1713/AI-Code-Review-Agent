"""Regression checks for retention, configuration and advisory release evidence."""

import json
import secrets
import sqlite3
from contextlib import closing
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from code_review_agent import (
    access_policy,
    data_policy,
    main,
    operations,
    webhook_server,
)
from code_review_agent.models import ReviewState
from code_review_agent.observability.telemetry import TelemetryTracker
from code_review_agent.review_executor import encode_inputs
from code_review_agent.review_service import ReviewService
from code_review_agent.reviewer_profile import build_profile, same_implementation
from code_review_agent.webhook_queue import WebhookJobQueue


def stored(queue, job):
    return (
        queue._get_connection()
        .execute(
            "SELECT payload_json,review_result_json,last_error FROM webhook_jobs WHERE job_id=?",
            (job,),
        )
        .fetchone()
    )


@pytest.mark.parametrize("field", ["raw_diff", "file_bytes", "zip_bytes"])
@pytest.mark.parametrize("outcome", ["complete", "cancel", "failed", "expired"])
def test_browser_input_lifetime(field, outcome):
    queue = WebhookJobQueue()
    value = "sample" if field == "raw_diff" else b"sample"
    payload = encode_inputs({field: value})
    job = queue.enqueue("review", payload, job_kind="browser", max_retries=1)
    assert not queue.cancel_job(job, tenant_id="unrelated")
    token = queue.claim_next_job()["claim_token"]
    assert not queue.complete_job(job, claim_token=secrets.token_urlsafe())
    assert json.loads(stored(queue, job)[0]) == payload
    if outcome == "complete":
        assert queue.complete_job(job, '{"count": 1}', claim_token=token)
        assert queue.get_job(job)["result"] == {"count": 1}
    elif outcome == "cancel":
        assert queue.cancel_job(job)
        assert not queue.complete_job(job, claim_token=token)
    elif outcome == "failed":
        assert queue.fail_job(job, "sample", transient=True, claim_token=token)
        assert "sample" not in stored(queue, job)["last_error"]
    else:
        with queue._get_connection() as conn:
            conn.execute(
                "UPDATE webhook_jobs SET lease_expires_at=0 WHERE job_id=?", (job,)
            )
        assert queue.recover_orphan_jobs() == 1
    assert stored(queue, job)["payload_json"] == "{}"


def test_retries_keep_inputs_until_terminal_and_preserve_nonbrowser_jobs():
    queue = WebhookJobQueue()
    payload = {"raw_diff": "example"}
    job = queue.enqueue("review", payload, job_kind="browser")
    attempt = queue.claim_next_job()
    assert queue.fail_job(
        job, transient=True, base_delay=0, claim_token=attempt["claim_token"]
    )
    assert queue.claim_next_job()["payload"] == payload
    with queue._get_connection() as conn:
        conn.execute(
            "UPDATE webhook_jobs SET lease_expires_at=0 WHERE job_id=?", (job,)
        )
    assert queue.recover_orphan_jobs() == 1
    assert queue.claim_next_job()["payload"] == payload
    assert queue.cancel_job(job)
    other = queue.enqueue("example", {"head": "example"})
    assert queue.complete_job(
        other, "{}", claim_token=queue.claim_next_job()["claim_token"]
    )
    assert json.loads(stored(queue, other)[0]) == {"head": "example"}


def test_expiry_precedes_sweep_and_preserves_receipt_metadata(monkeypatch):
    monkeypatch.setenv("REVIEW_BROWSER_RESULT_TTL_SECONDS", "30")
    queue = WebhookJobQueue()
    monkeypatch.setattr(webhook_server, "queue", queue)
    client = TestClient(webhook_server.app)
    job = queue.enqueue("review", {"raw_diff": "sample"}, job_kind="browser")
    token = queue.claim_next_job()["claim_token"]
    queue.complete_job(job, '{"reviewed_diff":"sample"}', claim_token=token)
    assert queue.expire_browser_results() == 0
    assert client.get(f"/jobs/{job}/result").json()["reviewed_diff"] == "sample"
    with queue._get_connection() as conn:
        conn.execute(
            "UPDATE webhook_jobs SET updated_at=updated_at-31 WHERE job_id=?", (job,)
        )
    assert queue.list_jobs()[0]["result"] is None
    assert queue.get_job(job)["result_expired"]
    for route in ("result", "sarif"):
        assert client.get(f"/jobs/{job}/{route}").status_code == 410
    assert queue.expire_browser_results() == 1
    assert stored(queue, job)["review_result_json"] is None
    assert queue.expire_browser_results() == 0
    assert queue.get_job(job)["status"] == "COMPLETED"


def test_offline_legacy_cleanup_is_backup_first_and_preserves_pending_jobs(tmp_path):
    queue = WebhookJobQueue()
    done = queue.enqueue("old", {"raw_diff": "sample"}, job_kind="browser")
    pending = queue.enqueue("new", {"raw_diff": "pending"}, job_kind="browser")
    with queue._get_connection() as conn:
        conn.execute("UPDATE webhook_jobs SET status='FAILED' WHERE job_id=?", (done,))
    saved = tmp_path / "backup.db"
    with pytest.raises(ValueError):
        operations.scrub_browser_inputs(queue.db_path, queue.db_path)
    assert "sample" in stored(queue, done)[0]
    assert (
        operations.scrub_browser_inputs(queue.db_path, saved)["scrubbed_browser_inputs"]
        == 1
    )
    assert stored(queue, done)[0] == "{}"
    assert "pending" in stored(queue, pending)[0]
    restored = tmp_path / "restored.db"
    operations.restore(restored, saved)
    with closing(sqlite3.connect(restored)) as db:
        assert (
            "sample"
            in db.execute(
                "SELECT payload_json FROM webhook_jobs WHERE job_id=?", (done,)
            ).fetchone()[0]
        )


@pytest.mark.parametrize("value", ["-1", "0", "none", "31536001"])
def test_invalid_ttl_rejected(monkeypatch, value):
    monkeypatch.setenv("REVIEW_BROWSER_RESULT_TTL_SECONDS", value)
    with pytest.raises(ValueError):
        WebhookJobQueue()


@pytest.mark.parametrize(
    ("endpoint", "classification"),
    [
        ("http://127.0.0.1:11434", "LOOPBACK"),
        ("http://[::1]", "LOOPBACK"),
        ("http://localhost:11434", "LOCALHOST_NAME"),
        ("https://model.example.invalid", "HOSTNAME"),
        ("https://192.0.2.1", "REMOTE"),
        ("https://[", "UNKNOWN"),
    ],
)
def test_endpoint_does_not_prove_erasure_or_network_isolation(
    monkeypatch, endpoint, classification
):
    monkeypatch.setenv("LLM_MODEL", "ollama/example")
    monkeypatch.setenv("OLLAMA_BASE_URL", endpoint)
    monkeypatch.setenv("APP_ENV", "production")
    disclosure = ReviewService._build_zdr_attestation(
        ReviewState(zdr_enforced=True), "demo"
    )
    assert disclosure["configured_endpoint"] == classification
    assert not disclosure["zero_data_retention"]
    assert disclosure["provider_retention_policy"] == "UNKNOWN"
    assert "TMPFS" not in disclosure["quarantine_type"]


def test_unknown_mode_refused_and_unset_is_production(monkeypatch):
    monkeypatch.delenv("APP_ENV")
    assert data_policy.production()
    assert not access_policy.development_access()
    monkeypatch.setenv("APP_ENV", "prodution")
    with pytest.raises(ValueError, match="APP_ENV"):
        access_policy.validate_configuration()
    with pytest.raises(ValueError, match="APP_ENV"):
        data_policy.require_model_approval("ollama/example")


def test_verifier_profile_tracks_effective_settings_and_preserves_old_records(
    monkeypatch,
):
    for name in (
        "SECONDARY_REVIEW_MODEL",
        "REVIEW_MODEL",
        "REVIEW_ENABLE_ADVERSARIAL_VERIFIER",
    ):
        monkeypatch.delenv(name, raising=False)
    default = build_profile()
    assert default.schema_version == 2 and same_implementation(default)
    assert not same_implementation(default.model_copy(update={"schema_version": 1}))
    monkeypatch.setenv("REVIEW_ENABLE_ADVERSARIAL_VERIFIER", "false")
    assert not same_implementation(default)
    monkeypatch.setenv("REVIEW_ENABLE_ADVERSARIAL_VERIFIER", "TRUE")
    monkeypatch.setenv("REVIEW_MODEL", default.model)
    assert build_profile().profile_id != default.profile_id
    monkeypatch.setenv("SECONDARY_REVIEW_MODEL", "gemini/critic")
    critic = build_profile()
    assert critic.configuration["verifier_model"] == "gemini/critic"
    monkeypatch.setenv("REVIEW_MODEL", "gemini/ignored")
    assert same_implementation(critic)
    monkeypatch.setenv("SECONDARY_REVIEW_MODEL", "gemini/another")
    assert not same_implementation(critic)


@pytest.mark.parametrize("complete", [True, False])
def test_action_reports_completion_without_source_or_blocking(
    monkeypatch, tmp_path, complete
):
    summary, output = tmp_path / "summary", tmp_path / "output"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(
        "sys.argv", ["review", "--pr", "example/repo/pull/1", "--action-summary"]
    )
    stages = (
        {} if complete else {"source_coverage": "FAILED", "unsafe\nsource": "FAILED"}
    )
    with patch.object(main, "kickoff") as kickoff:
        kickoff.return_value.state = ReviewState(
            analysis_complete=complete,
            analyzer_status=stages,
            pr_content="private text",
        )
        main.cli_main()
    assert f"analysis_complete={str(complete).lower()}" in output.read_text()
    assert ("manual review required" in summary.read_text()) is not complete
    assert ("reason=missing_source" in output.read_text()) is not complete
    assert (
        "private text" not in summary.read_text() and "unsafe" not in output.read_text()
    )


def test_production_cli_does_not_persist_source(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("APP_ENV")
    with patch.object(main.PRCodeReviewFlow, "kickoff"):
        main.kickoff(raw_diff="private text")
    assert not (tmp_path / "flow_state.json").exists()


def test_browser_error_cannot_turn_into_a_provider_reconciliation():
    queue = webhook_server.queue
    job = queue.enqueue("review", {"raw_diff": "sample"}, job_kind="browser")
    token = queue.claim_next_job()["claim_token"]
    assert queue.fail_job(
        job, "sample", state="RECONCILIATION_REQUIRED", claim_token=token
    )
    assert queue.get_job(job)["status"] == "FAILED"
    assert stored(queue, job)[0] == "{}"
    response = TestClient(webhook_server.app).post(
        f"/jobs/{job}/reconcile", json={"action": "retry"}
    )
    assert response.status_code == 409
    assert queue.claim_next_job() is None


def test_readiness_requires_a_live_worker_thread(monkeypatch):
    monkeypatch.setattr(webhook_server.worker, "_running", True)
    monkeypatch.setattr(webhook_server.worker, "_thread", None)
    assert webhook_server.readiness().status_code == 503


def test_invalid_deployment_mode_stops_all_entrypoints(monkeypatch):
    from code_review_agent import mcp_server, review_worker, worker

    monkeypatch.setenv("APP_ENV", "invalid")
    monkeypatch.setattr("sys.argv", ["review"])
    for entrypoint in (main.cli_main, worker.run_worker, mcp_server.main):
        with pytest.raises(ValueError, match="APP_ENV"):
            entrypoint()
    with pytest.raises(ValueError, match="APP_ENV"):
        review_worker.execute("review", {})


def test_missing_deployment_mode_cannot_enable_experimental_execution(monkeypatch):
    monkeypatch.delenv("APP_ENV")
    monkeypatch.setenv("REVIEW_ENABLE_EXPERIMENTAL_TESTS", "true")
    flow = main.PRCodeReviewFlow()
    flow.state.generated_unit_tests = "def test_example(): assert True"
    flow.state.review_result = {"verdict": "COMMENT", "confidence": 70, "findings": "x"}
    with patch(
        "code_review_agent.sandbox.test_runner.SandboxTestRunner.run_tests"
    ) as run:
        flow.make_final_decision()
        run.assert_not_called()
    assert flow.state.analyzer_status["sandbox"] == "SKIPPED_DISABLED"


@pytest.mark.parametrize("method", ["trace", "start_observation"])
def test_optional_tracing_respects_production_and_omits_prose(monkeypatch, method):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    tracker = TelemetryTracker()
    client = MagicMock(spec=[method])
    tracker._langfuse_client = client
    tracker.start()
    tracker.stop(final_verdict="private prose", eval_score=0.5)
    start = getattr(client, method)
    assert "private prose" not in str(start.call_args)
    start.return_value.score.assert_called_once()
    assert start.return_value.end.called == (method == "start_observation")
    monkeypatch.setenv("APP_ENV", "production")
    tracker.stop()
    start.assert_called_once()
