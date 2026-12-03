"""Release assembly can bind the pushed registry manifest (CD workflow path)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest
from release_fixture import retained_release

from code_review_agent.release import ReleaseRecord, verify_bundle

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "release_record.py"


def _release_record_module():
    spec = importlib.util.spec_from_file_location("release_record_script", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_manifest(root: Path, config_digest: str) -> str:
    raw = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
            "config": {"digest": config_digest},
        }
    ).encode()
    (root / "registry-manifest.json").write_bytes(raw)
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def test_assembly_binds_registry_manifest_digest(tmp_path):
    evidence = tmp_path / "evidence"
    fixture = retained_release(evidence)
    digest = _write_manifest(evidence, fixture["image_digest"])

    record = _release_record_module().assemble(
        evidence, fixture["commit"], manifest_digest=digest
    )

    assert record["registry_manifest_digest"] == digest
    assert record["status"] == "AWAITING_OPERATOR_APPROVAL"
    assert record["approved_by"] is None
    assert "registry-manifest.json" in record["artifact_hashes"]
    ReleaseRecord.model_validate(record)
    verify_bundle(record, evidence)


def test_assembly_rejects_manifest_for_a_different_image(tmp_path):
    evidence = tmp_path / "evidence"
    fixture = retained_release(evidence)
    digest = _write_manifest(evidence, "sha256:" + "d" * 64)

    with pytest.raises(ValueError):
        _release_record_module().assemble(
            evidence, fixture["commit"], manifest_digest=digest
        )


def test_assembly_rejects_wrong_manifest_digest(tmp_path):
    evidence = tmp_path / "evidence"
    fixture = retained_release(evidence)
    _write_manifest(evidence, fixture["image_digest"])

    with pytest.raises(ValueError):
        _release_record_module().assemble(
            evidence, fixture["commit"], manifest_digest="sha256:" + "0" * 64
        )


def test_assembly_without_digest_is_unchanged(tmp_path):
    evidence = tmp_path / "evidence"
    fixture = retained_release(evidence)

    record = _release_record_module().assemble(evidence, fixture["commit"])

    assert "registry_manifest_digest" not in record
