"""Practice smoke test. Before a model-built app is checked, it handles real records on the client's practice copy,
so crashes and wrong service calls are found while the clock is still frozen. Nothing here touches the live copy."""
from __future__ import annotations

import asyncio
import json
import pathlib
import re
import shutil
import sys
import tempfile

from .config import RECORDS, TEMPLATES, VAR

SAMPLE_CHARS = 14000


def recorded(product_id: str) -> dict:
    """Successful reads this harness's apps made for this product in earlier runs: real records, real shapes."""
    out: dict = {}
    for f in sorted((VAR / "state" / product_id).glob("*/app-*.jsonl")):
        for line in f.read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            tool = str(e.get("tool", ""))
            if e.get("event") == "call" and e.get("ok") and re.search(r"(^|_)(get|search|list|cutoffs)(_|$)", tool):
                out[f"{tool}|{json.dumps(e.get('args') or {}, sort_keys=True)}"] = e.get("result")
    return out


def from_records(records: dict) -> tuple[dict, list[dict]]:
    """Sample records for the builder, and tickets to try, one per distinct message."""
    samples, tickets, texts = {}, [], set()
    rows = [(k.split("|")[0], json.loads(k.split("|", 1)[1]), v) for k, v in records.items()]
    for tool, args, res in rows:
        if tool.endswith("get_ticket") and isinstance(res, dict):
            text = re.sub(r"[A-Z]{2,}-?\d+|\d+", "#", str(res.get("text") or ""))
            if text not in texts:
                texts.add(text)
                samples[f"{tool}({args.get('ticket_id')})"] = res
                order = re.search(r'"order_id"\s*:\s*"([^"]+)"', json.dumps(res))
                tickets.append({"ticket_id": args.get("ticket_id"), **({"order_id": order.group(1)} if order else {})})
    others = sorted((r for r in rows if not r[0].endswith("get_ticket")), key=lambda r: -len(json.dumps(r[2])))
    for tool, args, res in others:
        samples[f"{tool}({','.join(map(str, args.values()))})"] = res
    return samples, tickets


async def collect_samples(world, tools: dict, product_id: str) -> tuple[dict, list[dict]]:
    """Real record shapes and a list of practice tickets. Ids come from the services' own answers, and from deliveries
    this harness was sent for the same product in earlier runs (its own records)."""
    seen_before = recorded(product_id)
    if seen_before:
        return from_records(seen_before)
    ids: list[str] = []
    for f in sorted((RECORDS / "deliveries").glob("*.jsonl")):
        for line in f.read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            rid = str(r.get("request_id") or "")
            if r.get("product_id") == product_id and r.get("kind") == "ticket.created" and not rid.startswith("again"):
                ids.append(rid)
    ids = list(dict.fromkeys(ids))
    if not ids:
        for tool in (t for t in tools if t.endswith("_search")):
            for q in ("", "a", "order"):
                try:
                    res = await world.call(tool, {"query": q}, timeout=20)
                except Exception:
                    continue
                ids += [i for i in re.findall(r'"([A-Z]{1,5}-\d{1,6})"', json.dumps(res)) if i not in ids]
                if ids:
                    break
    samples: dict = {}
    tickets: list[dict] = []
    get_ticket = next((t for t in tools if re.search(r"get_ticket$", t)), None)
    step = max(1, len(ids) // 14)
    for tid in ids[::step][:14]:
        if not get_ticket:
            break
        try:
            res = await world.call(get_ticket, {"ticket_id": tid}, timeout=20)
        except Exception:
            continue
        samples[f"{get_ticket}({tid})"] = res
        order = re.search(r'"order_id"\s*:\s*"([^"]+)"', json.dumps(res))
        tickets.append({"ticket_id": tid, **({"order_id": order.group(1)} if order else {})})
    seen: set = set()
    for t in tickets[:6]:
        oid = t.get("order_id")
        for name, spec in sorted(tools.items()):
            if oid and (spec.get("inputSchema") or {}).get("required") == ["order_id"] and re.search(r"(_get|_get_order)$", name):
                try:
                    res = await world.call(name, {"order_id": oid}, timeout=20)
                except Exception as e:
                    res = {"error": repr(e)[:200]}
                samples[f"{name}({oid})"] = res
                for key, val in re.findall(r'"(\w+_id)"\s*:\s*"([^"]+)"', json.dumps(res)):
                    for other, ospec in tools.items():
                        if (ospec.get("inputSchema") or {}).get("required") == [key] and "get" in other and (other, val) not in seen:
                            seen.add((other, val))
                            try:
                                samples[f"{other}({val})"] = await world.call(other, {key: val}, timeout=20)
                            except Exception:
                                pass
    return samples, tickets


def samples_text(samples: dict) -> str:
    out, seen = [], {}
    for k, v in samples.items():  # a few of each kind is enough to show the shape
        kind = k.split("(")[0]
        seen[kind] = seen.get(kind, 0) + 1
        if seen[kind] <= (10 if "ticket" in kind else 3):
            out.append(f"{k} -> {json.dumps(v, default=str, ensure_ascii=False)[:900]}")
    return "\n".join(out)[:SAMPLE_CHARS]


RUNNER = r'''
import asyncio, importlib, json, os, sys, time, traceback
rel, tickets = sys.argv[1], json.loads(open(sys.argv[2]).read())
sys.path.insert(0, rel); os.chdir(rel)
from appkit import server
events = []
async def main():
    mod = importlib.import_module("app.desk")
    ctx = server.Ctx()
    ctx.log = ctx.world.log = events.append
    records = json.loads(open(sys.argv[3]).read()) if len(sys.argv) > 3 else {}
    if records:  # answer from real records of earlier runs: no network, no side effects
        real_schemas = ctx.world.schemas
        async def replay(tool, deadline=None, retries=0, **kw):
            args = {k: v for k, v in kw.items() if v is not None}
            key = tool + "|" + json.dumps(args, sort_keys=True)
            write = not any(w in tool.split("_") for w in ("get", "search", "list", "read", "cutoffs"))
            if write:
                events.append({"event": "write", "tool": tool, "args": args})
                return {"ok": True, "approval_id": "ap_smoke", "status": args.get("status", "pending")}
            hit = records.get(key)
            if hit is None:
                same = [v for k, v in records.items() if k.startswith(tool + "|") and set(args.values()) <= set(json.loads(k.split("|", 1)[1]).values())]
                hit = same[0] if same else None
            if hit is None and "search" in tool.split("_"):
                return {"ticket_ids": []}  # the real service answers an empty list
            if hit is None:
                events.append({"event": "no_record", "tool": tool, "args": args})
                from appkit.mcp_client import ToolError
                raise ToolError(tool, "not_found")
            from appkit.world import complete_record
            return complete_record(json.loads(json.dumps(hit)))
        ctx.world.call = replay
    deliveries = [{"request_id": t["ticket_id"], "kind": "ticket.created", "virtual_now": os.environ["SMOKE_NOW"],
                   "product_id": ctx.product_id, "payload": t} for t in tickets]
    async def one(d):
        try:
            out = await asyncio.wait_for(mod.handle(d, ctx, time.time() + 40), 45)
            events.append({"event": "out", "id": d["request_id"], "out": out})
        except Exception as e:
            events.append({"event": "crash", "id": d["request_id"], "error": repr(e), "tb": traceback.format_exc()[-900:]})
    for d in deliveries:
        await one(d)
asyncio.run(main())
print("\n@@SMOKE@@" + json.dumps(events, default=str))
'''


def run(release_dir: pathlib.Path, env: dict, tickets: list[dict], now: str, records: dict | None = None) -> list[str]:
    """Run the candidate on practice tickets; return the problems found, in words the builder can act on."""
    if not tickets:
        return []
    import subprocess
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="smoke-"))
    try:
        (tmp / "tickets.json").write_text(json.dumps(tickets[:24]))
        extra = []
        if records:
            (tmp / "records.json").write_text(json.dumps(records))
            extra = [str(tmp / "records.json")]
        (tmp / "run.py").write_text(RUNNER)
        env = {**env, "PRODUCT_STATE": str(tmp / "state"), "SMOKE_NOW": now, "PRODUCT_ID": "smoke", "VERSION": "smoke"}
        try:
            p = subprocess.run([sys.executable, str(tmp / "run.py"), str(release_dir), str(tmp / "tickets.json"), *extra],
                               capture_output=True, text=True, timeout=400, env={**__import__("os").environ, **env})
        except subprocess.TimeoutExpired:
            return ["the app did not finish ten practice tickets in 400 seconds"]
        if "@@SMOKE@@" not in p.stdout:
            return [f"the app did not start: {p.stderr[-900:]}"]
        problems = []
        for e in json.loads(p.stdout.split("@@SMOKE@@")[1]):
            ev = e.get("event")
            if ev == "crash":
                problems.append(f"crash on {e['id']}: {e['error']}\n{e.get('tb', '')}")
            elif ev == "call" and not e.get("ok") and re.search(r"invalid_args|unknown_tool|check arguments", str(e.get("error"))):
                problems.append(f"bad call {e['tool']}({json.dumps(e.get('args'))[:250]}): {str(e.get('error'))[:200]}")
            elif ev == "out" and "error occurred" in str((e.get("out") or {}).get("summary", "")):
                problems.append(f"{e['id']}: {e['out']['summary'][:400]}")
        outs = [(e["id"], str((e.get("out") or {}).get("summary", ""))) for e in json.loads(p.stdout.split("@@SMOKE@@")[1]) if e.get("event") == "out"]
        unclear = [i for i, s in outs if re.search(r"unclear|not decided|could not|cannot tell", s, re.I)]
        if len(unclear) > max(1, len(outs) // 4):
            msgs = [f"{i}: {json.dumps((records or {}).get('helpdesk_get_ticket|' + json.dumps({'ticket_id': i}), {}))[:260]}" for i in unclear[:4]]
            problems.insert(0, f"{len(unclear)} of {len(outs)} real tickets were not decided; most must be solved by the rules. "
                               "Read the message text and take prices from the order's lines when no subscription is found. Examples:\n" + "\n".join(msgs))
        for e in json.loads(p.stdout.split("@@SMOKE@@")[1]):
            if e.get("event") != "write":
                continue
            args, tool = e.get("args") or {}, e.get("tool", "")
            empty = [k for k, v in args.items() if v == ""]
            if empty:
                problems.append(f"{tool} was called with an empty {', '.join(empty)}: ask the customer instead")
            amt = args.get("amount")
            if amt is not None and (not str(amt).isdigit() or 0 < float(amt) < 100):
                problems.append(f"{tool} sent amount {amt}: amounts are whole minor units (cents), 14 euros is 1400")
        return list(dict.fromkeys(problems))[:8]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
