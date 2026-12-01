"""Explicit same-provider model fallback: when it triggers, when it must not, and how it is recorded."""

import httpx
import pytest

from code_review_agent.access_policy import validate_configuration
from code_review_agent.llm_factory import (
    FallbackProviderLLM,
    LLMFactory,
    ProviderLLM,
    ProviderOutputError,
    ProviderUnavailableError,
)
from code_review_agent.observability.telemetry import TelemetryTracker
from code_review_agent.reviewer_profile import build_profile

PRIMARY = "gemini/gemini-3.8-flash"
FALLBACK = "gemini/gemini-3.5-flash"
OK = {
    "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{}"}]}}],
    "usageMetadata": {"promptTokenCount": 2, "candidatesTokenCount": 3, "totalTokenCount": 5},
}


@pytest.fixture(autouse=True)
def gemini_env(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", PRIMARY)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("LLM_FALLBACK_MODEL", raising=False)
    # Skip the 1 s retry back-off in the primary's own retry.
    monkeypatch.setattr("code_review_agent.llm_factory.time.sleep", lambda _s: None)


def install(monkeypatch, respond):
    original = httpx.Client
    monkeypatch.setattr(
        "code_review_agent.llm_factory.httpx.Client",
        lambda **kw: original(transport=httpx.MockTransport(respond), **kw),
    )


def model_of(request: httpx.Request) -> str:
    return request.url.path.rsplit("/", 1)[-1].split(":", 1)[0]


def test_no_fallback_by_default(monkeypatch):
    llm = LLMFactory.create_llm()
    assert type(llm) is ProviderLLM
    install(monkeypatch, lambda r: httpx.Response(503, json={}))
    with pytest.raises(ProviderUnavailableError, match="HTTP 503"):
        llm.call_response("review")


def test_overloaded_primary_uses_fallback(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODEL", FALLBACK)
    calls = []

    def respond(request):
        calls.append(model_of(request))
        if model_of(request) == "gemini-3.8-flash":
            return httpx.Response(503, json={"error": {"message": "high demand"}})
        return httpx.Response(200, json=OK)

    install(monkeypatch, respond)
    llm = LLMFactory.create_llm()
    assert isinstance(llm, FallbackProviderLLM) and isinstance(llm, ProviderLLM)
    assert llm.model == PRIMARY
    response = llm.call_response("review")
    assert response.model == FALLBACK
    # The primary keeps its own single retry before the fallback is tried.
    assert calls == ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.5-flash"]


def test_connection_failure_uses_fallback(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODEL", FALLBACK)

    def respond(request):
        if model_of(request) == "gemini-3.8-flash":
            raise httpx.ConnectError("unreachable", request=request)
        return httpx.Response(200, json=OK)

    install(monkeypatch, respond)
    assert LLMFactory.create_llm().call_response("review").model == FALLBACK


@pytest.mark.parametrize(
    "status, error",
    [(400, RuntimeError), (401, RuntimeError), (200, ProviderOutputError)],
)
def test_no_fallback_for_bad_requests_or_bad_output(monkeypatch, status, error):
    monkeypatch.setenv("LLM_FALLBACK_MODEL", FALLBACK)
    calls = []

    def respond(request):
        calls.append(model_of(request))
        body = {"candidates": [{"finishReason": "SAFETY"}]} if status == 200 else {}
        return httpx.Response(status, json=body)

    install(monkeypatch, respond)
    with pytest.raises(error):
        LLMFactory.create_llm().call_response("review")
    assert "gemini-3.5-flash" not in calls


def test_explicit_model_never_falls_back(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODEL", FALLBACK)
    assert type(LLMFactory.create_llm(model_name="gemini/gemini-3.6-flash")) is ProviderLLM


def test_cross_provider_fallback_is_refused(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "openai/gpt-5")
    with pytest.raises(PermissionError, match="same provider"):
        LLMFactory.create_llm()
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("REVIEW_REQUIRE_AUTH", "false")
    with pytest.raises(PermissionError, match="same provider"):
        validate_configuration()


def test_fallback_changes_reviewer_profile(monkeypatch):
    without = build_profile()
    monkeypatch.setenv("LLM_FALLBACK_MODEL", FALLBACK)
    with_fallback = build_profile()
    assert with_fallback.configuration["fallback_model"] == FALLBACK
    assert with_fallback.profile_id != without.profile_id


def test_telemetry_records_answering_models():
    primary_only = TelemetryTracker(model_name=PRIMARY)
    primary_only.start()
    metrics = primary_only.stop(token_usage={"models": [PRIMARY]})
    assert metrics.fallback_used is False and metrics.model_used == PRIMARY

    fell_back = TelemetryTracker(model_name=PRIMARY)
    fell_back.start()
    metrics = fell_back.stop(token_usage={"models": [FALLBACK]})
    assert metrics.fallback_used is True
    assert metrics.model_used == FALLBACK and metrics.models_used == [FALLBACK]

    mixed = TelemetryTracker(model_name=PRIMARY)
    mixed.start()
    metrics = mixed.stop(
        token_usage={"models": [FALLBACK, PRIMARY], "prompt_tokens": 4, "completion_tokens": 6, "source": "PROVIDER_REPORTED"}
    )
    assert metrics.fallback_used is True and metrics.model_used == PRIMARY
    # Tokens from two models are not priced at one model's rate.
    assert metrics.estimated_cost_usd is None
