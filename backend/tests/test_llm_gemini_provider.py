"""GeminiProvider: construction, response normalization, structured-output
validation failure, and error normalization -- all against fakes/mocks of
the google-genai SDK, never a real API call. Constructing a client object
with a fake key makes no network call by itself (only generate_content
would); we monkeypatch that method directly so no real request is ever
attempted."""

import pytest
from google.genai import errors as genai_errors
from pydantic import BaseModel

from app.llm import GeminiProvider
from app.llm.errors import (
    LLMAuthenticationError,
    LLMMalformedResponseError,
    LLMProviderFailure,
    LLMProviderUnavailableError,
    LLMRateLimitError,
)

FAKE_API_KEY = "fake-test-key-not-real"


class Hypothesis(BaseModel):
    description: str
    confidence: float


class _FakeUsageMetadata:
    def __init__(self, prompt_token_count: int, candidates_token_count: int, total_token_count: int) -> None:
        self.prompt_token_count = prompt_token_count
        self.candidates_token_count = candidates_token_count
        self.total_token_count = total_token_count


class _FakeResponse:
    def __init__(self, text: str, usage_metadata: _FakeUsageMetadata | None = None) -> None:
        self.text = text
        self.usage_metadata = usage_metadata


def _provider() -> GeminiProvider:
    return GeminiProvider(api_key=FAKE_API_KEY, model="gemini-2.0-flash")


def test_construction_requires_a_key_and_never_stores_it_as_a_readable_attribute() -> None:
    with pytest.raises(LLMAuthenticationError):
        GeminiProvider(api_key="", model="gemini-2.0-flash")

    provider = _provider()

    assert FAKE_API_KEY not in repr(provider)
    assert all(FAKE_API_KEY != value for value in vars(provider).values())


def test_generate_text_normalizes_a_fake_response(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _provider()
    fake_response = _FakeResponse(
        text="checkout-service is returning elevated 5xx errors",
        usage_metadata=_FakeUsageMetadata(prompt_token_count=12, candidates_token_count=8, total_token_count=20),
    )
    monkeypatch.setattr(provider._client.models, "generate_content", lambda **kwargs: fake_response)

    response = provider.generate_text("what happened?")

    assert response.text == fake_response.text
    assert response.model == "gemini-2.0-flash"
    assert response.usage is not None
    assert response.usage.prompt_tokens == 12
    assert response.usage.completion_tokens == 8
    assert response.usage.total_tokens == 20


def test_generate_structured_normalizes_a_fake_response(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _provider()
    fake_response = _FakeResponse(text='{"description": "db saturation", "confidence": 0.8}')
    monkeypatch.setattr(provider._client.models, "generate_content", lambda **kwargs: fake_response)

    response = provider.generate_structured("diagnose", Hypothesis)

    assert response.data == Hypothesis(description="db saturation", confidence=0.8)
    assert response.raw_text == fake_response.text


def test_generate_structured_raises_on_malformed_json(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _provider()
    fake_response = _FakeResponse(text="not valid json at all")
    monkeypatch.setattr(provider._client.models, "generate_content", lambda **kwargs: fake_response)

    with pytest.raises(LLMMalformedResponseError):
        provider.generate_structured("diagnose", Hypothesis)


def test_generate_structured_raises_on_json_missing_required_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _provider()
    fake_response = _FakeResponse(text='{"description": "missing confidence field"}')
    monkeypatch.setattr(provider._client.models, "generate_content", lambda **kwargs: fake_response)

    with pytest.raises(LLMMalformedResponseError):
        provider.generate_structured("diagnose", Hypothesis)


@pytest.mark.parametrize(
    ("code", "status", "expected"),
    [
        (401, "UNAUTHENTICATED", LLMAuthenticationError),
        (403, "PERMISSION_DENIED", LLMAuthenticationError),
        (429, "RESOURCE_EXHAUSTED", LLMRateLimitError),
        (500, "INTERNAL", LLMProviderUnavailableError),
        (503, "UNAVAILABLE", LLMProviderUnavailableError),
        (400, "INVALID_ARGUMENT", LLMProviderFailure),
    ],
)
def test_api_errors_are_normalized_to_the_right_application_error(
    monkeypatch: pytest.MonkeyPatch, code: int, status: str, expected: type[Exception]
) -> None:
    provider = _provider()

    def raise_api_error(**kwargs: object) -> None:
        raise genai_errors.APIError(code, {"error": {"message": "simulated", "status": status}})

    monkeypatch.setattr(provider._client.models, "generate_content", raise_api_error)

    with pytest.raises(expected):
        provider.generate_text("what happened?")


def test_non_api_exception_is_normalized_to_provider_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _provider()

    def raise_network_error(**kwargs: object) -> None:
        raise ConnectionError("DNS resolution failed")

    monkeypatch.setattr(provider._client.models, "generate_content", raise_network_error)

    with pytest.raises(LLMProviderUnavailableError):
        provider.generate_text("what happened?")
