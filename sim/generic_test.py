"""Runs a new_product order the templates don't cover, with and without a (stand-in) model."""
import asyncio, json, os, pathlib, subprocess, sys
import httpx
ROOT = pathlib.Path(__file__).resolve().parent.parent


async def run(with_model: bool):
    work = f"/tmp/harness-generic-{int(with_model)}"
    subprocess.run(["rm", "-rf", work])
    env = {**os.environ, "HARNESS_MODEL_API_KEY": "", "HARNESS_MODEL_API_KEY_2": "", "HARNESS_MODEL_FALLBACKS": "", "HARNESS_BUILDER_MODEL": "", "HARNESS_EXAMINER_MODEL": "", "HARNESS_READER_MODEL": "", "HARNESS_OPENAI_BASE_URL": "", "SIMHOURS_RELAY_URL": "", "PORT": "18445", "HARNESS_WORKDIR": work, "HARNESS_RECORDS": work + "/records", "HARNESS_APP_PORT_BASE": "19500",
           "HARNESS_CHECKS": work + "/checks"}
    if with_model:
        env.update(HARNESS_OPENAI_BASE_URL="http://127.0.0.1:18901/v1", HARNESS_MODEL_API_KEY="test", HARNESS_BUILDER_MODEL="fake-builder",
                   HARNESS_EXAMINER_MODEL="fake-examiner")
    procs = [subprocess.Popen([sys.executable, str(ROOT / "sim/fake_world.py"), "18802"]),
             subprocess.Popen([sys.executable, str(ROOT / "sim/fake_llm.py"), "18901"])]
    await asyncio.sleep(1.5)
    procs.append(subprocess.Popen([sys.executable, "-m", "factory.server"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    await asyncio.sleep(2.5)
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            async def call(name, args):
                r = await c.post("http://127.0.0.1:18445/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
                return r.json()["result"]["structuredContent"]
            w = {"mcp_url": "http://127.0.0.1:18802/mcp", "factory_token": "f", "app_token": "a"}
            sub = await call("submit_order", {"order_id": "g1", "run_id": "rg", "kind": "new_product", "client_name": "Acme Rentals",
                                              "request_text": "We rent kayaks and need software that handles booking changes.", "world": w})
            for _ in range(60):
                st = await call("order_status", {"order_id": "g1"})
                if st["state"] in ("live", "failed"):
                    break
                await asyncio.sleep(0.5)
            print("with_model" if with_model else "no_model", sub["product_id"], st)
            r = await call("deliver", {"product_id": sub["product_id"], "request_id": "x1", "kind": "ticket.created", "virtual_now": "2026-12-14T10:00:00Z", "payload": {"ticket_id": "T1"}})
            print("  deliver:", r)
            for l in open(work + "/records/ledger/ledger.jsonl"):
                e = json.loads(l)
                print("  ledger:", e["stage"], e["harness"], e["model"], e["outcome"], e.get("tokens_in"), e.get("cost_usd"))
            return st["state"] == "live"
    finally:
        for p in procs:
            p.terminate()

ok = asyncio.run(run(False)) and asyncio.run(run(True))
print("RESULT:", "PASS" if ok else "FAIL")
