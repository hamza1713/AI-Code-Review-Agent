"""The pinned default LLM model must agree across code, config templates and docs."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from code_review_agent import config
from code_review_agent.models import TelemetryMetrics

ROOT = Path(__file__).resolve().parents[1]


def _env_example_value(name: str) -> str:
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    match = re.search(rf"^{name}=(.*)$", text, re.MULTILINE)
    assert match, f"{name} missing from .env.example"
    return match.group(1).strip()


def test_default_model_is_not_a_preview_id():
    assert "preview" not in config.DEFAULT_LLM_MODEL
    assert config.DEFAULT_LLM_MODEL.startswith("gemini/")


def test_get_model_name_falls_back_to_pinned_default(monkeypatch):
    monkeypatch.delenv("LLM_MODEL", raising=False)
    assert config.get_model_name() == config.DEFAULT_LLM_MODEL


def test_env_example_matches_default():
    assert _env_example_value("LLM_MODEL") == config.DEFAULT_LLM_MODEL
    assert _env_example_value("EVAL_LLM_MODEL") == config.DEFAULT_LLM_MODEL


def test_action_default_matches():
    action = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    assert action["inputs"]["llm_model"]["default"] == config.DEFAULT_LLM_MODEL


def test_readme_table_matches():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"| `LLM_MODEL` | `{config.DEFAULT_LLM_MODEL}` |" in readme


def test_telemetry_model_used_default_matches():
    assert TelemetryMetrics.model_fields["model_used"].default == config.DEFAULT_LLM_MODEL
