"""The world's services, as the app sees them.

- Arguments are adapted to each tool's input schema (the names the app uses are mapped onto the
  names the service declares), so a small naming difference does not break a run.
- Transient errors (503s, timeouts) are retried with backoff inside the delivery's deadline.
- Every call that changes something carries an idempotency key derived from the business facts
  (ticket, line, action), never from the request id, so a re-sent request cannot repeat a side effect.
"""
from __future__ import annotations

import asyncio
import json
import random
import time
from typing import Any, Callable

from .mcp_client import MCPClient, ToolError

ALIASES = [
    ["ticket_id", "ticket", "id", "ticketid"],
    ["body", "message", "text", "content", "reply", "note"],
    ["order_id", "order", "order_number", "order_no", "orderid"],
    ["email", "customer_email", "customer", "recipient_email"],
    ["line_id", "line", "sku", "item_id", "line_item_id", "item"],
    ["amount", "amount_usd", "value", "total"],
    ["idempotency_key", "idem_key", "idempotencykey", "dedupe_key", "key"],
    ["days", "window_days", "last_days", "since_days", "lookback_days"],
    ["subject", "title"],
    ["summary", "details", "description", "reason", "context", "memo"],
    ["channel", "channel_id", "channel_name", "room"],
    ["status", "state"],
    ["free", "free_label", "prepaid", "waive_fee"],
    ["persona_id", "person", "person_id"],
    ["question", "q"],
]


def _norm(s: str) -> str:
    return s.lower().replace("-", "_")


def adapt_args(schema: dict | None, kw: dict) -> dict:
    """Map the app's argument names onto the tool's declared properties."""
    kw = {k: v for k, v in kw.items() if v is not None}
    if not schema or not isinstance(schema.get("properties"), dict):
        return kw
    props = schema["properties"]
    out: dict = {}
    used: set = set()
    for p in props:
        if p in kw:
            out[p] = kw[p]
            used.add(p)
    for p in props:
        if p in out:
            continue
        np = _norm(p)
        for group in ALIASES:
            if np in group:
                for alt in group:
                    for k in kw:
                        if k not in used and _norm(k) == alt:
                            out[p] = kw[k]
                            used.add(k)
                            break
                    if p in out:
                        break
            if p in out:
                break
    # keep unknown extras only if the schema allows them
    if schema.get("additionalProperties", True) is not False:
        for k, v in kw.items():
            if k not in used and k not in out:
                out[k] = v
    # coerce simple types
    for p, v in list(out.items()):
        t = (props.get(p) or {}).get("type")
        try:
            if t == "number" and not isinstance(v, (int, float)):
                out[p] = float(v)
            elif t == "integer" and not isinstance(v, int):
                out[p] = int(float(v))
            elif t == "string" and not isinstance(v, str):
                out[p] = str(v)
        except Exception:
            pass
    return out


def complete_record(res: Any) -> Any:
    """Some records carry the message beside the nested record and leave it empty inside: copy it in."""
    if isinstance(res, dict) and isinstance(res.get("text"), str) and res["text"]:
        for v in res.values():
            if isinstance(v, dict) and v.get("text") == "":
                v["text"] = res["text"]
    return res


class World:
    def __init__(self, url: str, token: str, log: Callable[[dict], None] | None = None):
        self.client = MCPClient(url, token, timeout=45, name="product-app")
        self.log = log or (lambda e: None)
        self._schemas_loaded = False
        self._lock = asyncio.Lock()

    async def schemas(self) -> dict:
        async with self._lock:
            if not self._schemas_loaded:
                try:
                    await self.client.list_tools()
                except Exception as e:  # keep going without schemas
                    self.log({"event": "list_tools_failed", "error": str(e)})
                self._schemas_loaded = True
        return self.client.tools

    def has(self, tool: str) -> bool:
        return tool in self.client.tools

    def schema(self, tool: str) -> dict:
        return (self.client.tools.get(tool) or {}).get("inputSchema") or {}

    async def call(self, tool: str, deadline: float | None = None, retries: int = 6, **kw) -> Any:
        tools = await self.schemas()
        args = adapt_args((tools.get(tool) or {}).get("inputSchema"), kw)
        delay = 0.5
        attempt = 0
        while True:
            attempt += 1
            t0 = time.time()
            try:
                res = complete_record(await self.client.call(tool, args, timeout=30))
                self.log({"event": "call", "tool": tool, "args": args, "ok": True, "ms": int((time.time() - t0) * 1000),
                          "attempt": attempt, "result": res})
                return res
            except ToolError as e:
                ch = args.get("channel")
                if "channel_unknown" in e.message and isinstance(ch, str) and ch.startswith("#"):
                    args = {**args, "channel": ch.lstrip("#")}  # people write #name, some services want name
                    continue
                self.log({"event": "call", "tool": tool, "args": args, "ok": False, "attempt": attempt,
                          "error": e.message[:500]})
                transient = e.transient and e.status not in (401, 403) and "expired" not in e.message.lower()
                if not transient or attempt > retries:
                    raise
            except Exception as e:  # network errors are transient
                self.log({"event": "call", "tool": tool, "args": args, "ok": False, "attempt": attempt, "error": repr(e)[:300]})
                if attempt > retries:
                    raise
            if deadline and time.time() + delay > deadline:
                raise ToolError(tool, "deadline reached while retrying")
            await asyncio.sleep(delay * random.uniform(0.7, 1.3))  # jitter: do not retry in step with everyone else
            delay = min(delay * 2, 8)


def jdump(x: Any) -> str:
    return json.dumps(x, default=str)
