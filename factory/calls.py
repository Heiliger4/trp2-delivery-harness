"""Checks on what a release actually sends to the services, not only on what it decides. The app handles tickets
recorded in earlier runs (no network, no side effects); every write call is then held against the tool's own schema,
and the outcome of subscription changes must depend on the time when the mold has a packing cutoff."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile

from . import smoke
from .config import RECORDS

SUBSCRIPTION = ("skip", "pause", "cancel", "swap")


def latest_schemas() -> dict:
    files = sorted((RECORDS / "runs").glob("*-tools.json"), key=lambda p: p.stat().st_mtime)
    for f in reversed(files):
        tools = json.loads(f.read_text())
        if any(t.startswith("subscription_") for t in tools):
            return tools
    return {}


def events_for(release_dir: pathlib.Path, tickets: list, records: dict, now: str) -> list[dict]:
    with tempfile.TemporaryDirectory() as d:
        t = pathlib.Path(d)
        (t / "tickets.json").write_text(json.dumps(tickets))
        (t / "records.json").write_text(json.dumps(records))
        (t / "run.py").write_text(smoke.RUNNER)
        env = {**os.environ, "WORLD_MCP_URL": "http://127.0.0.1:9/mcp", "APP_TOKEN": "x", "INBOUND_URL": "",
               "INBOUND_SECRET": "", "MOLD_PATH": str(pathlib.Path(release_dir).resolve() / "mold.json"),
               "PRODUCT_STATE": str(t / "state"), "SMOKE_NOW": now, "PRODUCT_ID": "calls", "VERSION": "calls"}
        p = subprocess.run([sys.executable, str(t / "run.py"), str(pathlib.Path(release_dir).resolve()),
                            str(t / "tickets.json"), str(t / "records.json")], capture_output=True, text=True, timeout=200, env=env)
        if "@@SMOKE@@" not in p.stdout:
            return [{"event": "crash", "id": "start", "error": p.stderr[-300:]}]
        return json.loads(p.stdout.split("@@SMOKE@@")[1])


def bad_calls(events: list[dict], schemas: dict, tickets: list) -> list[str]:
    orders = {str(t.get("order_id")) for t in tickets if t.get("order_id")}
    problems = []
    for e in events:
        if e.get("event") != "write":
            continue
        tool, args = e["tool"], e.get("args") or {}
        required = ((schemas.get(tool) or {}).get("inputSchema") or {}).get("required", [])
        for name in required:
            if args.get(name) in (None, ""):
                problems.append(f"{tool}: required {name} is empty")
        for name, value in args.items():
            if name.endswith("_id") and name != "order_id" and str(value) in orders:
                problems.append(f"{tool}: {name} was given an order id")
    return sorted(set(problems))


def check(release_dir: pathlib.Path, product_id: str, mold: dict) -> list[str]:
    records = smoke.recorded(product_id)
    if not records:
        return ["no recorded tickets to try the service calls on"]
    tickets = smoke.from_records(records)[1]
    early = events_for(release_dir, tickets, records, "2026-03-07T07:00:00Z")
    problems = [f"crash on {e['id']}" for e in early if e.get("event") == "crash"]
    problems += bad_calls(early, latest_schemas(), tickets)
    if any("cutoff" in str(r.get("text", "")).lower() for r in mold.get("rules", [])):
        late = events_for(release_dir, tickets, records, "2026-03-20T23:00:00Z")
        outcomes = lambda ev: {e["id"]: str((e.get("out") or {}).get("summary", "")) for e in ev if e.get("event") == "out"}
        a, b = outcomes(early), outcomes(late)
        subs = [i for i, s in a.items() if any(f"subscription_{w}" in s for w in SUBSCRIPTION)]
        if subs and all(a[i] == b.get(i) for i in subs):
            problems.append(f"packing cutoff never applied: {len(subs)} subscription tickets are decided the same before and after it")
    return problems
