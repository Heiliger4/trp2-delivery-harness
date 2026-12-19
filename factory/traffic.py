"""The traffic channel: deliver calls in, the live version's answer out.

- The same request_id twice returns the first result and changes nothing (sqlite + in-flight futures).
- The version is chosen when the request arrives and recorded as served_by_version.
- During a switch, a request already sent to the old version finishes there; new requests go to the new one.
- If the version cannot answer before the deadline, the channel answers `deferred` in time and lets the
  version finish the work; the late result is recorded against the same request_id.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import random
import time

import httpx

from .config import RECORDS, VAR
from .deploy import Deployer


class Traffic:
    def __init__(self, deployer: Deployer):
        self.deployer = deployer
        self.db = sqlite3.connect(str(VAR / "deliveries.sqlite"), check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS d (request_id TEXT PRIMARY KEY, result TEXT, ts REAL)")
        self.lock = threading.Lock()
        self.inflight: dict[str, asyncio.Future] = {}
        self.run_id = ""
        self.default_deadline = 120.0

    def _key(self, rid):
        return f"{self.run_id}:{rid}"  # request ids repeat across runs of one scenario

    def _get(self, rid):
        rid = self._key(rid)
        with self.lock:
            row = self.db.execute("SELECT result FROM d WHERE request_id=?", (rid,)).fetchone()
        return json.loads(row[0]) if row else None

    def _put(self, rid, result):
        rid = self._key(rid)
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO d VALUES (?,?,?)", (rid, json.dumps(result), time.time()))

    def _log(self, args, result, t0, version, note=""):
        path = RECORDS / "deliveries" / f"{self.run_id or 'no-run'}.jsonl"
        e = {"request_id": args.get("request_id"), "product_id": args.get("product_id"), "kind": args.get("kind"),
             "virtual_now": args.get("virtual_now"), "served_by_version": version, "status": result.get("status"),
             "received_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)), "ms": int((time.time() - t0) * 1000),
             "summary": (result.get("summary") or "")[:300], "note": note}
        with path.open("a") as f:
            f.write(json.dumps(e) + "\n")

    async def deliver(self, args: dict) -> dict:
        rid = str(args.get("request_id") or "")
        if not rid:
            return {"request_id": "", "status": "rejected", "summary": "request_id is required"}
        prior = self._get(rid)
        if prior:
            return prior
        if self._key(rid) in self.inflight:
            return await asyncio.shield(self.inflight[self._key(rid)])
        fut = asyncio.get_running_loop().create_future()
        self.inflight[self._key(rid)] = fut
        try:
            result = await self._route(args)
            fut.set_result(result)
            return result
        except Exception as e:
            fut.set_exception(e)
            raise
        finally:
            self.inflight.pop(self._key(rid), None)

    async def _route(self, args: dict) -> dict:
        t0 = time.time()
        rid = str(args["request_id"])
        product = str(args.get("product_id") or "")
        v = self.deployer.live_version(product)
        if v is None:
            alt = self.deployer.any_product()
            v = self.deployer.live_version(alt) if alt else None
        if v is None:
            res = {"request_id": rid, "status": "rejected", "summary": f"No live version for product {product!r}."}
            self._log(args, res, t0, None, "no live version")
            return res  # not stored: a retry after go-live should be served
        if args.get("_answer_within_s"):
            budget = float(args["_answer_within_s"])  # already includes the relay's own margin
        else:
            budget = float(args.get("_deadline_s") or self.default_deadline) - 12
        # the app works to the real deadline in the background; we answer at `budget`
        body = {k: v for k, v in args.items() if k != "_answer_within_s"}
        body["_deadline_s"] = 100
        v.inflight += 1
        task = asyncio.create_task(self._post(v, body))
        try:
            done, _ = await asyncio.wait({task}, timeout=max(budget, 4))
            if task in done:
                res = task.result()
            else:
                res = {"request_id": rid, "status": "deferred", "served_by_version": v.version,
                       "summary": "Accepted; still working within the app. The outcome will follow."}
                self._put(rid, res)
                self._log(args, res, t0, v.version, "answered deferred at the deadline; work continues")
                asyncio.create_task(self._late(task, args, t0, v))
                return res
        except Exception as e:
            res = {"request_id": rid, "status": "deferred", "served_by_version": v.version,
                   "summary": f"Accepted; the app hit an error and the request was kept for a person: {e!r}"[:2000]}
            self._log(args, res, t0, v.version, "transport error")
            return res
        finally:
            if task.done():
                v.inflight -= 1
        res["request_id"] = rid
        res.setdefault("served_by_version", v.version)
        if self._unfinished(res):
            asyncio.create_task(self._finish(body))
        res["summary"] = (res.get("summary") or "")[:2000]
        res = {k: res[k] for k in ("request_id", "status", "served_by_version", "summary") if k in res}
        self._put(rid, res)
        self._log(args, res, t0, v.version)
        return res

    async def _late(self, task, args, t0, v):
        try:
            res = await task
            self._log(args, res, t0, v.version, "late result after deferred answer")
            if self._unfinished(res):
                asyncio.create_task(self._finish({**args, "_deadline_s": 100}))
        except Exception as e:
            self._log(args, {"status": "error", "summary": repr(e)}, t0, v.version, "late error")
        finally:
            v.inflight -= 1

    @staticmethod
    def _unfinished(res: dict) -> bool:
        s = str(res.get("summary", "")).lower()
        return res.get("status") == "deferred" and (bool(res.get("retry")) or "unavailable" in s or "error occurred" in s or "could not read" in s or "deadline reached" in s)

    async def _finish(self, body: dict):
        """A ticket deferred only because a service failed is not done: hand it to the live app again, with growing waits.
        The app keys every side effect on the ticket, so this cannot repeat one."""
        for wait in (20, 45, 90, 180, 300):
            await asyncio.sleep(wait * random.uniform(0.8, 1.2))
            v = self.deployer.live_version(str(body.get("product_id") or ""))
            if v is None:
                return
            t0 = time.time()
            try:
                res = await self._post(v, {**body, "_deadline_s": 100})
            except Exception:
                continue
            self._log(body, res, t0, v.version, "finished in the background after a deferral")
            if not self._unfinished(res):
                return

    async def _post(self, v, body) -> dict:
        r = await self.deployer.http.post(v.url + "/deliver", json=body, timeout=300)
        r.raise_for_status()
        return r.json()

    async def event(self, product_id: str | None, event: dict) -> dict:
        """A webhook for a product (approval.decided, refund.settled): to the live version."""
        v = self.deployer.live_version(product_id or "") or (
            self.deployer.live_version(self.deployer.any_product()) if self.deployer.any_product() else None)
        if v is None:
            return {"ok": False, "error": "no live version"}
        v.inflight += 1
        try:
            r = await self.deployer.http.post(v.url + "/event", json=event, timeout=60)
            out = r.json()
            out["served_by_version"] = v.version
            path = RECORDS / "deliveries" / f"{self.run_id or 'no-run'}-webhooks.jsonl"
            with path.open("a") as f:
                f.write(json.dumps({"ts": time.time(), "type": event.get("type"), "served_by_version": v.version,
                                    "data": event.get("data"), "out": out}, default=str) + "\n")
            if r.status_code >= 400:
                raise RuntimeError(f"app answered {r.status_code}: {out}")
            return out
        finally:
            v.inflight -= 1
