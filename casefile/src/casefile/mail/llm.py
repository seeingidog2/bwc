"""Minimal OpenRouter (OpenAI-compatible) client for JSON-schema-constrained completions."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from casefile.config import Settings


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    data: dict[str, Any]
    model: str
    meta: dict[str, Any]


class JSONLLM(Protocol):
    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], name: str
    ) -> LLMResult: ...


class OpenRouterLLM:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        if settings.openrouter_api_key is None:
            raise LLMError("OPENROUTER_API_KEY not set (put it in .env)")
        self.model = settings.llm_model
        self.client = client or httpx.Client(
            base_url=settings.llm_base_url,
            timeout=settings.llm_timeout_s,
            headers={
                "Authorization": f"Bearer {settings.openrouter_api_key.get_secret_value()}",
                "X-Title": "casefile",
            },
        )

    def complete_json(self, system: str, user: str, schema: dict[str, Any], name: str) -> LLMResult:
        body = {
            "model": self.model,
            # No temperature: current Claude models on OpenRouter reject sampling params,
            # and require_parameters (below) would then find no provider.
            "max_tokens": 2000,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": name, "strict": True, "schema": schema},
            },
            # Only providers that support the schema, and none that log/train on prompts.
            "provider": {"require_parameters": True, "data_collection": "deny"},
            "usage": {"include": True},
        }
        resp = self._post(body)
        try:
            content = resp["choices"][0]["message"]["content"]
            data = json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
            raise LLMError(f"unparseable LLM response: {str(resp)[:500]}") from e
        usage = resp.get("usage") or {}
        return LLMResult(
            data=data,
            model=resp.get("model", self.model),
            meta={
                "model": resp.get("model", self.model),
                "id": resp.get("id"),
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "cost": usage.get("cost"),
            },
        )

    def _post(self, body: dict[str, Any], attempts: int = 3) -> dict[str, Any]:
        delay = 2.0
        for i in range(attempts):
            try:
                r = self.client.post("/chat/completions", json=body)
            except httpx.TransportError as e:
                if i == attempts - 1:
                    raise LLMError(f"OpenRouter unreachable: {e}") from e
            else:
                if r.status_code == 200:
                    payload = r.json()
                    if "error" in payload:
                        raise LLMError(f"OpenRouter error: {payload['error']}")
                    return payload
                if r.status_code not in (408, 429, 500, 502, 503, 504) or i == attempts - 1:
                    raise LLMError(f"OpenRouter HTTP {r.status_code}: {r.text[:500]}")
            time.sleep(delay)
            delay *= 2
        raise LLMError("unreachable")
