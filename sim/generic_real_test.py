"""The Friday path with real models: an order no template recognises, against the stand-in world.
The builder and examiner models come from .env (HARNESS_BUILDER_MODEL / HARNESS_EXAMINER_MODEL)."""
import asyncio, json, os, pathlib, subprocess, sys, time
import httpx
ROOT = pathlib.Path(__file__).resolve().parent.parent


async def main():
    work = "/tmp/harness-generic-real"
    subprocess.run(["rm", "-rf", work])
    env = {**os.environ, "SIMHOURS_RELAY_URL": "", "PORT": "18446", "HARNESS_WORKDIR": work, "HARNESS_RECORDS": work + "/records",
           "HARNESS_APP_PORT_BASE": "19700", "HARNESS_CHECKS": work + "/checks", "HARNESS_READER_OFF": "1"}
    procs = [subprocess.Popen([sys.executable, str(ROOT / "sim/fake_world.py"), "18803"])]
    await asyncio.sleep(1.5)
    procs.append(subprocess.Popen([sys.executable, "-m", "factory.server"], cwd=ROOT, env=env,
                                  stdout=open(work + ".log", "w"), stderr=subprocess.STDOUT))
    await asyncio.sleep(3)
    t0 = time.time()
    try:
        async with httpx.AsyncClient(timeout=120) as c:
            async def call(name, args):
                r = await c.post("http://127.0.0.1:18446/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
                return r.json()["result"]["structuredContent"]
            w = {"mcp_url": "http://127.0.0.1:18803/mcp", "factory_token": "f", "app_token": "a"}
            sub = await call("submit_order", {"order_id": "g1", "run_id": "rg", "kind": "new_product", "client_name": "Halden Outfitters",
                                              "request_text": "We sell outdoor gear online. We want software that handles each customer ticket about an order the way our people would, passes odd ones to the team, and needs approval in team chat above our limit. Every decision should name the rule it rests on.",
                                              "world": w, "virtual_now": "2026-12-13T23:00:00Z"})
            for _ in range(240):
                st = await call("order_status", {"order_id": "g1"})
                if st["state"] in ("live", "failed"):
                    break
                await asyncio.sleep(5)
            print("order", st, round(time.time() - t0), "s")
            for tid, now in [("T1", "2026-12-14T10:00:00Z"), ("T3", "2026-12-14T10:00:00Z"), ("T5", "2026-12-14T10:00:00Z"), ("T8", "2026-12-14T10:00:00Z"), ("T9", "2026-12-14T10:00:00Z")]:
                r = await call("deliver", {"product_id": sub["product_id"], "request_id": "x" + tid, "kind": "ticket.created", "virtual_now": now, "payload": {"ticket_id": tid}})
                print(" ", tid, r["status"], r["summary"][:150])
        for l in open(work + "/records/ledger/ledger.jsonl"):
            e = json.loads(l)
            print("  ledger:", e["stage"], e["harness"], e["model"], e["outcome"][:60], e.get("tokens_in"), e.get("tokens_out"), round(e.get("cost_usd", 0), 4), e["seconds"], "s")
        g = work + "/records/gate/gate.jsonl"
        if os.path.exists(g):
            for l in open(g):
                e = json.loads(l); print("  gate:", e["version"], e.get("passed"), "/", e.get("total"), "ungated" if e.get("ungated") else "", [f["id"] for f in e.get("failures", [])][:10])
    finally:
        for p in procs:
            p.terminate()

asyncio.run(main())
