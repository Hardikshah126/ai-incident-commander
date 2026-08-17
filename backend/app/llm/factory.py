"""Provider selection: LLM_PROVIDER env var -> a concrete LLMProvider.

Takes an explicit `Settings` instead of always reaching for the process
singleton so provider-selection logic is testable without mutating global
state or environment variables between tests.
"""

from app.config import Settings, get_settings
from app.llm.base import LLMProvider
from app.llm.gemini_provider import GeminiProvider
from app.llm.mock_provider import MockProvider


def get_llm_provider(settings: Settings | None = None) -> LLMProvider:
    settings = settings or get_settings()

    if settings.llm_provider == "gemini":
        return GeminiProvider(
            api_key=settings.gemini_api_key.get_secret_value(), model=settings.gemini_model
        )

    return MockProvider(model=f"mock-{settings.gemini_model}")
