"""Plays a short Halden Trail shift against the fake world and the harness, then checks the world's state.
Usage: uv run python sim/run_local.py   (starts both servers itself)"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import subprocess
import sys
import time
import uuid

import httpx

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from factory.frontdoor import sign  # noqa: E402

HARNESS = "http://127.0.0.1:18443/mcp"
WORLD = "http://127.0.0.1:18800/mcp"
SECRET = "whsec_" + __import__("base64").b64encode(b"local-test-secret-123456").decode()
WH_SECRET = "whsec_" + __import__("base64").b64encode(b"webhook-secret-abcdef").decode()


async def rpc(c, method, params=None):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
    wid, ts = "msg_" + uuid.uuid4().hex, int(time.time())
    r = await c.post(HARNESS, content=body, headers={"content-type": "application/json", "webhook-id": wid,
                                                       "webhook-timestamp": str(ts), "webhook-signature": sign(SECRET, wid, ts, body)})
    r.raise_for_status()
    return r.json()["result"]["structuredContent"]


async def deliver(c, product, rid, ticket, now):
    return await rpc(c, "tools/call", {"name": "deliver", "arguments": {"product_id": product, "request_id": rid, "kind": "ticket.created",
                                                                          "virtual_now": now, "payload": {"ticket_id": ticket}}})


async def webhook(c, product, event, wid=None):
    body = json.dumps(event).encode()
    wid, ts = wid or "evt_" + uuid.uuid4().hex, int(time.time())
    r = await c.post(f"http://127.0.0.1:18443/webhooks/{product}", content=body,
                     headers={"webhook-id": wid, "webhook-timestamp": str(ts), "webhook-signature": sign(WH_SECRET, wid, ts, body)})
    return r.status_code, r.json()


async def main():
    work = pathlib.Path(os.environ.get("TEST_WORKDIR", "/tmp/harness-local-test"))
    subprocess.run(["rm", "-rf", str(work)])
    env = {**os.environ, "HARNESS_MODEL_API_KEY": "", "HARNESS_MODEL_API_KEY_2": "", "HARNESS_MODEL_FALLBACKS": "", "HARNESS_BUILDER_MODEL": "", "HARNESS_EXAMINER_MODEL": "", "HARNESS_READER_MODEL": "", "HARNESS_OPENAI_BASE_URL": "", "SIMHOURS_RELAY_URL": "", "PORT": "18443", "SIMHOURS_SIGNING_SECRET": SECRET, "HARNESS_WORKDIR": str(work),
           "HARNESS_RECORDS": str(work / "records"), "HARNESS_APP_PORT_BASE": "19100"}
    world = subprocess.Popen([sys.executable, str(ROOT / "sim" / "fake_world.py"), "18800"])
    harness = subprocess.Popen([sys.executable, "-m", "factory.server"], cwd=ROOT, env=env)
    fails = []
    try:
        await asyncio.sleep(2.5)
        async with httpx.AsyncClient(timeout=200) as c:
            d = await rpc(c, "tools/call", {"name": "describe", "arguments": {}})
            print("describe", d)
            w = {"mcp_url": WORLD, "factory_token": "f", "app_token": "a", "webhook_secret": WH_SECRET, "inbound_url": "", "inbound_secret": ""}
            sub = await rpc(c, "tools/call", {"name": "submit_order", "arguments": {"order_id": "ord_1", "run_id": "run_local", "kind": "new_product",
                    "client_name": "Halden Trail", "request_text": "We want software that reads each return and refund request...", "world": w,
                    "virtual_now": "2026-12-14T06:00:00Z"}})
            again = await rpc(c, "tools/call", {"name": "submit_order", "arguments": {"order_id": "ord_1", "kind": "new_product", "request_text": "x", "world": w}})
            product = sub["product_id"]
            print("submit", sub, again)
            for _ in range(360):
                st = await rpc(c, "tools/call", {"name": "order_status", "arguments": {"order_id": "ord_1"}})
                if st["state"] in ("live", "failed"):
                    break
                await asyncio.sleep(0.5)
            print("status", st)
            if st["state"] != "live":
                fails.append("not live")
                return fails
            now = "2026-12-14T10:00:00Z"
            res = await asyncio.gather(*(deliver(c, product, f"r{i}", t, "2026-12-11T10:05:00Z" if t == "T4" else now)
                                         for i, t in enumerate(["T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8", "T9", "T10", "T11"])))
            for r in res:
                print(" ", r["request_id"], r["status"], r.get("served_by_version"), r["summary"][:150])
            dup = await deliver(c, product, "r1", "T2", now)
            assert dup == res[1], ("repeat request_id changed", dup, res[1])
            state = (await c.get("http://127.0.0.1:18800/state")).json()
            approvals = list(state["approvals"].keys())
            print("approvals", {k: v["amount"] for k, v in state["approvals"].items()})
            for aid in approvals:
                ev = {"type": "approval.decided", "timestamp": now, "data": {"approval_id": aid, "decision": "approved", "by": "tomas", "amount": state["approvals"][aid]["amount"]}}
                print("webhook", await webhook(c, product, ev))
                print("webhook dup (new id)", await webhook(c, product, ev))
            # change order
            ch = await rpc(c, "tools/call", {"name": "submit_order", "arguments": {"order_id": "ord_2", "run_id": "run_local", "kind": "change",
                    "product_id": product, "client_name": "Halden Trail", "world": w, "virtual_now": "2026-12-15T11:00:00Z",
                    "request_text": "Our holiday returns policy starts now. Orders delivered from November 15 to December 31 get 45 days for a full refund; other orders keep 30. Store credit for late returns gets a 10% bonus on the credit amount, after the label fee. And finance wants to see more of the refunds: the approval limit drops to $150. Everything else stays the same."}})
            # traffic during the switch
            during = asyncio.gather(*(deliver(c, product, f"rc{i}", "T5", "2026-12-15T11:00:01Z") for i in range(5)))
            for _ in range(120):
                st = await rpc(c, "tools/call", {"name": "order_status", "arguments": {"order_id": "ord_2"}})
                if st["state"] in ("live", "failed"):
                    break
                await asyncio.sleep(0.3)
            print("change", ch, st, [x["status"] for x in await during])
            r21 = await deliver(c, product, "r21", "T21", "2026-12-15T12:01:00Z")
            r23 = await deliver(c, product, "r23", "T23", "2026-12-15T12:06:00Z")
            print("after change", r21, r23)
            again1 = await deliver(c, product, "r1-resent", "T1", "2026-12-15T13:00:00Z")
            print("resend", again1)
            await asyncio.sleep(25)  # background retries after the outages
            state = (await c.get("http://127.0.0.1:18800/state")).json()
            money = [(e["tool"], e["args"].get("order_id"), e["args"].get("amount")) for e in state["effects"] if e["tool"] in ("payments_refund", "payments_credit")]
            print("money", money)
            print("status", state["status"])
            exp_money = sorted([("payments_refund", "HT-1001", 17200), ("payments_refund", "HT-1002", 41200), ("payments_credit", "HT-1007", 8200),
                                ("payments_refund", "HT-1009", 4343), ("payments_refund", "HT-1011", 41200)])
            if sorted(money) != exp_money:
                fails.append(f"money {sorted(money)} != {exp_money}")
            exp_status = {"T1": "solved", "T2": "solved", "T3": "waiting_on_customer", "T4": "solved", "T5": "solved", "T6": "waiting_on_customer",
                          "T7": "solved", "T8": "with_person", "T9": "solved", "T10": "with_person", "T11": "solved", "T23": "waiting_on_customer"}
            for k, v in exp_status.items():
                if state["status"].get(k) != v:
                    fails.append(f"{k} status {state['status'].get(k)} != {v}")
            gift = [e for e in state["effects"] if e["tool"] == "payments_credit" and e["args"]["order_id"] == "HT-1007"]
            if not gift or gift[0]["args"]["customer"] != "cus_recipient":
                fails.append(f"gift credit went to {gift[0]['args']['customer'] if gift else None}, not the recipient")
            if not state["changes"]:
                fails.append("change not reported live")
            if "167.20" not in " ".join(state["replies"].get("T23", [])):
                fails.append(f"T23 offer wrong: {state['replies'].get('T23')}")
            if r21["status"] != "deferred":
                fails.append("T21 should wait for approval under the $150 limit")
            if not any(e["tool"] == "payments_replacement" for e in state["effects"]):
                fails.append("no replacement for T4")
            print("replies T11:", state["replies"].get("T11"))
    finally:
        harness.terminate()
        world.terminate()
    return fails


if __name__ == "__main__":
    f = asyncio.run(main())
    print("\nRESULT:", "PASS" if not f else "FAIL")
    for x in f:
        print(" -", x)
    sys.exit(1 if f else 0)
