"""A stand-in for the Sim Hours relay (/api/mcp/relay), for local tests of factory/relay.py only.
Item shape is our best reading of the brief: {message_id, kind, tool, arguments} / {message_id, kind: webhook, event}."""
from __future__ import annotations

import asyncio
import json
import sys

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

Q: asyncio.Queue = asyncio.Queue()
REPLIES: dict = {}
HANG = {"n": 0}  # number of inbox polls to hold open with keep-alives (reproduces the run-1 hang)
ACKED: set = set()


async def mcp(req: Request):
    msg = json.loads(await req.body())
    mid = msg.get("id")
    if mid is None:
        return Response(status_code=202)
    if msg["method"] == "initialize":
        return JSONResponse({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake-relay", "version": "0"}}})
    if msg["method"] == "tools/list":
        return JSONResponse({"jsonrpc": "2.0", "id": mid, "result": {"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in ("endpoint_inbox_next", "endpoint_inbox_ack", "endpoint_reply", "run_webhook_send")]}})
    p = msg["params"]
    a = p.get("arguments") or {}
    n = p["name"]
    if n == "endpoint_inbox_next" and HANG["n"] > 0:
        HANG["n"] -= 1

        async def forever():
            for _ in range(600):
                yield b": keep-alive\n\n"
                await asyncio.sleep(2)
        return StreamingResponse(forever(), media_type="text/event-stream")
    if n == "endpoint_inbox_next":
        try:
            item = await asyncio.wait_for(Q.get(), timeout=min(float(a.get("wait_s", 0)), 2))
            out = {"item": item}
        except asyncio.TimeoutError:
            out = {"item": None}
    elif n == "endpoint_inbox_ack":
        ACKED.add(a["message_id"])
        out = {"ok": True}
    elif n == "endpoint_reply":
        REPLIES[a["message_id"]] = a
        out = {"ok": True}
    else:
        out = {"ok": True}
    return JSONResponse({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": json.dumps(out)}], "structuredContent": out}})


async def push(req: Request):
    await Q.put(await req.json())
    return JSONResponse({"ok": True})


async def replies(_: Request):
    return JSONResponse(REPLIES)


async def hang(req: Request):
    HANG["n"] = int((await req.json()).get("n", 3))
    return JSONResponse(HANG)


app = Starlette(routes=[Route("/hang", hang, methods=["POST"]), Route("/api/mcp/relay", mcp, methods=["POST"]), Route("/push", push, methods=["POST"]), Route("/replies", replies)])

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 18900, log_level="warning")
