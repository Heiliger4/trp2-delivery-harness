"""The HTTP server of one running version of a product. Only the harness talks to it (127.0.0.1).

POST /deliver  -> the product's handle(delivery, ctx)
POST /event    -> the product's on_event(event, ctx)   (webhooks, already verified by the harness)
GET  /health   -> {ok, version, product_id}
"""
from __future__ import annotations

import asyncio
import importlib
import json
import os
import pathlib
import sys
import time
import traceback

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .llm import Reader
from .store import Store
from .world import World


class Ctx:
    def __init__(self):
        self.product_id = os.environ["PRODUCT_ID"]
        self.version = os.environ["VERSION"]
        state = pathlib.Path(os.environ["PRODUCT_STATE"])
        state.mkdir(parents=True, exist_ok=True)
        self.state_dir = state
        self.store = Store(str(state / "app.sqlite"))
        self._logf = open(state / f"app-{self.version}.jsonl", "a", buffering=1)
        self.world = World(os.environ["WORLD_MCP_URL"], os.environ["APP_TOKEN"], log=self.log)
        mold_path = pathlib.Path(os.environ["MOLD_PATH"])
        self.mold = json.loads(mold_path.read_text())
        self.policy = self.mold.get("policy", {})
        self.reader = Reader.from_env()
        self.locks: dict[str, asyncio.Lock] = {}

    def lock(self, key: str) -> asyncio.Lock:
        return self.locks.setdefault(key, asyncio.Lock())

    def log(self, e: dict):
        e = {"ts": time.time(), "version": self.version, **e}
        try:
            self._logf.write(json.dumps(e, default=str) + "\n")
        except Exception:
            pass


def build_app(module_name: str = "app.desk") -> Starlette:
    mod = importlib.import_module(module_name)
    ctx = Ctx()

    async def health(_: Request):
        return JSONResponse({"ok": True, "version": ctx.version, "product_id": ctx.product_id})

    async def deliver(req: Request):
        body = await req.json()
        t0 = time.time()
        deadline = t0 + float(body.pop("_deadline_s", 100))
        try:
            out = await mod.handle(body, ctx, deadline)
        except Exception as e:
            ctx.log({"event": "deliver_error", "request_id": body.get("request_id"), "error": repr(e),
                     "tb": traceback.format_exc()[-2000:]})
            out = {"status": "deferred", "retry": True, "summary": f"Accepted; an error occurred and the ticket was kept for a person: {e!r}"[:2000]}
        out.setdefault("request_id", body.get("request_id"))
        out["served_by_version"] = ctx.version
        ctx.log({"event": "deliver", "request_id": body.get("request_id"), "kind": body.get("kind"),
                 "status": out.get("status"), "ms": int((time.time() - t0) * 1000), "summary": out.get("summary")})
        return JSONResponse(out)

    async def event(req: Request):
        body = await req.json()
        try:
            out = await mod.on_event(body, ctx)
        except Exception as e:
            ctx.log({"event": "event_error", "error": repr(e), "tb": traceback.format_exc()[-2000:], "body": body})
            return JSONResponse({"ok": False, "error": repr(e)}, status_code=500)
        ctx.log({"event": "webhook", "type": body.get("type"), "out": out})
        return JSONResponse({"ok": True, **(out or {})})

    return Starlette(routes=[Route("/health", health), Route("/deliver", deliver, methods=["POST"]),
                             Route("/event", event, methods=["POST"])])


if __name__ == "__main__":
    sys.path.insert(0, os.getcwd())
    uvicorn.run(build_app(os.environ.get("APP_MODULE", "app.desk")), host="127.0.0.1",
                port=int(os.environ["PORT"]), log_level="warning")
