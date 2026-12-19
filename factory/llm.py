"""Model routing for the harness's own stages. OpenAI-compatible or Anthropic endpoints; usage and an
estimated cost go to the ledger; a run-wide budget stops model calls once spent. With no model configured,
every caller has a model-free path."""
from __future__ import annotations

import json
import re
import time

import httpx

from .config import (BUDGET_USD, BUILDER_MODEL, EXAMINER_MODEL, MODEL_ANTHROPIC_BASE_URL, MODEL_API_KEY,
                     MODEL_OPENAI_BASE_URL, READER_MODEL)

# USD per million tokens (in, out). Unknown models are priced at the first entry's rate to stay conservative.
PRICES = {"default": (3.0, 15.0), "claude-haiku-5.5": (0.1, 0.5), "gpt-5.6-luna": (0.2, 1.2), "claude-sonnet-5.5": (2.0, 10.0), "gpt-5.6-terra": (2.0, 12.0), "claude-haiku": (1.0, 5.0), "claude-sonnet": (3.0, 15.0), "claude-opus": (5.0, 25.0),
          "gpt-4o-mini": (0.15, 0.6), "gpt-4.1-mini": (0.4, 1.6), "gemini": (0.3, 2.5), "llama": (0.1, 0.3)}

SPENT = {"usd": 0.0}

ROUTES = {
    # stage -> model env; the reason for each route is in DESIGN.md and RESULTS.md
    "discovery": BUILDER_MODEL,
    "analyse": BUILDER_MODEL,
    "change": BUILDER_MODEL,
    "implement": BUILDER_MODEL,
    "examine": EXAMINER_MODEL or BUILDER_MODEL,
    "read": READER_MODEL,
}


BUILDER_PREFS = ["claude-sonnet", "gpt-4.1", "gpt-4o", "claude", "gemini-2.5-pro", "gemini", "llama-3.3-70b", "gpt"]
EXAMINER_PREFS = ["gpt-4.1", "gpt-4o", "gemini", "claude-haiku", "claude", "gpt"]


async def autoconfigure() -> dict:
    """In the sandbox nobody sets model names: list the gateway's models and route the builder and the examiner to
    different families (a second opinion, not a copy). Explicit HARNESS_*_MODEL settings always win."""
    if not MODEL_API_KEY or (ROUTES["implement"] and ROUTES["examine"]):
        return ROUTES
    names: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            if MODEL_OPENAI_BASE_URL:
                r = await c.get(MODEL_OPENAI_BASE_URL.rstrip("/") + "/models", headers={"Authorization": f"Bearer {MODEL_API_KEY}"})
                if r.status_code == 200:
                    names += [m.get("id", "") for m in r.json().get("data", [])]
            if MODEL_ANTHROPIC_BASE_URL:
                r = await c.get(MODEL_ANTHROPIC_BASE_URL.rstrip("/") + "/v1/models", headers={"x-api-key": MODEL_API_KEY, "anthropic-version": "2023-06-01"})
                if r.status_code == 200:
                    names += [m.get("id", "") for m in r.json().get("data", [])]
    except Exception:
        pass
    def pick(prefs, avoid=""):
        for p in prefs:
            for n in names:
                if p in n and (not avoid or avoid.split("-")[0] not in n):
                    return n
        return ""
    if not names:  # no listing: fall back to well-known names on whichever API is offered
        names = (["claude-sonnet-4-5", "claude-haiku-4-5"] if MODEL_ANTHROPIC_BASE_URL else []) + (["gpt-4.1-mini"] if MODEL_OPENAI_BASE_URL else [])
    b = ROUTES["implement"] or pick(BUILDER_PREFS)
    e = ROUTES["examine"] if (ROUTES["examine"] and ROUTES["examine"] != b) else (pick(EXAMINER_PREFS, avoid=b) or b)
    for k in ("discovery", "analyse", "change", "implement"):
        ROUTES[k] = ROUTES[k] or b
    ROUTES["examine"] = e
    ROUTES["autoconfigured_from"] = ", ".join(names[:20])
    return ROUTES


# Models to try, in order, when the routed one is rate-limited (free tiers limit each model separately).
_fb = [m.strip() for m in __import__("os").environ.get("HARNESS_MODEL_FALLBACKS", "").split(",") if m.strip()]
# Further keys (each a separate free quota), tried after the first key's models are all busy.
EXTRA_KEYS = [__import__("os").environ.get(f"HARNESS_MODEL_API_KEY_{i}", "") for i in range(2, 6)]
FALLBACKS = {k: _fb for k in ("discovery", "analyse", "change", "implement", "examine")}


def available(stage: str = "analyse") -> bool:
    return bool(MODEL_API_KEY and ROUTES.get(stage) and (MODEL_OPENAI_BASE_URL or MODEL_ANTHROPIC_BASE_URL))


def price(model: str) -> tuple[float, float]:
    if model.endswith(":free"):
        return (0.0, 0.0)
    for k, v in PRICES.items():
        if k != "default" and k in model:
            return v
    return PRICES["default"]


class Usage:
    def __init__(self):
        self.tokens_in = 0
        self.tokens_out = 0
        self.cost = 0.0
        self.calls = 0


async def chat(stage: str, system: str, user: str, usage: Usage | None = None, max_tokens: int = 2000,
               timeout: float = 90) -> str:
    model = ROUTES.get(stage) or ""
    if not available(stage):
        raise RuntimeError("no model configured")
    if SPENT["usd"] >= BUDGET_USD:
        raise RuntimeError("model budget spent")
    t0 = time.time()
    async with httpx.AsyncClient(timeout=timeout) as c:
        if model.startswith("claude") and MODEL_ANTHROPIC_BASE_URL:
            r = await c.post(MODEL_ANTHROPIC_BASE_URL.rstrip("/") + "/v1/messages",
                             headers={"x-api-key": MODEL_API_KEY, "anthropic-version": "2023-06-01"},
                             json={"model": model, "max_tokens": max_tokens, "system": system,
                                   "messages": [{"role": "user", "content": user}]})
            r.raise_for_status()
            j = r.json()
            text = "".join(b.get("text", "") for b in j.get("content", []))
            ti, to = j.get("usage", {}).get("input_tokens", 0), j.get("usage", {}).get("output_tokens", 0)
        else:
            # Free tiers limit each model separately: on 429/503 move to the next model of the chain, and when every
            # model is busy wait and go round again (the build phase allows hours; a minute's wait costs nothing).
            models = [model] + [m for m in FALLBACKS.get(stage, []) if m != model]
            keys = [MODEL_API_KEY] + [k for k in EXTRA_KEYS if k and k != MODEL_API_KEY]
            chain = [(m, k) for k in keys for m in models]
            deadline = time.time() + float(__import__("os").environ.get("HARNESS_MODEL_PATIENCE_S", "900"))
            r = None
            rnd = 0
            while True:
                for m, key in chain:
                    body = {"model": m, "temperature": 0, "max_tokens": max_tokens,
                            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
                    if "gemini" in m:
                        body["reasoning_effort"] = __import__("os").environ.get("HARNESS_REASONING", "low")
                    if "openrouter" in MODEL_OPENAI_BASE_URL:  # hidden reasoning can eat the whole reply budget
                        body["reasoning"] = {"effort": __import__("os").environ.get("HARNESS_BUILD_REASONING", "medium") if stage == "implement" else __import__("os").environ.get("HARNESS_REASONING", "low")}
                    if "openrouter" in MODEL_OPENAI_BASE_URL and ("haiku" in m or (body.get("reasoning") or {}).get("effort") == "off"):
                        body["reasoning"] = {"enabled": False}
                    if stage == "analyse" and "openrouter" in MODEL_OPENAI_BASE_URL:  # the mold must be valid JSON
                        body["response_format"] = {"type": "json_object"}
                    try:
                        r = await c.post(MODEL_OPENAI_BASE_URL.rstrip("/") + "/chat/completions",
                                         headers={"Authorization": f"Bearer {key}"}, json=body)
                    except httpx.HTTPError:
                        continue
                    if r.status_code == 200:
                        model = m
                        break
                    if r.status_code not in (402, 429, 500, 502, 503, 504):  # 402: out of credit, try the next (free) model
                        r.raise_for_status()
                if r is not None and r.status_code == 200:
                    break
                rnd += 1
                if time.time() > deadline:
                    raise RuntimeError(f"every model busy for {rnd} rounds (last HTTP {getattr(r, 'status_code', None)})")
                await __import__("asyncio").sleep(min(15 * rnd, 60))
            j = r.json()
            text = j["choices"][0]["message"]["content"] or ""
            ti, to = j.get("usage", {}).get("prompt_tokens", 0), j.get("usage", {}).get("completion_tokens", 0)
            if usage is not None:
                usage.models = sorted(set(getattr(usage, "models", [])) | {model})
    pi, po = price(model)
    cost = ti / 1e6 * pi + to / 1e6 * po
    SPENT["usd"] += cost
    if usage is not None:
        usage.tokens_in += ti
        usage.tokens_out += to
        usage.cost += cost
        usage.calls += 1
    return text


def extract_json(text: str):
    m = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", text, re.S)
    raw = m.group(1) if m else None
    if raw is None:
        m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
        raw = m.group(1) if m else "null"
    return json.loads(raw)
