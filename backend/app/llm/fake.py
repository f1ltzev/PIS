"""Deterministic stand-in for tests: returns a fixed reply and records what it was sent."""
from app.llm.base import Completion, LLMError


class FakeLLM:
    provider = "fake"

    def __init__(self, reply: str | None = None, *, model: str = "fake-model", error: bool = False):
        self.model = model
        self.reply = reply
        self.error = error
        self.calls: list[dict] = []

    def complete(self, system: str, user: str, max_tokens: int) -> Completion:
        self.calls.append({"system": system, "user": user, "max_tokens": max_tokens})
        if self.error or self.reply is None:
            raise LLMError("fake failure")
        return Completion(text=self.reply, model=self.model, input_tokens=len(user) // 4, output_tokens=len(self.reply) // 4,
                          stop_reason="end_turn")
