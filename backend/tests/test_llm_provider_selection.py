"""Provider selection/configuration (app/llm/factory.py), and that the
application runs in mock mode with no Gemini API key configured -- the
project must remain usable at ₹0. No network calls, no real key."""

from pydantic import SecretStr

from app.config import Settings
from app.llm import GeminiProvider, MockProvider, get_llm_provider


def test_default_settings_select_mock_provider() -> None:
    settings = Settings()

    assert settings.llm_provider == "mock"

    provider = get_llm_provider(settings)

    assert isinstance(provider, MockProvider)


def test_mock_provider_selected_with_no_gemini_key_at_all() -> None:
    settings = Settings(llm_provider="mock", gemini_api_key=SecretStr(""))

    provider = get_llm_provider(settings)

    assert isinstance(provider, MockProvider)
    # proves usability end to end with zero Gemini configuration
    response = provider.generate_text("is this working without a key?")
    assert response.text


def test_gemini_provider_selected_when_configured_with_a_key() -> None:
    settings = Settings(
        llm_provider="gemini", gemini_api_key=SecretStr("fake-test-key-not-real"), gemini_model="gemini-2.0-flash"
    )

    provider = get_llm_provider(settings)

    assert isinstance(provider, GeminiProvider)
    assert provider.model_name == "gemini-2.0-flash"


def test_settings_repr_never_exposes_the_raw_api_key() -> None:
    settings = Settings(llm_provider="gemini", gemini_api_key=SecretStr("super-secret-value"))

    rendered = repr(settings)

    assert "super-secret-value" not in rendered
    assert "**********" in rendered or "SecretStr" in rendered
