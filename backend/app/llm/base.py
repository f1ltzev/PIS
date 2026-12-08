"""Provider-independent LLM contract (plan, phase 7).

The model gets text in and returns text out: no tools, no function calling, no access to
connectors or SQL. Everything it sees is assembled by app.services.synthesis from a bounded,
already-retrieved evidence set.
"""
from dataclasses import dataclass
from typing import Protocol


class LLMError(Exception):
    """The provider could not produce a completion (network, HTTP error, refusal, bad output)."""


@dataclass(frozen=True, slots=True)
class Completion:
    text: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    stop_reason: str | None = None


class LLMClient(Protocol):
    provider: str
    model: str

    def complete(self, system: str, user: str, max_tokens: int) -> Completion: ...
