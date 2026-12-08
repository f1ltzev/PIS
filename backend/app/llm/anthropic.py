"""Anthropic Claude through the public Messages API (POST /v1/messages), with httpx.

The official SDK is not used: it depends on a compiled extension that this development
machine's application control blocks, and plain HTTP is all that is needed here.
"""
import logging

import httpx

from app.core.config import Settings
from app.llm.base import Completion, LLMError

log = logging.getLogger(__name__)
API_VERSION = "2023-06-01"


class AnthropicClient:
    provider = "anthropic"

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        if not settings.anthropic_api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set")
        self.model = settings.anthropic_model
        self._client = httpx.Client(
            base_url=settings.anthropic_base_url,
            timeout=httpx.Timeout(settings.llm_timeout_s, connect=10.0),
            headers={
                "x-api-key": settings.anthropic_api_key.get_secret_value(),
                "anthropic-version": API_VERSION,
                "content-type": "application/json",
            },
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def complete(self, system: str, user: str, max_tokens: int) -> Completion:
        body = {"model": self.model, "max_tokens": max_tokens, "system": system,
                "messages": [{"role": "user", "content": user}]}
        try:
            r = self._client.post("/v1/messages", json=body)
        except httpx.HTTPError as exc:
            raise LLMError(f"request failed: {type(exc).__name__}") from exc
        if r.status_code != 200:
            # The error body is the provider's message; it never contains our key.
            try:
                detail = r.json().get("error", {}).get("type") or r.status_code
            except ValueError:
                detail = r.status_code
            log.warning("llm http error", extra={"status": r.status_code, "detail": str(detail)})
            raise LLMError(f"HTTP {r.status_code} ({detail})")
        data = r.json()
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage") or {}
        return Completion(text=text, model=data.get("model", self.model), input_tokens=usage.get("input_tokens"),
                          output_tokens=usage.get("output_tokens"), stop_reason=data.get("stop_reason"))
