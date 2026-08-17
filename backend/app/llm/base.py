"""The provider-agnostic LLM boundary.

Future agents depend on `LLMProvider` (and the response types below) only
-- never on a concrete provider's SDK classes. See docs/ARCHITECTURE.md §6
and docs/DECISIONS.md ADR-001.

Deliberately small: text generation, structured/Pydantic output generation,
model identification, and best-effort usage metadata. Nothing else.
"""

from typing import Generic, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMUsage(BaseModel):
    """Best-effort token accounting. All fields optional -- not every
    provider (or every response) exposes usage data."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class LLMTextResponse(BaseModel):
    text: str
    model: str
    usage: LLMUsage | None = None


class LLMStructuredResponse(BaseModel, Generic[T]):
    data: T
    model: str
    usage: LLMUsage | None = None
    raw_text: str | None = None


class LLMProvider(Protocol):
    """Every concrete provider (GeminiProvider, MockProvider, ...)
    implements this shape."""

    @property
    def model_name(self) -> str: ...

    def generate_text(
        self, prompt: str, *, system_prompt: str | None = None
    ) -> LLMTextResponse:
        """Free-form text generation."""
        ...

    def generate_structured(
        self, prompt: str, schema: type[T], *, system_prompt: str | None = None
    ) -> LLMStructuredResponse[T]:
        """Generate output validated against `schema`. Raises
        LLMMalformedResponseError (app/llm/errors.py) if the provider's
        response cannot be validated against it."""
        ...
