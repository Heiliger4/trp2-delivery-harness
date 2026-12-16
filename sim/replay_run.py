"""Replays a recorded Sim Hours run through today's refund desk, offline, and compares every side effect.

Reads the world's answers recorded in var/state/<product>/<run>/app-*.jsonl (tickets, orders, returns, out-of-stock
replies), serves them back, runs every recorded delivery in order with the policy history of the run's mold, then
prints each ticket whose side effects differ from what the run did. Nothing is sent anywhere.
Usage: uv run python sim/replay_run.py <run_id> [--reader]"""
import asyncio, glob, json, os, sys, time, pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "templates")); sys.path.insert(0, str(ROOT / "templates" / "refund_desk"))
from appkit.mcp_client import ToolError
from appkit.store import Store
from app import desk

RUN = sys.argv[1]
STATE = ROOT / "var" / "state" / "halden-trail-refund-desk" / RUN
READS = ("helpdesk_get_ticket", "payments_get_order", "payments_find_orders", "helpdesk_customer_returns", "teamchat_get_approval")
recorded, writes_by_ticket = {}, {}
deliveries, webhooks = [], []
for f in sorted(glob.glob(str(STATE / "app-*.jsonl"))):
    for l in open(f):
        e = json.loads(l)
        if e.get("event") == "call":
            key = (e["tool"], json.dumps(e["args"], sort_keys=True))
            if e["tool"] in READS or e["tool"] == "payments_replacement":
                if key not in recorded or (e.get("ok") and not recorded[key].get("ok")):
                    recorded[key] = e  # an outage's errors are replaced by the answer that followed
            if e["tool"] not in READS and e.get("ok"):
                tid = (e["args"].get("ticket_id") or e["args"].get("idempotency_key", "").split(":")[0] or e["args"].get("subject"))
                writes_by_ticket.setdefault(tid, set()).add((e["tool"], e["args"].get("amount"), e["args"].get("status"), e["args"].get("line_id"), e["args"].get("free")))
for l in open(ROOT / "runs" / "relay.jsonl"):
    e = json.loads(l)
    it = e.get("item") or {}
    if e.get("event") == "item" and it.get("run_id") == RUN and it.get("tool") == "deliver":
        deliveries.append(it["args"])
    if e.get("event") == "item" and it.get("run_id") == RUN and it.get("kind") == "webhook":
        webhooks.append(it)

class FakeWorld:
    def __init__(self): self.calls = []; self.client = type("C", (), {"tools": {}})()
    async def schemas(self): return {}
    def schema(self, tool): return {}
    def has(self, t): return True
    async def call(self, tool, deadline=None, **kw):
        kw = {k: v for k, v in kw.items() if v is not None}
        self.calls.append((tool, kw))
        if tool in READS or tool == "payments_replacement":
            for k, e in recorded.items():
                if k[0] == tool and all(str(e["args"].get(a)) == str(kw.get(a)) for a in e["args"] if a not in ("idempotency_key",)):
                    if not e.get("ok"):
                        raise ToolError(tool, e.get("error", "error"))
                    return e.get("result")
            if tool == "payments_replacement":
                return {"replacement_id": "rp_new", "ok": True}
            raise ToolError(tool, "not recorded")
        if tool == "teamchat_request_approval":
            return {"approval_id": "ap_" + kw["subject"]}
        return {"ok": True}

class Ctx:
    def __init__(self):
        mold = json.load(open(sorted(glob.glob(str(ROOT / "var" / "releases" / "halden-trail-refund-desk" / "*" / "mold.json")), key=os.path.getmtime)[-1]))
        self.mold, self.policy, self.version = mold, mold["policy"], "replay"
        self.store = Store(":memory:"); self.world = FakeWorld(); self.locks = {}
        from appkit.llm import Reader
        self.reader = Reader.from_env() if "--reader" in sys.argv else None
    def lock(self, k): return self.locks.setdefault(k, asyncio.Lock())
    def log(self, e): pass

async def main():
    ctx = Ctx()
    out = {}
    for d in deliveries:
        if d["request_id"].startswith("again-"):
            continue
        n0 = len(ctx.world.calls)
        res = await desk.handle(dict(d), ctx, time.time() + 100)
        tid = d["payload"].get("ticket_id")
        for aid in [v["approval_id"] for _, v in ctx.store.items("pending") if v["ticket_id"] == tid and not v.get("done")]:
            await desk.apply_decision(aid, "approved", ctx, time.time() + 100)
        acts = set()
        for tool, kw in ctx.world.calls[n0:]:
            if tool not in READS and tool not in ("helpdesk_note", "helpdesk_reply"):
                acts.add((tool, kw.get("amount"), kw.get("status"), kw.get("line_id"), kw.get("free")))
        out[tid] = (res, acts)
    diff = 0
    for tid, (res, acts) in out.items():
        old = {a for a in writes_by_ticket.get(tid, set()) if a[0] not in ("helpdesk_note", "helpdesk_reply")}
        if acts != old:
            diff += 1
            print(f"{tid}: {res['summary'][:110]}\n   now : {sorted(acts, key=str)}\n   run : {sorted(old, key=str)}")
    print(f"{len(out)} tickets replayed, {diff} differ from the run")
asyncio.run(main())
