"""Application-level LLM error types.

Every provider normalizes its own SDK/HTTP errors into these -- callers
(agents, later milestones) never need to catch a provider-specific
exception type. Deliberately no retry/backoff here; that belongs to the
agent runtime/orchestration milestones (see docs/ROADMAP.md Milestone 5+).
"""


class LLMProviderError(Exception):
    """Base class for all LLM provider errors."""


class LLMProviderUnavailableError(LLMProviderError):
    """The provider could not be reached at all (network/DNS/timeout, or a
    5xx from the provider's own infrastructure)."""


class LLMAuthenticationError(LLMProviderError):
    """The API key is missing, invalid, or rejected by the provider."""


class LLMRateLimitError(LLMProviderError):
    """The provider rejected the request due to a rate or quota limit."""


class LLMMalformedResponseError(LLMProviderError):
    """The provider returned a response that could not be parsed/validated
    into the requested structured schema."""


class LLMProviderFailure(LLMProviderError):
    """A generic/unexpected provider failure not covered by a more specific
    error type above (e.g. a 400 Bad Request unrelated to auth/rate limits)."""
