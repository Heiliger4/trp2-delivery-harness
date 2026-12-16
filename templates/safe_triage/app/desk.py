"""Safe triage, the harness's last resort when no built app passed its gate safely.
Each customer case gets an internal note and goes to a person; nothing moves money. Scheduled jobs and events are
acknowledged. Every write carries an idempotency key built from the case, so repeats change nothing."""
from __future__ import annotations

import time

from appkit.util import g, sha

STATUS_TOOLS = ("helpdesk_set_status", "tickets_set_status", "set_status")
NOTE_TOOLS = ("helpdesk_note", "tickets_note", "add_note")


async def _first(ctx, names, deadline, **kw):
    await ctx.world.schemas()
    for n in names:
        if ctx.world.has(n):
            try:
                return await ctx.world.call(n, deadline=deadline, **kw)
            except Exception as e:
                ctx.log({"event": "triage_call_failed", "tool": n, "error": repr(e)})
                return None
    return None


async def handle(d: dict, ctx, deadline: float) -> dict:
    payload = d.get("payload") or {}
    kind = str(d.get("kind", ""))
    case = str(g(payload, "ticket_id", "case_id", "id", "request_id", default="") or d.get("request_id"))
    if kind.startswith("schedule."):
        return {"status": "handled", "summary": f"Scheduled job {kind} acknowledged; no automatic action in safe triage."}
    if not ctx.store.claim("triaged", case, {"at": time.time()}):
        return {"status": "handled", "summary": f"Case {case} was already passed to a person; nothing changed."}
    await _first(ctx, NOTE_TOOLS, deadline, ticket_id=case, text="Passed to a person by the delivery harness (safe triage).",
                 idempotency_key=f"{case}:triage:note")
    await _first(ctx, STATUS_TOOLS, deadline, ticket_id=case, status="with_person", idempotency_key=f"{case}:triage:status")
    return {"status": "handled", "summary": f"Case {case} passed to a person; no money moved."}


async def on_event(ev: dict, ctx) -> dict:
    ctx.store.put("event", sha(ev), ev)
    return {"note": "recorded"}
