"""Anthropic provider (official SDK, Messages API), for using your own Anthropic API key."""

from __future__ import annotations

import time
from typing import Any

import anthropic

from .base import CreditExhausted, LLMError, LLMMessage, LLMRequest, LLMResponse

# USD per million tokens: input, output, cache write, cache read. The API reports tokens, not cost, and the daily
# budget guard needs cost. Haiku 5.5 rates are for prompts up to 100k tokens, which all JobOS prompts are.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
    "claude-sonnet-5": (2.00, 10.00, 2.50, 0.20),
}
_UNKNOWN_PRICE = (10.00, 50.00, 12.50, 1.00)  # over-estimate, so the budget guard errs on the safe side
_MIN_CACHE_CHARS = 4000
# max_tokens also has to hold the model's thinking, so very small task limits are raised to this
_MIN_MAX_TOKENS = 4000


def model_id(model: str) -> str:
    """Accept OpenRouter spellings too: ``anthropic/claude-haiku-5.5`` → ``claude-haiku-5-5``."""
    return model.removeprefix("anthropic/").replace(".", "-")


def _blocks(m: LLMMessage) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for text, stable in ((m.cached_prefix, True), (m.content, m.role == "system")):
        if not text:
            continue
        block: dict[str, Any] = {"type": "text", "text": text}
        if stable and len(text) >= _MIN_CACHE_CHARS:
            block["cache_control"] = {"type": "ephemeral"}
        blocks.append(block)
    return blocks or [{"type": "text", "text": "(empty)"}]


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, effort: str = "low", client: Any = None):
        self.effort = effort
        self._client = client or anthropic.Anthropic(api_key=api_key, max_retries=4)

    def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        model = model_id(model)
        system = [b for m in request.messages if m.role == "system" for b in _blocks(m)]
        params: dict[str, Any] = {
            "model": model,
            "max_tokens": max(request.max_tokens, _MIN_MAX_TOKENS),
            "messages": [{"role": m.role, "content": _blocks(m)} for m in request.messages if m.role != "system"],
            "output_config": {"effort": self.effort},
        }
        if system:
            params["system"] = system
        # temperature is deliberately not sent: current Claude models reject non-default sampling settings
        if model == "claude-sonnet-5-5":  # let the API retry a declined request on a fallback model
            params["betas"] = ["server-side-fallback-2026-07-01"]
            params["fallbacks"] = "default"
        started = time.monotonic()
        try:
            with self._client.beta.messages.stream(**params) as stream:
                msg = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise LLMError("anthropic: the API key was rejected (check JOBOS_ANTHROPIC_API_KEY)") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code == 402 or "credit balance" in exc.message.lower():
                raise CreditExhausted("anthropic: the account is out of credit; add credit in the Claude Console "
                                      "— JobOS resumes by itself") from exc
            raise LLMError(f"anthropic HTTP {exc.status_code}: {str(exc.message)[:300]}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"anthropic: connection failed: {exc}") from exc
        if msg.stop_reason == "refusal":
            raise LLMError("anthropic: the model declined this request")
        usage = msg.usage
        written = usage.cache_creation_input_tokens or 0
        read = usage.cache_read_input_tokens or 0
        p_in, p_out, p_write, p_read = PRICES.get(msg.model, PRICES.get(model, _UNKNOWN_PRICE))
        cost = (usage.input_tokens * p_in + usage.output_tokens * p_out + written * p_write + read * p_read) / 1e6
        return LLMResponse(
            text="".join(b.text for b in msg.content if b.type == "text"),
            provider=self.name,
            model=msg.model,
            input_tokens=usage.input_tokens + written + read,
            output_tokens=usage.output_tokens,
            cost_usd=cost,
            latency_ms=int((time.monotonic() - started) * 1000),
            raw={"id": msg.id, "finish_reason": "length" if msg.stop_reason == "max_tokens" else msg.stop_reason,
                 "cached_tokens": read},
        )
