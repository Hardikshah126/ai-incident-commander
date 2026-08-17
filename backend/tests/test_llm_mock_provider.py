"""MockProvider: text generation, structured/Pydantic output, determinism,
and simulated success/failure. No network, no API key -- see
app/llm/mock_provider.py."""

import pytest
from pydantic import BaseModel

from app.llm import LLMRateLimitError, MockProvider
from app.llm.base import LLMStructuredResponse, LLMTextResponse


class Hypothesis(BaseModel):
    description: str
    confidence: float
    tags: list[str]


def test_generate_text_returns_normalized_response() -> None:
    provider = MockProvider()

    response = provider.generate_text("what happened to checkout-service?")

    assert isinstance(response, LLMTextResponse)
    assert response.text
    assert response.model == provider.model_name
    assert response.usage is not None
    assert response.usage.total_tokens is not None


def test_generate_structured_returns_validated_instance() -> None:
    provider = MockProvider()

    response = provider.generate_structured("diagnose the incident", Hypothesis)

    assert isinstance(response, LLMStructuredResponse)
    assert isinstance(response.data, Hypothesis)
    assert isinstance(response.data.description, str)
    assert isinstance(response.data.confidence, float)
    assert isinstance(response.data.tags, list)
    assert response.raw_text == response.data.model_dump_json()


def test_same_prompt_produces_identical_output() -> None:
    a = MockProvider()
    b = MockProvider()

    text_a = a.generate_text("what happened?", system_prompt="be terse")
    text_b = b.generate_text("what happened?", system_prompt="be terse")
    assert text_a.text == text_b.text

    struct_a = a.generate_structured("diagnose", Hypothesis)
    struct_b = b.generate_structured("diagnose", Hypothesis)
    assert struct_a.data == struct_b.data


def test_different_prompts_produce_different_output() -> None:
    provider = MockProvider()

    assert provider.generate_text("prompt one").text != provider.generate_text("prompt two").text
    assert (
        provider.generate_structured("prompt one", Hypothesis).data
        != provider.generate_structured("prompt two", Hypothesis).data
    )


def test_next_response_overrides_once_then_reverts_to_deterministic() -> None:
    provider = MockProvider()
    provider.next_response = "a specific canned answer"

    overridden = provider.generate_text("anything")
    reverted = provider.generate_text("anything")

    assert overridden.text == "a specific canned answer"
    assert reverted.text != "a specific canned answer"
    assert provider.next_response is None


def test_next_data_overrides_structured_output_once() -> None:
    provider = MockProvider()
    canned = Hypothesis(description="forced", confidence=1.0, tags=["forced"])
    provider.next_data = canned

    overridden = provider.generate_structured("anything", Hypothesis)
    reverted = provider.generate_structured("anything", Hypothesis)

    assert overridden.data == canned
    assert reverted.data != canned


def test_next_error_simulates_failure_once_then_recovers() -> None:
    provider = MockProvider()
    provider.next_error = LLMRateLimitError("simulated quota exceeded")

    with pytest.raises(LLMRateLimitError, match="simulated quota exceeded"):
        provider.generate_text("hi")

    # one-shot: the next call should succeed normally
    response = provider.generate_text("hi")
    assert response.text
