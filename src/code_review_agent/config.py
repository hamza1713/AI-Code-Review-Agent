"""
Configuration and Environment Management for AI Code Review Agent.
"""

import logging
import os
import sys
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

# Ensure UTF-8 stdout/stderr on Windows to avoid 'charmap' encoding errors in CLI/CrewAI event bus
if sys.platform == "win32":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ── 0. Silence noisy third-party loggers before anything else ─────────────────
# Disable the OpenTelemetry OTLP exporter (no collector running locally)
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
# Suppress the CrewAI update-check banner and telemetry
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")

# Load environment variables from .env file
# Explicit process environment wins; .env only fills missing configuration.
_project_root = Path(__file__).resolve().parent.parent.parent
_env_file = _project_root / ".env"

if _env_file.exists():
    load_dotenv(str(_env_file), override=False)
else:
    dotenv_path = find_dotenv(usecwd=True)
    if dotenv_path:
        load_dotenv(dotenv_path, override=False)

# ── 1. API Key normalisation ───────────────────────────────────────────────────
# LiteLLM (used by CrewAI) reads GEMINI_API_KEY or GOOGLE_API_KEY.
# We prefer GEMINI_API_KEY from .env; expose it under GOOGLE_API_KEY so
# LiteLLM can find it without duplication.  Never overwrite an explicitly
# set GOOGLE_API_KEY so we don't shadow a GCP service-account credential.
_gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
_google_key = os.getenv("GOOGLE_API_KEY", "").strip()

if _gemini_key and not _google_key:
    # Only GEMINI_API_KEY supplied → mirror it for LiteLLM
    os.environ["GOOGLE_API_KEY"] = _gemini_key
elif _google_key and not _gemini_key:
    # Only GOOGLE_API_KEY supplied → mirror it for completeness
    os.environ["GEMINI_API_KEY"] = _google_key
# If both are set and equal, nothing to do.
# If both are set and different, keep them as-is (user knows what they're doing).

# ── 2. Model / token defaults ─────────────────────────────────────────────────
# Pinned GA default; keep .env.example, action.yml, README and models.py in sync
# (enforced by tests/test_default_model_consistency.py).
DEFAULT_LLM_MODEL: str = "gemini/gemini-3.8-flash"
LLM_MODEL: str = os.getenv("LLM_MODEL", DEFAULT_LLM_MODEL).strip()
DEFAULT_MAX_TOKENS: int = int(os.getenv("MAX_TOKENS", "4096"))


def setup_logging(level=logging.INFO):
    """Configure structured logging for the application."""
    from code_review_agent.structured_logging import RedactedJSONFormatter

    handler = logging.StreamHandler()
    handler.setFormatter(RedactedJSONFormatter())
    logging.basicConfig(level=level, handlers=[handler])
    # Quiet down noisy third-party loggers
    logging.getLogger("opentelemetry").setLevel(logging.ERROR)
    logging.getLogger("opentelemetry.exporter").setLevel(logging.CRITICAL)
    logging.getLogger("google_genai._api_client").setLevel(logging.ERROR)
    logging.getLogger("crewai").setLevel(logging.WARNING)
    return logging.getLogger("code_review_agent")


logger = setup_logging()


def get_gemini_api_key() -> str:
    """Retrieve Google Gemini API Key from environment."""
    key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not key:
        logger.warning("No Gemini API key found. Set GEMINI_API_KEY in your .env file.")
    return key


def get_github_token() -> str:
    """Retrieve GitHub Personal Access Token or App Installation Token."""
    return os.getenv("GITHUB_TOKEN", "")


def get_webhook_secret() -> str:
    """Retrieve GitHub Webhook HMAC Secret."""
    return os.getenv("GITHUB_WEBHOOK_SECRET", "")


def get_serper_api_key() -> str:
    """Retrieve Serper API Key for online security intelligence search."""
    return os.getenv("SERPER_API_KEY", "")


def get_openai_api_key() -> str:
    """Retrieve OpenAI API Key from environment."""
    return os.getenv("OPENAI_API_KEY", "").strip()


def get_anthropic_api_key() -> str:
    """Retrieve Anthropic API Key from environment."""
    return os.getenv("ANTHROPIC_API_KEY", "").strip()


def get_groq_api_key() -> str:
    """Retrieve Groq API Key from environment."""
    return os.getenv("GROQ_API_KEY", "").strip()


def get_ollama_base_url() -> str:
    """Retrieve Ollama Base URL from environment (default: http://localhost:11434)."""
    return os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip()


def get_model_name() -> str:
    """Retrieve configured LLM model identifier."""
    return os.getenv("LLM_MODEL", DEFAULT_LLM_MODEL).strip()


def get_fallback_model_name() -> str | None:
    """Optional same-provider model used only when the primary is overloaded.

    Unset (the default) means no fallback: an overloaded primary fails the model
    stage and the review falls back to deterministic evidence, as before.
    """
    value = os.getenv("LLM_FALLBACK_MODEL", "").strip()
    return value or None


def deployment_mode() -> str:
    mode = os.getenv("APP_ENV", "production").lower()
    if mode not in {"production", "development"}:
        raise ValueError("APP_ENV must be production or development")
    return mode


def verifier_enabled() -> bool:
    return os.getenv("REVIEW_ENABLE_ADVERSARIAL_VERIFIER", "true").lower() == "true"


def explicit_verifier_model() -> str | None:
    return os.getenv("SECONDARY_REVIEW_MODEL") or os.getenv("REVIEW_MODEL") or None


def browser_result_ttl_seconds() -> int:
    seconds = int(os.getenv("REVIEW_BROWSER_RESULT_TTL_SECONDS", "86400"))
    if not 1 <= seconds <= 31_536_000:
        raise ValueError("REVIEW_BROWSER_RESULT_TTL_SECONDS must be 1 to 31536000")
    return seconds


def get_max_tokens() -> int:
    """Retrieve max_tokens setting for LLM calls (default: 4096)."""
    return int(os.getenv("MAX_TOKENS", "4096"))
