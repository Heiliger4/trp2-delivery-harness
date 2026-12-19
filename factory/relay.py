"""The relay transport: connect out to Sim Hours, take items from the inbox, answer them.

Loop: endpoint_inbox_next (wait_s up to 25) -> endpoint_inbox_ack (claim) -> handle by kind
(call | health | webhook | probe) -> endpoint_reply (message_id, output or error).
An item not acknowledged comes back after 30 s with the same message_id, so a message_id we already
answered is answered again from memory rather than handled twice. At most 4 polls wait at once; we use 3.
"""
from __future__ import annotations

import asyncio
import json
import time
import traceback
from collections import OrderedDict

from appkit.mcp_client import MCPClient

from .config import RECORDS, RELAY_KEY, RELAY_URL
from .frontdoor import FrontDoor

LOG = RECORDS / "runs" / "relay.jsonl"


def _log(e: dict):
    e = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **e}
    with LOG.open("a") as f:
        f.write(json.dumps(e, default=str)[:20000] + "\n")


def _first(d: dict, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d[k]
    return default


class Relay:
    def __init__(self, fd: FrontDoor, url: str = RELAY_URL, key: str = RELAY_KEY, workers: int = int(__import__("os").environ.get("RELAY_POLLERS", "3"))):
        self.fd = fd
        self.client = MCPClient(url, key, timeout=60, name="delivery-harness-relay")
        self.workers = workers
        self.answered: OrderedDict[str, dict] = OrderedDict()
        self.handling: set[str] = set()
        self.stop = False
        self.last_ok = time.time()

    async def run(self):
        wait = 2
        while not self.stop:  # the relay may be down at startup: keep trying, never give up silently
            try:
                await asyncio.wait_for(self.client.initialize(), timeout=30)
                tools = await asyncio.wait_for(self.client.list_tools(), timeout=30)
                _log({"event": "relay_connected", "tools": list(tools)})
                break
            except Exception as e:
                _log({"event": "relay_connect_error", "error": repr(e)[:300]})
                await asyncio.sleep(wait)
                wait = min(wait * 2, 30)
        await asyncio.gather(*(self.poll(i) for i in range(self.workers)))

    async def poll(self, n: int):
        backoff = 1
        while not self.stop:
            try:
                # A hard limit on the whole call: the relay can hold a stream open past any read timeout.
                res = await asyncio.wait_for(self.client.call("endpoint_inbox_next", {"wait_s": 20}, timeout=30), timeout=35)
                backoff = 1
                self.last_ok = time.time()
            except Exception as e:
                _log({"event": "poll_error", "worker": n, "error": repr(e)})
                if isinstance(e, asyncio.TimeoutError) or time.time() - self.last_ok > 60:  # held stream or a quiet minute: fresh connection
                    self.last_ok = time.time()
                    old_client = self.client
                    if self.client is not old_client:
                        continue
                    self.client = MCPClient(old_client.url, old_client.token, timeout=60, name="delivery-harness-relay")
                    _log({"event": "relay_reconnect"})
                await asyncio.sleep(backoff * __import__("random").uniform(0.7, 1.3))
                backoff = min(backoff * 2, 30)
                if "401" in str(e) or "403" in str(e):
                    await asyncio.sleep(10)
                continue
            items = self.items(res)
            for item in items:
                asyncio.create_task(self.take(item))

    @staticmethod
    def items(res) -> list[dict]:
        if not res:
            return []
        if isinstance(res, list):
            return [i for i in res if isinstance(i, dict)]
        if isinstance(res, dict):
            if res.get("empty") or res.get("item") is None and "message_id" not in res and not res.get("items"):
                return []
            if isinstance(res.get("items"), list):
                return res["items"]
            if isinstance(res.get("item"), dict):
                return [res["item"]]
            if res.get("message_id"):
                return [res]
        return []

    async def take(self, item: dict):
        mid = str(_first(item, "message_id", "id", default=""))
        kind = str(_first(item, "kind", "type", default="call"))
        _log({"event": "item", "message_id": mid, "kind": kind, "item": item})
        if not mid:
            return
        if mid in self.answered:
            await self.reply(mid, self.answered[mid])
            return
        if mid in self.handling:
            return
        self.handling.add(mid)
        try:
            quick = kind in ("health", "probe") or item.get("tool") in ("describe", "order_status", "submit_order")
            if quick:
                # Short deadlines (5-10 s): answer at once, without a separate claim round trip on a slow relay.
                out = await self.handle(kind, item)
                if await self.reply(mid, out, quiet=True):
                    self.answered[mid] = out
                    return
                await asyncio.wait_for(self.client.call("endpoint_inbox_ack", {"message_id": mid}, timeout=15), timeout=20)
                self.answered[mid] = out
                await self.reply(mid, out)
                return
            # Claim and work at the same time: on a slow relay, ack then work then reply misses short deadlines.
            ack = asyncio.create_task(asyncio.wait_for(self.client.call("endpoint_inbox_ack", {"message_id": mid}, timeout=15), timeout=20))
            out = await self.handle(kind, item)
            try:
                await ack
            except Exception as e:
                _log({"event": "ack_error", "message_id": mid, "error": repr(e)})
                if "claimed" in str(e).lower() or "not found" in str(e).lower():
                    return
            self.answered[mid] = out
            while len(self.answered) > 5000:
                self.answered.popitem(last=False)
            await self.reply(mid, out)
        finally:
            self.handling.discard(mid)

    async def handle(self, kind: str, item: dict) -> dict:
        try:
            if kind == "health":
                return {"output": self.fd.describe()}
            if kind == "webhook":
                # Real items carry {message_id, kind, tool, args, deadline_ms, ...}; a webhook's event may sit in
                # args directly ({type, timestamp, data}) or in args.body (raw JSON) with headers beside it.
                ev = _first(item, "event", "args", "body", "payload", "data", default={})
                if isinstance(ev, str):
                    ev = json.loads(ev)
                for _ in range(2):
                    if isinstance(ev, dict) and "type" not in ev:
                        inner = _first(ev, "body", "event", "payload", "raw_body", default=None)
                        if isinstance(inner, str):
                            try:
                                inner = json.loads(inner)
                            except Exception:
                                inner = None
                        if isinstance(inner, dict):
                            ev = inner
                product = _first(item, "product_id", default=None) or _first(ev, "product_id", default=None)
                return {"output": await self.fd.webhook(product, ev)}
            # call / probe
            call = _first(item, "call", "request", default=item)
            if isinstance(call, dict) and call.get("method") == "tools/call":
                call = call.get("params") or {}
            name = _first(call, "tool", "name", "tool_name", default=None)
            args = _first(call, "arguments", "input", "args", "params", default={}) or {}
            if isinstance(args, str):
                args = json.loads(args)
            if name == "deliver":
                # Sim Hours counts an answer later than about 60 s after it was sent as late, whatever the item deadline.
                # Answer within ANSWER_WITHIN_S of sent_at (deferred if the work is not done; it finishes in the background).
                import datetime as _dt
                target = float(__import__("os").environ.get("ANSWER_WITHIN_S", "40"))
                try:
                    sent = _dt.datetime.fromisoformat(str(item.get("sent_at")).replace("Z", "+00:00")).timestamp()
                except Exception:
                    sent = time.time()
                left = target - (time.time() - sent)
                if item.get("deadline_ms"):
                    left = min(left, item["deadline_ms"] / 1000 - time.time() - 10)
                args = {**args, "_answer_within_s": max(5.0, left)}
            if not name:
                return {"output": self.fd.describe()}
            return {"output": await self.fd.call_tool(name, args)}
        except Exception as e:
            _log({"event": "handle_error", "kind": kind, "error": repr(e), "tb": traceback.format_exc()[-1500:]})
            return {"error": repr(e)[:2000]}

    async def reply(self, mid: str, out: dict, quiet: bool = False) -> bool:
        args = {"message_id": mid, **out}
        if quiet:  # one try; the caller falls back to claim-then-reply if the relay wants a claim first
            try:
                await asyncio.wait_for(self.client.call("endpoint_reply", args, timeout=20), timeout=25)
                _log({"event": "replied", "message_id": mid, "out": out, "unclaimed": True})
                return True
            except Exception as e:
                _log({"event": "reply_needs_claim", "message_id": mid, "error": repr(e)[:200]})
                return False
        for attempt in range(9):
            try:
                await asyncio.wait_for(self.client.call("endpoint_reply", args, timeout=20), timeout=25)
                _log({"event": "replied", "message_id": mid, "out": out})
                return True
            except Exception as e:
                _log({"event": "reply_error", "message_id": mid, "attempt": attempt, "error": repr(e)})
                await asyncio.sleep(min(1 + attempt, 6))

    async def send_webhook(self, event: dict):
        """Send an event back to Sim Hours over the relay (run_webhook_send)."""
        return await self.client.call("run_webhook_send", event)
