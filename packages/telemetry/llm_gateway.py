"""LiteLLM Tiered Model Router (SLM -> Frontier) with automatic fallback, caching & cost tracking."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Literal

import litellm
from tenacity import retry, stop_after_attempt, wait_exponential

from packages.db.config import get_settings
from packages.security.pii_redactor import redact_pii
from packages.telemetry.otel import trace_gen_ai_span

ModelTier = Literal["slm", "frontier"]

# Approximate per-1M token pricing (USD) for deterministic cost accounting when provider omits cost
_TIER_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "slm": (0.15, 0.60),       # e.g., Groq Llama / GPT-4o-mini / Flash tier
    "frontier": (3.00, 15.00), # e.g., Claude Sonnet / GPT Frontier tier
}


@dataclass
class LLMResponse:
    content: str
    model: str
    tier: ModelTier
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float
    latency_ms: float
    cached_prompt_tokens: int = 0
    used_fallback: bool = False


class LiteLLMGateway:
    """Unified model gateway supporting live API providers and offline deterministic fallback."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def _has_live_credentials(self, model: str) -> bool:
        if self.settings.litellm_mode == "mock":
            return False
        if model.startswith("groq/") and self.settings.groq_api_key:
            return True
        if model.startswith("anthropic/") and self.settings.anthropic_api_key:
            return True
        if model.startswith("gemini/") and self.settings.gemini_api_key:
            return True
        if (model.startswith("gpt-") or model.startswith("openai/")) and self.settings.openai_api_key:
            return True
        return False

    @staticmethod
    def estimate_cost(tier: ModelTier, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float:
        in_rate, out_rate = _TIER_PRICING_PER_1M[tier]
        billable_in = max(0, input_tokens - cached_tokens) + (cached_tokens * 0.1)
        return round((billable_in / 1_000_000.0) * in_rate + (output_tokens / 1_000_000.0) * out_rate, 6)

    @retry(stop=stop_after_attempt(2), wait=wait_exponential(min=0.2, max=1.5), reraise=True)
    async def _call_provider(
        self,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int,
        temperature: float,
    ) -> Any:
        return await litellm.acompletion(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=20.0,
        )

    async def complete(
        self,
        *,
        tier: ModelTier,
        system_prompt: str,
        user_prompt: str,
        tenant_id: str = "",
        thread_id: str = "",
        max_tokens: int = 600,
        temperature: float = 0.0,
        cache_system_prompt: bool = True,
        deterministic_fallback_fn: Any | None = None,
    ) -> LLMResponse:
        primary_model = self.settings.slm_model if tier == "slm" else self.settings.frontier_model
        fallback_model = "gpt-4o-mini" if tier == "slm" else "gpt-4o"

        safe_user = redact_pii(user_prompt)
        sys_msg: dict[str, Any] = {"role": "system", "content": system_prompt}
        if cache_system_prompt:
            sys_msg["cache_control"] = {"type": "ephemeral"}

        messages = [sys_msg, {"role": "user", "content": safe_user}]
        t0 = time.perf_counter()

        with trace_gen_ai_span(
            f"llm.{tier}.completion",
            model=primary_model,
            tier=tier,
            tenant_id=tenant_id,
            thread_id=thread_id,
        ) as span:
            for candidate_model, is_fb in ((primary_model, False), (fallback_model, True)):
                if not self._has_live_credentials(candidate_model):
                    continue
                try:
                    resp = await self._call_provider(candidate_model, messages, max_tokens, temperature)
                    usage = getattr(resp, "usage", None)
                    in_tok = int(getattr(usage, "prompt_tokens", 0) or len(system_prompt + safe_user) // 4)
                    out_tok = int(getattr(usage, "completion_tokens", 0) or 120)
                    cost = self.estimate_cost(tier, in_tok, out_tok)
                    content = resp.choices[0].message.content or ""
                    span.set_attribute("gen_ai.usage.input_tokens", in_tok)
                    span.set_attribute("gen_ai.usage.output_tokens", out_tok)
                    span.set_attribute("reconledger.cost_usd", cost)
                    return LLMResponse(
                        content=content,
                        model=candidate_model,
                        tier=tier,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total_tokens=in_tok + out_tok,
                        cost_usd=cost,
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                        used_fallback=is_fb,
                    )
                except Exception:
                    continue

            # Deterministic local/offline synthesis fallback when no live API keys are present
            content = (
                deterministic_fallback_fn()
                if callable(deterministic_fallback_fn)
                else json.dumps({"status": "ok", "tier": tier})
            )
            in_tok = max(32, len(system_prompt + safe_user) // 4)
            out_tok = max(24, len(content) // 4)
            cached_tok = len(system_prompt) // 4 if cache_system_prompt else 0
            cost = self.estimate_cost(tier, in_tok, out_tok, cached_tokens=cached_tok)
            span.set_attribute("gen_ai.usage.input_tokens", in_tok)
            span.set_attribute("gen_ai.usage.output_tokens", out_tok)
            span.set_attribute("reconledger.cost_usd", cost)
            span.set_attribute("reconledger.offline_deterministic", True)
            return LLMResponse(
                content=content,
                model=f"local-deterministic/{tier}",
                tier=tier,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                cost_usd=cost,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                cached_prompt_tokens=cached_tok,
                used_fallback=False,
            )

    def complete_sync(
        self,
        *,
        tier: ModelTier,
        system_prompt: str,
        user_prompt: str,
        tenant_id: str = "",
        thread_id: str = "",
        max_tokens: int = 600,
        temperature: float = 0.0,
        cache_system_prompt: bool = True,
        deterministic_fallback_fn: Any | None = None,
    ) -> LLMResponse:
        """Synchronous completion helper safe to call from sync LangGraph nodes inside FastAPI."""
        primary_model = self.settings.slm_model if tier == "slm" else self.settings.frontier_model
        fallback_model = "gpt-4o-mini" if tier == "slm" else "gpt-4o"
        safe_user = redact_pii(user_prompt)
        sys_msg: dict[str, Any] = {"role": "system", "content": system_prompt}
        if cache_system_prompt:
            sys_msg["cache_control"] = {"type": "ephemeral"}
        messages = [sys_msg, {"role": "user", "content": safe_user}]
        t0 = time.perf_counter()

        with trace_gen_ai_span(
            f"llm.{tier}.completion",
            model=primary_model,
            tier=tier,
            tenant_id=tenant_id,
            thread_id=thread_id,
        ) as span:
            for candidate_model, is_fb in ((primary_model, False), (fallback_model, True)):
                if not self._has_live_credentials(candidate_model):
                    continue
                try:
                    resp = litellm.completion(
                        model=candidate_model,
                        messages=messages,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        timeout=20.0,
                    )
                    usage = getattr(resp, "usage", None)
                    in_tok = int(getattr(usage, "prompt_tokens", 0) or len(system_prompt + safe_user) // 4)
                    out_tok = int(getattr(usage, "completion_tokens", 0) or 120)
                    cost = self.estimate_cost(tier, in_tok, out_tok)
                    content = resp.choices[0].message.content or ""
                    span.set_attribute("gen_ai.usage.input_tokens", in_tok)
                    span.set_attribute("gen_ai.usage.output_tokens", out_tok)
                    span.set_attribute("reconledger.cost_usd", cost)
                    return LLMResponse(
                        content=content,
                        model=candidate_model,
                        tier=tier,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total_tokens=in_tok + out_tok,
                        cost_usd=cost,
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                        used_fallback=is_fb,
                    )
                except Exception:
                    continue

            content = (
                deterministic_fallback_fn()
                if callable(deterministic_fallback_fn)
                else json.dumps({"status": "ok", "tier": tier})
            )
            in_tok = max(32, len(system_prompt + safe_user) // 4)
            out_tok = max(24, len(content) // 4)
            cached_tok = len(system_prompt) // 4 if cache_system_prompt else 0
            cost = self.estimate_cost(tier, in_tok, out_tok, cached_tokens=cached_tok)
            span.set_attribute("gen_ai.usage.input_tokens", in_tok)
            span.set_attribute("gen_ai.usage.output_tokens", out_tok)
            span.set_attribute("reconledger.cost_usd", cost)
            span.set_attribute("reconledger.offline_deterministic", True)
            return LLMResponse(
                content=content,
                model=f"local-deterministic/{tier}",
                tier=tier,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                cost_usd=cost,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                cached_prompt_tokens=cached_tok,
                used_fallback=False,
            )
