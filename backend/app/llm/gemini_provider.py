"""Gemini implementation of LLMProvider.

All google-genai SDK usage is isolated to this file -- nothing outside
app/llm/ imports `google.genai`, and callers only ever see LLMTextResponse
/ LLMStructuredResponse / the app/llm/errors.py exceptions, never raw SDK
objects. See docs/ARCHITECTURE.md §6 and docs/DECISIONS.md ADR-001.
"""

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import ValidationError

from app.llm.base import LLMStructuredResponse, LLMTextResponse, LLMUsage, T
from app.llm.errors import (
    LLMAuthenticationError,
    LLMMalformedResponseError,
    LLMProviderError,
    LLMProviderFailure,
    LLMProviderUnavailableError,
    LLMRateLimitError,
)


class GeminiProvider:
    def __init__(self, *, api_key: str, model: str) -> None:
        if not api_key:
            # Fails fast at construction, before any network call -- never
            # silently falls back to an unauthenticated request.
            raise LLMAuthenticationError(
                "Gemini API key is not configured. Set GEMINI_API_KEY, or set "
                "LLM_PROVIDER=mock to run without one."
            )
        self._model = model
        self._client = genai.Client(api_key=api_key)

    @property
    def model_name(self) -> str:
        return self._model

    def generate_text(self, prompt: str, *, system_prompt: str | None = None) -> LLMTextResponse:
        config = genai_types.GenerateContentConfig(system_instruction=system_prompt) if system_prompt else None
        try:
            response = self._client.models.generate_content(model=self._model, contents=prompt, config=config)
        except Exception as exc:
            raise self._normalize_error(exc) from exc

        return LLMTextResponse(
            text=response.text or "", model=self._model, usage=self._extract_usage(response)
        )

    def generate_structured(
        self, prompt: str, schema: type[T], *, system_prompt: str | None = None
    ) -> LLMStructuredResponse[T]:
        config = genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=schema,
        )
        try:
            response = self._client.models.generate_content(model=self._model, contents=prompt, config=config)
        except Exception as exc:
            raise self._normalize_error(exc) from exc

        raw_text = response.text or ""
        try:
            data = schema.model_validate_json(raw_text)
        except ValidationError as exc:
            raise LLMMalformedResponseError(
                f"Gemini response did not match schema {schema.__name__}: {exc}"
            ) from exc

        return LLMStructuredResponse(
            data=data, model=self._model, usage=self._extract_usage(response), raw_text=raw_text
        )

    def _extract_usage(self, response: object) -> LLMUsage | None:
        meta = getattr(response, "usage_metadata", None)
        if meta is None:
            return None
        return LLMUsage(
            prompt_tokens=getattr(meta, "prompt_token_count", None),
            completion_tokens=getattr(meta, "candidates_token_count", None),
            total_tokens=getattr(meta, "total_token_count", None),
        )

    def _normalize_error(self, exc: Exception) -> LLMProviderError:
        if isinstance(exc, genai_errors.APIError):
            code = exc.code
            if code in (401, 403):
                return LLMAuthenticationError(str(exc))
            if code == 429:
                return LLMRateLimitError(str(exc))
            if code is not None and code >= 500:
                return LLMProviderUnavailableError(str(exc))
            return LLMProviderFailure(str(exc))
        # Not an SDK-recognized API error -- most likely a network/DNS/
        # timeout failure reaching Gemini at all.
        return LLMProviderUnavailableError(f"Could not reach Gemini: {exc}")
