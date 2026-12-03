"""Render the operator metrics dict as Prometheus text exposition (format 0.0.4).

Pure and source-free: it only reformats the numbers ``/metrics`` already returns,
so no repository content, finding text or credentials can reach a scraper.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

_JOB_STATUSES = ("queued", "processing", "retrying", "completed", "failed", "cancelled")

# metric name -> (source key, help text)
_GAUGES: dict[str, tuple[str, str]] = {
    "review_jobs_all": ("total", "Jobs in the queue database across all statuses."),
    "review_active_workers": ("active_workers", "Processing jobs with a heartbeat in the last 60 seconds."),
    "review_avg_job_duration_seconds": ("avg_duration_seconds", "Mean duration of completed jobs."),
    "review_queue_oldest_age_seconds": ("queue_oldest_age_seconds", "Age of the oldest queued or retrying job."),
    "review_publication_reconciliation_required": (
        "publication_reconciliation_required",
        "Provider writes whose outcome is uncertain and need reconciliation.",
    ),
    "review_database_errors": ("database_errors", "Database errors seen by the worker and server."),
    "review_reaction_poll_lag_seconds": (
        "reaction_poll_lag_seconds",
        "Seconds since the least recently polled published comment.",
    ),
}
_BOOLEANS: dict[str, tuple[str, str]] = {
    "review_database_accessible": ("database_accessible", "1 when the queue database is reachable."),
    "review_worker_running": ("worker_running", "1 when the background worker loop is alive."),
}


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, int | float):
        return float(value)
    return None


def _format(value: float) -> str:
    return str(int(value)) if value.is_integer() else repr(value)


def _escape(label: str) -> str:
    return label.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def read_backup_marker(path: str) -> float | None:
    """Epoch seconds written by ``scripts/backup_offhost.sh``; None if unset or unreadable."""
    if not path:
        return None
    try:
        value = float(Path(path).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return value if value > 0 else None


def render_prometheus(
    metrics: dict[str, Any],
    queue_sla_seconds: float,
    last_offhost_backup: float | None = None,
) -> str:
    lines: list[str] = []

    def gauge(name: str, help_text: str, samples: list[tuple[str, float]]) -> None:
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} gauge")
        for labels, value in samples:
            lines.append(f"{name}{labels} {_format(value)}")

    gauge(
        "review_jobs",
        "Jobs in the queue database by status.",
        [
            (f'{{status="{status}"}}', _number(metrics.get(status)) or 0.0)
            for status in _JOB_STATUSES
        ],
    )
    for name, (key, help_text) in _GAUGES.items():
        value = _number(metrics.get(key))
        if value is not None:  # undefined values are omitted, never reported as 0
            gauge(name, help_text, [("", value)])
    for name, (key, help_text) in _BOOLEANS.items():
        gauge(name, help_text, [("", 1.0 if metrics.get(key) is True else 0.0)])
    gauge(
        "review_queue_sla_seconds",
        "Configured REVIEW_QUEUE_SLA_SECONDS used by the queue latency alert.",
        [("", float(queue_sla_seconds))],
    )
    alerts = metrics.get("alerts") or []
    gauge(
        "review_alert",
        "Application alert codes currently firing (see observability/alerts.py).",
        [
            (
                f'{{code="{_escape(str(a.get("code")))}",severity="{_escape(str(a.get("severity")))}"}}',
                1.0,
            )
            for a in alerts
        ],
    )
    if last_offhost_backup is not None:
        gauge(
            "review_last_offhost_backup_timestamp_seconds",
            "Unix time of the last confirmed encrypted off-host backup.",
            [("", last_offhost_backup)],
        )
    return "\n".join(lines) + "\n"
