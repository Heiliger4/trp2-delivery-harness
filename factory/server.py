"""Entry point. Serves the HTTPS front door on $PORT and, when a relay key is set, also runs the relay loop.

  uv run python -m factory.server            # HTTPS front door (put a TLS tunnel or proxy in front)
  SIMHOURS_RELAY_URL=... SIMHOURS_RELAY_KEY=... uv run python -m factory.server   # relay as well
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import uuid

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import config
from .deploy import Deployer
from .frontdoor import FRONT_VERIFIER, FrontDoor, Verifier, handle_jsonrpc
from .orders import Orders
from .traffic import Traffic

deployer = Deployer()
traffic = Traffic(deployer)
orders = Orders(deployer, traffic)
fd = FrontDoor(orders, traffic)


async def mcp(request: Request):
    if request.method == "GET":
        return Response(status_code=405)
    if request.method == "DELETE":
        return Response(status_code=200)
    body = await request.body()
    wid = request.headers.get("webhook-id")
    err = FRONT_VERIFIER.verify(request.headers, body)
    if err:
        return JSONResponse({"error": err}, status_code=401)
    if wid and wid in FRONT_VERIFIER.seen:  # never act twice on the same webhook-id
        status, cached = FRONT_VERIFIER.seen[wid]
        return Response(cached, status_code=status, media_type="application/json")
    try:
        msg = json.loads(body)
    except Exception:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}, status_code=400)
    if isinstance(msg, list):
        out = [r for r in [await handle_jsonrpc(fd, m) for m in msg] if r]
    else:
        out = await handle_jsonrpc(fd, msg)
    if out is None or out == []:
        return Response(status_code=202)
    raw = json.dumps(out, default=str).encode()
    headers = {}
    if isinstance(msg, dict) and msg.get("method") == "initialize":
        headers["Mcp-Session-Id"] = uuid.uuid4().hex
    if wid:
        FRONT_VERIFIER.remember(wid, 200, raw)
    return Response(raw, media_type="application/json", headers=headers)


_webhook_verifiers: dict[str, Verifier] = {}


async def webhook(request: Request):
    """Webhooks to a product's app (approval.decided, refund.settled), signed with world.webhook_secret."""
    product_id = request.path_params["product_id"]
    p = orders.products.get(product_id) or {}
    o = orders.orders.get(p.get("order_id"), {})
    secret = (o.get("world") or {}).get("webhook_secret", "")
    v = _webhook_verifiers.setdefault(product_id + secret, Verifier(secret))
    body = await request.body()
    err = v.verify(request.headers, body)
    if err:
        return JSONResponse({"error": err}, status_code=401)
    wid = request.headers.get("webhook-id")
    if wid and wid in v.seen:
        st, cached = v.seen[wid]
        return Response(cached, status_code=st, media_type="application/json")
    try:
        out = await asyncio.wait_for(fd.webhook(product_id, json.loads(body)), timeout=9)
        raw = json.dumps(out, default=str).encode()
        if wid:
            v.remember(wid, 200, raw)
        return Response(raw, media_type="application/json")
    except Exception as e:  # not remembered: Sim Hours retries and the app's own claims keep it exactly once
        return JSONResponse({"ok": False, "error": repr(e)}, status_code=500)


async def product_health(request: Request):
    v = deployer.live_version(request.path_params["product_id"])
    if not v:
        return JSONResponse({"ok": False}, status_code=503)
    ok = await deployer.health(v)
    return JSONResponse({"ok": ok, "version": v.version}, status_code=200 if ok else 503)


async def retry(request: Request):
    if request.client is None or request.client.host not in ("127.0.0.1", "::1"):
        return JSONResponse({"error": "local only"}, status_code=403)
    return JSONResponse(orders.retry(request.path_params["order_id"]))


async def hotfix(request: Request):
    if request.client is None or request.client.host not in ("127.0.0.1", "::1"):
        return JSONResponse({"error": "local only"}, status_code=403)
    body = await request.json()
    return JSONResponse(await orders.hotfix(request.path_params["product_id"], body.get("reason", "operator hotfix")))


async def health(_: Request):
    return JSONResponse({"ok": True, **fd.describe(), "live": deployer.live})


@contextlib.asynccontextmanager
async def lifespan(app):
    from . import llm
    await llm.autoconfigure()
    await deployer.restore()
    if orders.orders:  # keep logging deliveries under the open run after a restart
        last = max(orders.orders.values(), key=lambda o: o.get("received_at", 0))
        traffic.run_id = last.get("run_id") or ""
    relay_task = None
    if config.RELAY_URL and config.RELAY_KEY:
        from .relay import Relay
        relay_task = asyncio.create_task(Relay(fd).run())
    yield
    if relay_task:
        relay_task.cancel()
    deployer.stop_all()


app = Starlette(routes=[
    Route("/mcp", mcp, methods=["POST", "GET", "DELETE"]),
    Route("/", mcp, methods=["POST"]),
    Route("/webhooks/{product_id}", webhook, methods=["POST"]),
    Route("/products/{product_id}/health", product_health),
    Route("/health", health),
    Route("/admin/retry/{order_id}", retry, methods=["POST"]),
    Route("/admin/hotfix/{product_id}", hotfix, methods=["POST"]),
], lifespan=lifespan)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=config.PORT, log_level="info")
