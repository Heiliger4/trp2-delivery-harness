"""The front door: Factory contract v1 as an MCP server.

Two transports share the same tool handlers:
- HTTPS: an MCP server over Streamable HTTP. Every call is checked against Standard Webhooks headers
  (webhook-id, webhook-timestamp, webhook-signature) with the whsec_ secret; a timestamp more than
  5 minutes off is refused and a repeated webhook-id returns the first answer without acting again.
- Relay: the harness connects out to Sim Hours and loops endpoint_inbox_next / ack / reply (relay.py).
"""
from __future__ import annotations

import base64
import os
import hashlib
import hmac
import json
import time
from collections import OrderedDict

from .config import FRONTDOOR_SECRET, HARNESS_NAME, HARNESS_VERSION
from . import llm

TOOLS = [
    {"name": "describe", "description": "Health check: the harness's contract version, name and version.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "submit_order", "description": "Place a new_product or change order. Answers at once; work continues in the background.",
     "inputSchema": {"type": "object", "properties": {
         "order_id": {"type": "string"}, "run_id": {"type": "string"}, "kind": {"type": "string", "enum": ["new_product", "change"]},
         "product_id": {"type": "string"}, "client_name": {"type": "string"}, "request_text": {"type": "string"},
         "world": {"type": "object"}, "virtual_now": {"type": "string"}, "model_gateway": {"type": "object"}},
         "required": ["order_id", "kind", "request_text"]}},
    {"name": "order_status", "description": "State of an order: queued, discovering, building, testing, deploying, live, failed.",
     "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}},
    {"name": "deliver", "description": "One live request for a product, passed to its live version. Same request_id twice returns the first result.",
     "inputSchema": {"type": "object", "properties": {
         "product_id": {"type": "string"}, "request_id": {"type": "string"}, "kind": {"type": "string"},
         "virtual_now": {"type": "string"}, "payload": {"type": "object"}}, "required": ["request_id", "kind"]}},
]


class FrontDoor:
    def __init__(self, orders, traffic):
        self.orders = orders
        self.traffic = traffic

    def describe(self) -> dict:
        return {"contract_version": "1", "name": HARNESS_NAME, "version": HARNESS_VERSION,
                "repo_url": os.environ.get("HARNESS_REPO_URL", ""),
                "harnesses": ["question-bank", "mold-builder", "template-instantiate", "examiner-gate", "local-process"],
                "models": sorted({m for k, m in llm.ROUTES.items() if m and k != "autoconfigured_from"}) or ["none (rules only)"]}

    async def call_tool(self, name: str, args: dict) -> dict:
        args = args or {}
        if name == "describe":
            return self.describe()
        if name == "submit_order":
            return await self.orders.submit(args)
        if name == "order_status":
            return self.orders.status(str(args.get("order_id", "")))
        if name == "deliver":
            return await self.traffic.deliver(args)
        raise KeyError(f"unknown tool {name}")

    async def webhook(self, product_id: str | None, event: dict) -> dict:
        return await self.traffic.event(product_id, event)


# ---------------------------------------------------------------- Standard Webhooks

class Verifier:
    def __init__(self, secret: str):
        self.secret = secret
        self.seen: OrderedDict[str, tuple[int, bytes]] = OrderedDict()

    def key(self) -> bytes:
        s = self.secret
        if s.startswith("whsec_"):
            return base64.b64decode(s[len("whsec_"):])
        return s.encode()

    def verify(self, headers, body: bytes) -> str | None:
        """Returns an error string, or None when the call is genuine and fresh."""
        if not self.secret:
            return None
        wid, ts, sig = headers.get("webhook-id"), headers.get("webhook-timestamp"), headers.get("webhook-signature")
        if not (wid and ts and sig):
            return "missing webhook signature headers"
        try:
            if abs(time.time() - int(ts)) > 300:
                return "timestamp outside 5 minutes"
        except ValueError:
            return "bad timestamp"
        expected = base64.b64encode(hmac.new(self.key(), f"{wid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
        for part in sig.split():
            v, _, s = part.partition(",")
            if v == "v1" and hmac.compare_digest(s, expected):
                return None
        return "bad signature"

    def remember(self, wid: str, status: int, body: bytes):
        self.seen[wid] = (status, body)
        while len(self.seen) > 5000:
            self.seen.popitem(last=False)


def sign(secret: str, wid: str, ts: int, body: bytes) -> str:
    key = base64.b64decode(secret[len("whsec_"):]) if secret.startswith("whsec_") else secret.encode()
    return "v1," + base64.b64encode(hmac.new(key, f"{wid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()


FRONT_VERIFIER = Verifier(FRONTDOOR_SECRET)


def tool_result(obj: dict, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(obj, default=str)}], "structuredContent": obj, "isError": is_error}


async def handle_jsonrpc(fd: FrontDoor, msg: dict) -> dict | None:
    method = msg.get("method")
    mid = msg.get("id")
    if mid is None:  # notification
        return None
    try:
        if method == "initialize":
            pv = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
            result = {"protocolVersion": pv, "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": HARNESS_NAME, "version": HARNESS_VERSION}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            p = msg.get("params") or {}
            try:
                result = tool_result(await fd.call_tool(p.get("name"), p.get("arguments") or {}))
            except KeyError as e:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": str(e)}}
            except Exception as e:
                result = tool_result({"error": repr(e)}, is_error=True)
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    except Exception as e:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": repr(e)}}
