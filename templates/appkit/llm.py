"""Optional model reader for customer text. Returns None when no model is configured or a call fails,
and the product then falls back to its rule-based reader. A model never sets an amount."""
from __future__ import annotations

import json
import os
import re

import httpx


class Reader:
    def __init__(self, base_url: str, key: str, model: str, kind: str = "openai"):
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.model = model
        self.kind = kind

    @classmethod
    def from_env(cls) -> "Reader | None":
        key = os.environ.get("SIMHOURS_MODEL_API_KEY") or os.environ.get("HARNESS_MODEL_API_KEY")
        model = os.environ.get("HARNESS_READER_MODEL", "")
        if not key or not model or os.environ.get("HARNESS_READER_OFF"):
            return None
        oai = os.environ.get("SIMHOURS_MODEL_OPENAI_BASE_URL") or os.environ.get("HARNESS_OPENAI_BASE_URL")
        ant = os.environ.get("SIMHOURS_MODEL_ANTHROPIC_BASE_URL") or os.environ.get("HARNESS_ANTHROPIC_BASE_URL")
        if model.startswith("claude") and ant:
            return cls(ant, key, model, "anthropic")
        if oai:
            return cls(oai, key, model, "openai")
        return None

    async def json(self, system: str, user: str, timeout: float = 25) -> dict | None:
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                if self.kind == "anthropic":
                    r = await c.post(f"{self.base_url}/v1/messages", headers={"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                                     json={"model": self.model, "max_tokens": 600, "system": system,
                                           "messages": [{"role": "user", "content": user}]})
                    r.raise_for_status()
                    text = "".join(b.get("text", "") for b in r.json().get("content", []))
                else:
                    body = {"model": self.model, "temperature": 0,
                            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
                    effort = os.environ.get("HARNESS_READER_REASONING", "low" if "gemini" in self.model else "")
                    if effort:
                        body["reasoning_effort"] = effort
                    for attempt in range(3):  # free tiers answer 503 "high demand" now and then
                        r = await c.post(f"{self.base_url}/chat/completions", headers={"Authorization": f"Bearer {self.key}"}, json=body)
                        if r.status_code not in (429, 500, 502, 503) or attempt == 2:
                            break
                        await __import__("asyncio").sleep(1.5 * (attempt + 1))
                    r.raise_for_status()
                    text = r.json()["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", text, re.S)
            return json.loads(m.group(0)) if m else None
        except Exception:
            return None
