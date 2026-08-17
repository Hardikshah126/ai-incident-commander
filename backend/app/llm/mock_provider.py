"""Deterministic, offline LLMProvider for local development and tests.

No API key, no network calls. By default, both generate_text and
generate_structured derive their output deterministically from a hash of
(system_prompt, prompt) -- same input always produces the same output,
different input produces different output, nothing is random across
process runs.

Tests that need a specific response or a simulated failure can set
`next_response` / `next_data` / `next_error` before calling; each is
consumed once (reset to None after use) so normal deterministic behavior
resumes on the following call.
"""

import enum
import hashlib
import random
import types
import typing
from datetime import date, datetime
from typing import Literal, Union, get_args, get_origin

from pydantic import BaseModel

from app.llm.base import LLMStructuredResponse, LLMTextResponse, LLMUsage, T


class MockProvider:
    def __init__(
        self,
        *,
        model: str = "mock-gemini",
        next_response: str | None = None,
        next_data: BaseModel | None = None,
        next_error: Exception | None = None,
    ) -> None:
        self._model = model
        self.next_response = next_response
        self.next_data = next_data
        self.next_error = next_error

    @property
    def model_name(self) -> str:
        return self._model

    def generate_text(self, prompt: str, *, system_prompt: str | None = None) -> LLMTextResponse:
        if self.next_error is not None:
            error, self.next_error = self.next_error, None
            raise error

        if self.next_response is not None:
            text, self.next_response = self.next_response, None
        else:
            text = self._deterministic_text(prompt, system_prompt)

        return LLMTextResponse(text=text, model=self._model, usage=self._deterministic_usage(prompt))

    def generate_structured(
        self, prompt: str, schema: type[T], *, system_prompt: str | None = None
    ) -> LLMStructuredResponse[T]:
        if self.next_error is not None:
            error, self.next_error = self.next_error, None
            raise error

        if self.next_data is not None:
            data, self.next_data = self.next_data, None
            if not isinstance(data, schema):
                raise TypeError(
                    f"MockProvider.next_data is a {type(data).__name__}, "
                    f"but generate_structured was called with schema {schema.__name__}"
                )
        else:
            seed = self._seed_for(prompt, system_prompt)
            data = _fill_model(schema, random.Random(seed))

        return LLMStructuredResponse(
            data=data,
            model=self._model,
            usage=self._deterministic_usage(prompt),
            raw_text=data.model_dump_json(),
        )

    def _seed_for(self, prompt: str, system_prompt: str | None) -> str:
        digest = hashlib.sha256(f"{system_prompt or ''}|{prompt}".encode()).hexdigest()
        return digest[:16]

    def _deterministic_text(self, prompt: str, system_prompt: str | None) -> str:
        seed = self._seed_for(prompt, system_prompt)
        return f"[mock:{seed}] response to: {prompt[:80]!r}"

    def _deterministic_usage(self, prompt: str) -> LLMUsage:
        prompt_tokens = max(1, len(prompt) // 4)
        completion_tokens = max(1, prompt_tokens // 2)
        return LLMUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        )


def _fill_model(schema: type[BaseModel], rng: random.Random) -> BaseModel:
    values = {name: _fill_value(field.annotation, rng) for name, field in schema.model_fields.items()}
    return schema(**values)


def _fill_value(annotation: object, rng: random.Random) -> object:
    origin = get_origin(annotation)

    # Optional[X] / X | None -> unwrap to X (mock always fills a value,
    # never leaves optional fields as None, so callers get realistic data)
    if origin in (Union, types.UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return _fill_value(args[0], rng)
        return _fill_value(args[0], rng) if args else None

    if origin in (list, typing.List):
        (item_type,) = get_args(annotation) or (str,)
        return [_fill_value(item_type, rng) for _ in range(2)]

    if origin is Literal:
        options = get_args(annotation)
        return options[rng.randrange(len(options))]

    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        members = list(annotation)
        return members[rng.randrange(len(members))]

    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _fill_model(annotation, rng)

    if annotation is str:
        return f"mock-{rng.randrange(16**8):08x}"
    if annotation is bool:
        return rng.choice([True, False])
    if annotation is int:
        return rng.randint(0, 1000)
    if annotation is float:
        return round(rng.uniform(0.0, 1.0), 4)
    if annotation is datetime:
        return datetime(2026, 1, 1)
    if annotation is date:
        return date(2026, 1, 1)

    raise TypeError(
        f"MockProvider cannot auto-fill an unsupported field type: {annotation!r}. "
        "Pass an explicit `next_data` instance for schemas with this field type."
    )
