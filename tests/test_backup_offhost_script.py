"""Dry-run checks for scripts/backup_offhost.sh (no Docker, age or network needed)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backup_offhost.sh"
RECIPIENT = "age1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq"


def _bash() -> str:
    found = shutil.which("bash")
    # On Windows, System32\bash.exe is the WSL launcher, which may have no distro.
    if not found or "system32" in found.lower():
        git_bash = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
        if git_bash.exists():
            return str(git_bash)
        pytest.skip("bash is not available")
    return found


def _run(env_overrides, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("BACKUP_")}
    env.update(env_overrides)
    return subprocess.run(
        [_bash(), SCRIPT.as_posix(), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


GOOD = {
    "BACKUP_AGE_RECIPIENT": RECIPIENT,
    "BACKUP_OFFHOST_COMMAND": "rclone copyto {file} offsite:review/{name}",
    "BACKUP_STAGING_DIR": "stage",
    "COMPOSE": "docker compose -f docker-compose.yml",
}


def test_dry_run_plans_backup_encrypt_upload_then_marker():
    result = _run(GOOD, "--dry-run")
    assert result.returncode == 0, result.stderr
    steps = [line for line in result.stdout.splitlines() if line.startswith("+ ")]
    joined = "\n".join(steps)
    order = [
        "review-db backup --database /data/review.db --file /data/backups/review-",
        "docker compose -f docker-compose.yml cp web:/data/backups/review-",
        "unlink(missing_ok=True)",
        "sha256sum",
        f"age --encrypt --recipient {RECIPIENT} --output stage/review-",
        "rm -f -- stage/review-",
        "rclone copyto stage/review-",
        "last-offhost-backup",
    ]
    positions = [joined.index(fragment) for fragment in order]
    assert positions == sorted(positions), joined
    uploads = [s for s in steps if "rclone copyto" in s]
    assert len(uploads) == 2
    assert uploads[0].endswith(".db.age")
    assert uploads[1].endswith(".db.age.sha256")
    # The marker must only be written after both uploads.
    assert joined.index("last-offhost-backup") > joined.rindex("rclone copyto")


@pytest.mark.parametrize(
    "overrides",
    [
        {"BACKUP_AGE_RECIPIENT": ""},
        {"BACKUP_AGE_RECIPIENT": "not-an-age-key"},
        {"BACKUP_OFFHOST_COMMAND": ""},
        {"BACKUP_OFFHOST_COMMAND": "rclone copyto somewhere"},
    ],
)
def test_missing_or_invalid_configuration_refuses(overrides):
    result = _run(GOOD | overrides, "--dry-run")
    assert result.returncode != 0
    assert "+ " not in result.stdout


def test_unknown_argument_refuses():
    assert _run(GOOD, "--now").returncode == 2
