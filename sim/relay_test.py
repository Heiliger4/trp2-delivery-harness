"""Checks the relay loop: health, describe, submit_order, deliver and a webhook all come back as replies."""
import asyncio, os, pathlib, subprocess, sys, time
import httpx
ROOT = pathlib.Path(__file__).resolve().parent.parent


async def main():
    work = "/tmp/harness-relay-test"
    subprocess.run(["rm", "-rf", work])
    env = {**os.environ, "HARNESS_MODEL_API_KEY": "", "HARNESS_MODEL_API_KEY_2": "", "HARNESS_MODEL_FALLBACKS": "", "HARNESS_BUILDER_MODEL": "", "HARNESS_EXAMINER_MODEL": "", "HARNESS_READER_MODEL": "", "HARNESS_OPENAI_BASE_URL": "", "PORT": "18444", "HARNESS_WORKDIR": work, "HARNESS_RECORDS": work + "/records", "HARNESS_APP_PORT_BASE": "19300",
           "SIMHOURS_RELAY_URL": "http://127.0.0.1:18900/api/mcp/relay", "SIMHOURS_RELAY_KEY": "swrelay.v1.test"}
    procs = [subprocess.Popen([sys.executable, str(ROOT / "sim/fake_relay.py"), "18900"]),
             subprocess.Popen([sys.executable, str(ROOT / "sim/fake_world.py"), "18801"])]
    await asyncio.sleep(1.5)
    procs.append(subprocess.Popen([sys.executable, "-m", "factory.server"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    ok = True
    try:
        async with httpx.AsyncClient() as c:
            await asyncio.sleep(2.5)
            w = {"mcp_url": "http://127.0.0.1:18801/mcp", "factory_token": "f", "app_token": "a", "webhook_secret": "", "inbound_url": "", "inbound_secret": ""}
            items = [{"message_id": "m1", "kind": "health"},
                     {"message_id": "m2", "kind": "call", "tool": "describe", "arguments": {}},
                     {"message_id": "m3", "kind": "call", "tool": "submit_order", "arguments": {"order_id": "o1", "run_id": "rr", "kind": "new_product", "client_name": "Halden Trail", "request_text": "refund desk", "world": w, "virtual_now": "2026-12-14T06:00:00Z"}}]
            for it in items:
                await c.post("http://127.0.0.1:18900/push", json=it)
            await asyncio.sleep(4)
            # every poll that is waiting now hangs with keep-alives, like run 1; the watchdog must recover
            await c.post("http://127.0.0.1:18900/hang", json={"n": 1})
            await asyncio.sleep(45)
            await c.post("http://127.0.0.1:18900/push", json={"message_id": "m4", "kind": "call", "tool": "deliver", "arguments": {"product_id": "halden-trail-refund-desk", "request_id": "q1", "kind": "ticket.created", "virtual_now": "2026-12-14T10:00:00Z", "payload": {"ticket_id": "T2"}}})
            await asyncio.sleep(12)
            state = (await c.get("http://127.0.0.1:18801/state")).json()
            aid = next(iter(state["approvals"]), None)
            await c.post("http://127.0.0.1:18900/push", json={"message_id": "m5", "kind": "webhook", "event": {"type": "approval.decided", "data": {"approval_id": aid, "decision": "approved"}}})
            await c.post("http://127.0.0.1:18900/push", json={"message_id": "m2", "kind": "call", "tool": "describe", "arguments": {}})
            await asyncio.sleep(3)
            rep = (await c.get("http://127.0.0.1:18900/replies")).json()
            for k in ("m1", "m2", "m3", "m4", "m5"):
                print(k, str(rep.get(k))[:220])
                ok &= k in rep and "error" not in rep[k]
            refunds = [e for e in (await c.get("http://127.0.0.1:18801/state")).json()["effects"] if e["tool"] == "payments_refund"]
            print("refunds", [(e["args"]["order_id"], e["args"]["amount"]) for e in refunds])
            ok &= len(refunds) == 1
    finally:
        for p in procs:
            p.terminate()
    print("RESULT:", "PASS" if ok else "FAIL")

asyncio.run(main())
