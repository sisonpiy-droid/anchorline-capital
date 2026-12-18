"""Dual-provider LLM Gateway (OpenRouter -> Gemini Direct -> Deterministic Fallback).

Every live call captures exact prompt/completion tokens, strips secrets from
errors, enforces a hard timeout, validates JSON output, and logs real micro-USD
operating costs to CostTracker. Never fabricates token usage in fallback mode.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from anchorline.audit.costs import CostTracker
from anchorline.config.settings import Settings


@dataclass(frozen=True)
class LLMResult:
    ok: bool
    data: dict[str, Any]
    provider: str
    model: str
    execution_mode: str  # LIVE_LLM | DETERMINISTIC_FALLBACK
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_micro_usd: int = 0
    latency_ms: int = 0
    error: str | None = None


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
    return None


class LLMGateway:
    """Bounded structured-JSON LLM caller with automatic deterministic fallback."""

    def __init__(
        self,
        settings: Settings,
        *,
        timeout_s: float = 12.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.timeout_s = timeout_s
        self.transport = transport

    async def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.15,
        max_tokens: int = 600,
    ) -> LLMResult:
        """Attempt live structured JSON call; gracefully fall back when unconfigured or failing."""
        raw = f"{self.settings.openrouter_api_key},{self.settings.openrouter_api_keys}"
        for key in dict.fromkeys(k for k in re.split(r"[\s,;]+", raw) if k):
            res = await self._call_openrouter(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                api_key=key,
            )
            if res.ok:
                return res

        if self.settings.gemini_api_key.strip():
            # Google retires Gemini models without notice (2.5-flash already 404s), so fall through
            # a short list instead of silently degrading every agent to the deterministic engine.
            for model in dict.fromkeys(
                [self.settings.gemini_model, "gemini-3.5-flash-lite", "gemini-flash-latest"]
            ):
                res = await self._call_gemini_direct(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    model=model,
                )
                if res.ok:
                    return res

        return LLMResult(
            ok=False,
            data={},
            provider="local",
            model="deterministic",
            execution_mode="DETERMINISTIC_FALLBACK",
            error="No live LLM provider succeeded; using deterministic engine.",
        )

    async def _call_openrouter(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        api_key: str = "",
    ) -> LLMResult:
        t0 = time.perf_counter()
        model = self.settings.openrouter_model
        api_key = api_key or self.settings.openrouter_api_key.strip()
        payload: dict[str, Any] = {
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if model.startswith("google/"):
            payload["provider"] = {
                "only": ["google-vertex", "google-ai-studio"],
                "allow_fallbacks": False,
            }

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://anchorline-capital.local",
            "X-Title": "Anchorline Capital Pilot",
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s, transport=self.transport) as client:
                resp = await client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers=headers,
                    json=payload,
                )
            latency_ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code != 200:
                return LLMResult(
                    ok=False,
                    data={},
                    provider="openrouter",
                    model=model,
                    execution_mode="DETERMINISTIC_FALLBACK",
                    latency_ms=latency_ms,
                    error=f"OpenRouter HTTP {resp.status_code}",
                )
            body = resp.json()
            content = str(body["choices"][0]["message"]["content"])
            parsed = _extract_json_object(content)
            usage = body.get("usage") or {}
            tin = int(usage.get("prompt_tokens", 0))
            tout = int(usage.get("completion_tokens", 0))
            micro = CostTracker.estimate_llm_micro_usd(model, tin, tout)
            if parsed is None:
                return LLMResult(
                    ok=False,
                    data={},
                    provider="openrouter",
                    model=model,
                    execution_mode="DETERMINISTIC_FALLBACK",
                    prompt_tokens=tin,
                    completion_tokens=tout,
                    cost_micro_usd=micro,
                    latency_ms=latency_ms,
                    error="Malformed JSON returned by OpenRouter.",
                )
            return LLMResult(
                ok=True,
                data=parsed,
                provider="openrouter",
                model=model,
                execution_mode="LIVE_LLM",
                prompt_tokens=tin,
                completion_tokens=tout,
                cost_micro_usd=micro,
                latency_ms=latency_ms,
            )
        except Exception as exc:
            return LLMResult(
                ok=False,
                data={},
                provider="openrouter",
                model=model,
                execution_mode="DETERMINISTIC_FALLBACK",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                error=f"OpenRouter exception: {type(exc).__name__}",
            )

    async def _call_gemini_direct(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        model: str | None = None,
    ) -> LLMResult:
        t0 = time.perf_counter()
        model = model or self.settings.gemini_model
        api_key = self.settings.gemini_api_key.strip()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
                "responseMimeType": "application/json",
            },
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s, transport=self.transport) as client:
                resp = await client.post(url, headers=headers, json=payload)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code != 200:
                return LLMResult(
                    ok=False,
                    data={},
                    provider="gemini_direct",
                    model=model,
                    execution_mode="DETERMINISTIC_FALLBACK",
                    latency_ms=latency_ms,
                    error=f"Gemini HTTP {resp.status_code}",
                )
            body = resp.json()
            text = str(body["candidates"][0]["content"]["parts"][0]["text"])
            parsed = _extract_json_object(text)
            meta = body.get("usageMetadata") or {}
            tin = int(meta.get("promptTokenCount", 0))
            tout = int(meta.get("candidatesTokenCount", 0))
            micro = CostTracker.estimate_llm_micro_usd(model, tin, tout)
            if parsed is None:
                return LLMResult(
                    ok=False,
                    data={},
                    provider="gemini_direct",
                    model=model,
                    execution_mode="DETERMINISTIC_FALLBACK",
                    prompt_tokens=tin,
                    completion_tokens=tout,
                    cost_micro_usd=micro,
                    latency_ms=latency_ms,
                    error="Malformed JSON returned by Gemini.",
                )
            return LLMResult(
                ok=True,
                data=parsed,
                provider="gemini_direct",
                model=model,
                execution_mode="LIVE_LLM",
                prompt_tokens=tin,
                completion_tokens=tout,
                cost_micro_usd=micro,
                latency_ms=latency_ms,
            )
        except Exception as exc:
            return LLMResult(
                ok=False,
                data={},
                provider="gemini_direct",
                model=model,
                execution_mode="DETERMINISTIC_FALLBACK",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                error=f"Gemini exception: {type(exc).__name__}",
            )
