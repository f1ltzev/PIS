from functools import lru_cache

from app.core.config import get_settings
from app.llm.base import Completion, LLMClient, LLMError

__all__ = ["Completion", "LLMClient", "LLMError", "get_llm"]


@lru_cache
def _client() -> LLMClient:
    from app.llm.anthropic import AnthropicClient

    return AnthropicClient(get_settings())


def get_llm() -> LLMClient | None:
    """FastAPI dependency: the configured model client, or None when no key is set."""
    if not get_settings().anthropic_api_key:
        return None
    return _client()
