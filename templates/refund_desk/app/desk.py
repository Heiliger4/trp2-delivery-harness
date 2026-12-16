"""The refund desk: gathers facts from the world, asks decide() for a plan, and carries it out exactly once.

Exactly once:
- each decision is stored under the ticket and a hash of what the customer said, so a repeat of the
  same request (same or new request id) returns the stored decision and changes nothing;
- every money call carries an idempotency key built from ticket, line and action;
- approvals are claimed by approval id before they act, so a duplicate approval.decided does nothing.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import time
from decimal import Decimal

from appkit.mcp_client import ToolError
from appkit.util import g, money, parse_date, parse_dt, sha

from . import reader as rd
from .decide import decide

# ------------------------------------------------------------------ normalising the world's shapes


def _cents_keys(d: dict) -> bool:
    return any(("cent" in k.lower() or "minor" in k.lower()) for k in d)


def norm_order(o: dict) -> dict:
    """The world's order (amounts in cents; the shipping fee is the line SHIP) as the policy reads it (dollars)."""
    o = o.get("order", o) if isinstance(o, dict) else {}
    raw_lines = g(o, "lines", "line_items", "items", default=[]) or []
    if isinstance(raw_lines, dict):  # Sim Hours keys lines by line id
        raw_lines = [{"line_id": k, **v} if isinstance(v, dict) else {"line_id": k} for k, v in raw_lines.items()]
    # Sim Hours' payments service states amounts in cents. Set ORDER_AMOUNTS=dollars to read plain dollars.
    import os
    div = 1.0 if os.environ.get("ORDER_AMOUNTS") == "dollars" else 100.0

    def amt(d, *names):
        v = g(d, *names, default=0) or 0
        try:
            return round(float(v) / div, 2)
        except Exception:
            return 0.0

    lines, shipping = [], 0.0
    for i, l in enumerate(raw_lines):
        lid = str(g(l, "line_id", "id", default=i))
        paid = amt(l, "paid", "price_paid", "amount_paid", "paid_cents", "price", "unit_price", "total")
        if lid.upper() == "SHIP" or str(g(l, "sku", default="")).upper() == "SHIP":
            shipping = paid
            continue
        kit = l.get("parts") or l.get("kit_parts") or l.get("kit") or l.get("components") or []
        if isinstance(kit, dict):
            kit = [{"name": k, **v} if isinstance(v, dict) else {"name": k, "list_price": v} for k, v in kit.items()]
        if isinstance(kit, dict):
            kit = [{"name": k, "list_price": v} for k, v in kit.items()]
        refunded = amt(l, "refunded", "amount_refunded", "already_refunded") + amt(l, "credited")
        remaining = g(l, "remaining", default=None)
        if remaining is not None:
            refunded = max(refunded, round(paid - float(remaining) / div, 2))
        lines.append({
            "line_id": lid, "sku": g(l, "sku", default=""),
            "name": g(l, "name", "title", "product", "description", "product_name", default=""),
            "price_paid": paid, "list_price": amt(l, "list_price"),
            "final_sale": bool(g(l, "final_sale", "is_final_sale", default=False)),
            "refunded": refunded,
            "kit_parts": [{"name": g(k, "name", "part", "sku", default=""), "sku": g(k, "sku", default=""),
                           "list_price": amt(k, "list_price", "price")} for k in kit if isinstance(k, dict)],
        })
    if not shipping:
        shipping = amt(o, "shipping_fee", "shipping")
    dispute = g(o, "dispute_open", "open_dispute", "has_open_dispute", "dispute", default=False)
    if isinstance(dispute, dict):
        dispute = str(g(dispute, "status", default="open")).lower() in ("open", "opened", "active", "pending")
    elif isinstance(dispute, str):
        dispute = dispute.lower() in ("open", "true", "yes", "active", "pending")
    cust = g(o, "customer", "customer_id", default="")
    if isinstance(cust, dict):
        cust = g(cust, "id", "customer_id", default="")
    return {
        "order_id": str(g(o, "order_id", "id", "number", default="")),
        "customer": str(cust or ""),
        "email": str(g(o, "email", "customer_email", default="") or "").lower(),
        "delivered": g(o, "delivered_on", "delivered_at", "delivery_date", "delivered", default=None),
        "shipping_fee": shipping, "gift": bool(g(o, "gift", "is_gift", default=False)),
        "open_dispute": bool(dispute), "lines": lines,
    }


def cents(x) -> int:
    return int((money(x) * 100).to_integral_value())


def ticket_text(t: dict) -> str:
    parts = [str(g(t, "subject", "title", default="") or "")]
    body = g(t, "body", "message", "text", "description", "content", default="")
    if body:
        parts.append(str(body))
    msgs = g(t, "messages", "thread", "conversation", "comments", default=[]) or []
    for m in msgs if isinstance(msgs, list) else []:
        if isinstance(m, dict):
            author = str(g(m, "author", "from", "role", "sender", default="customer")).lower()
            if any(s in author for s in ("agent", "support", "staff", "app", "halden")):
                continue
            txt = g(m, "body", "text", "message", "content", default="")
            if txt and str(txt) not in parts:
                parts.append(str(txt))
        elif isinstance(m, str):
            parts.append(m)
    return "\n".join(p for p in parts if p).strip()


# ------------------------------------------------------------------ policy selection


def policy_for(ctx, opened_at) -> dict:
    """Tickets opened after a change follow it; earlier tickets keep the policy they were opened under."""
    hist = ctx.mold.get("policy_history") or [{"effective_from": None, "params": ctx.policy}]
    chosen = hist[0]["params"]
    opened = parse_dt(opened_at)
    for h in hist:
        eff = parse_dt(h.get("effective_from"))
        if eff is None or opened is None or opened >= eff:
            chosen = h["params"]
    return chosen


# ------------------------------------------------------------------ replies

SIGN = "Halden Trail Support"


def usd(x) -> str:
    return f"${money(x):,.2f}"


def reply_text(plan: dict, policy: dict, extra: dict | None = None) -> str:
    k = plan["reply_kind"]
    a = plan.get("amounts", {})
    rules = ", ".join(dict.fromkeys(plan["rules"]))
    sign = policy.get("signature", SIGN)
    extra = extra or {}
    if k == "ask_id":
        body = ("To look into this return we need your order number, or the email address the order was placed with. "
                "Please reply with either one. (Returns policy R9)")
    elif k == "ask_item":
        body = "Which item from the order would you like to return? Please reply with the item name. (Returns policy R9)"
    elif k == "handoff":
        body = "Thank you for letting us know. A member of our team will review this personally and get back to you. (Returns policy R11)"
    elif k == "refund":
        amt = extra.get("refund_total") or sum(Decimal(x["amount"]) for x in plan["actions"] if x["type"] in ("refund", "refund_shipping"))
        fee = "" if "R3" in plan["rules"] else f" This is the item price less the {usd(policy.get('label_fee', 8))} return label fee."
        body = f"We have refunded {usd(amt)} to your original payment method.{fee} (Returns policy {rules})"
    elif k == "credit":
        amt = next((x["amount"] for x in plan["actions"] if x["type"] == "credit"), a.get("credit"))
        body = f"We have issued {usd(amt)} in store credit. (Returns policy {rules})"
    elif k == "exchange":
        body = f"We have set up an exchange for your item. (Returns policy {rules})"
    elif k == "replacement":
        body = f"We're sorry the item wasn't right. We are sending a replacement, and your return label is free. (Returns policy {rules})"
    elif k == "replacement_out_of_stock":
        body = (f"We're sorry the item wasn't right. A replacement is out of stock, so we have refunded {usd(extra.get('refund_total'))} "
                f"to your original payment method, including the original shipping fee. Your return label is free. (Returns policy {rules})")
    elif k == "offer":
        body = (f"Your item was delivered {a.get('day')} days ago, past our {a.get('window')}-day refund window, so we can't refund it, "
                f"but we can offer {usd(a.get('credit'))} in store credit or an exchange. Reply to tell us which you prefer. (Returns policy {rules})")
    elif k == "decline_final_sale":
        body = "We're sorry, this item was sold as final sale and can't be returned unless it is defective. (Returns policy R4)"
    elif k == "decline_too_late":
        body = (f"We're sorry, your item was delivered {a.get('day')} days ago, which is past the {policy.get('late_window_max_days', 60)}-day "
                "limit for returns. (Returns policy R2)")
    elif k == "decline_used":
        body = "We're sorry, we can only accept returns of unused items in their original condition. (Returns policy R1)"
    elif k == "decline_defect_expired":
        body = "We're sorry, defects are covered for one year from delivery and this item is past that. (Returns policy R3)"
    elif k == "decline_refunded":
        body = "This item has already been refunded in full, so there is nothing further to refund. (Returns policy R6)"
    elif k == "approval_rejected":
        body = "We reviewed your return and a member of our team will contact you about it directly. (Returns policy R10)"
    else:
        body = "Thank you for your message. A member of our team will follow up. (Returns policy R11)"
    return f"Hi,\n\n{body}\n\n{sign}"


# ------------------------------------------------------------------ handling a delivery


async def handle(d: dict, ctx, deadline: float) -> dict:
    kind = str(d.get("kind", ""))
    payload = d.get("payload") or {}
    if kind == "ticket.created" or kind.startswith("ticket."):
        return await handle_ticket(d, payload, ctx, deadline)
    if kind in ("approval.decided", "refund.settled"):
        out = await on_event({"type": kind, "data": payload, "timestamp": d.get("virtual_now")}, ctx)
        return {"status": "handled", "summary": json.dumps(out)[:2000]}
    if kind.startswith("schedule."):
        return await handle_schedule(kind, d, ctx, deadline)
    return {"status": "rejected", "summary": f"Unknown delivery kind {kind!r}; nothing was changed."}


async def handle_schedule(kind: str, d: dict, ctx, deadline: float) -> dict:
    """A scheduled job: post a short summary of today's decisions to the team chat."""
    decisions = [v for _, v in ctx.store.items("decision")]
    counts: dict = {}
    for v in decisions:
        counts[v.get("outcome", "?")] = counts.get(v.get("outcome", "?"), 0) + 1
    text = f"Refund desk summary at {d.get('virtual_now')}: " + ", ".join(f"{k}: {n}" for k, n in sorted(counts.items()))
    key = f"{kind}:{str(d.get('virtual_now'))[:13]}"
    if ctx.store.claim("schedule", key, {"text": text}):
        try:
            await ctx.world.call("teamchat_post", deadline=deadline, channel=ctx.policy.get("summary_channel", "#refund-desk"),
                                 text=text[:2000], idempotency_key=f"sched:{key}")
        except Exception as e:
            ctx.log({"event": "schedule_post_failed", "error": repr(e)})
    return {"status": "handled", "summary": text[:2000]}


async def _finish_later(d: dict, payload: dict, ctx, tries: int = 40):
    for i in range(tries):
        await asyncio.sleep(min(5 + 2 * i, 15))
        try:
            res = await handle_ticket(d, payload, ctx, time.time() + 90, background=True)
            if res.get("status") != "deferred" or "help desk is unavailable" not in res.get("summary", ""):
                ctx.log({"event": "finished_later", "request_id": d.get("request_id"), "result": res})
                return
        except Exception as e:
            ctx.log({"event": "finish_later_error", "error": repr(e)})


async def handle_ticket(d: dict, payload: dict, ctx, deadline: float, background: bool = False) -> dict:
    tk = payload.get("ticket") if isinstance(payload.get("ticket"), dict) else payload
    ticket_id = str(g(tk, "ticket_id", "id", default="") or g(payload, "ticket_id", default=""))
    if not ticket_id:
        return {"status": "rejected", "summary": "No ticket id in the delivery; nothing was changed."}
    async with ctx.lock(ticket_id):
        full = dict(tk)
        if not full.get("order_id"):
            full.pop("order_id", None)  # empty when the customer gave none
        try:
            got = await ctx.world.call("helpdesk_get_ticket", deadline=deadline - 20, retries=12, ticket_id=ticket_id)
            if isinstance(got, dict):
                full.update(got.get("ticket", got))
        except Exception as e:
            # Decide nothing without the customer's words: answer deferred now, finish when the help desk is back.
            ctx.log({"event": "get_ticket_failed", "ticket_id": ticket_id, "error": repr(e)})
            if not background:
                asyncio.ensure_future(_finish_later(d, payload, ctx))
            return {"status": "deferred", "summary": f"The help desk is unavailable; ticket {ticket_id} will be decided as soon as it can be read. Nothing changed yet."}
        text = ticket_text(full) or ticket_text(tk)
        merged = g(full, "merged_into", "merged_to", "merged", default=None)
        if merged and str(merged) != ticket_id:
            out = {"status": "handled", "summary": f"Ticket {ticket_id} was merged into {merged}; that ticket carries the case. Nothing changed."}
            ctx.store.put("decision", f"{ticket_id}:{sha(text)}", {"delivery_status": "handled", "summary": out["summary"], "outcome": "merged"})
            return out
        dkey = f"{ticket_id}:{sha(text)}"
        prior = ctx.store.get("decision", dkey)
        if prior:
            return {"status": prior["delivery_status"], "summary": "Same request seen before; same decision, nothing changed. " + prior["summary"]}
        opened = g(full, "created_at", "opened_at", "created", "timestamp", default=None) or d.get("virtual_now")
        policy = policy_for(ctx, opened)
        facts, order = await gather_facts(ticket_id, full, text, d, ctx, deadline)
        plan = decide(facts, policy)
        result = await carry_out(ticket_id, plan, facts, order, policy, ctx, deadline)
        rec = {"ticket_id": ticket_id, "request_id": d.get("request_id"), "outcome": plan["outcome"], "rules": plan["rules"],
               "plan": plan, "facts": facts, "delivery_status": result["status"], "summary": result["summary"],
               "policy_version": policy.get("version"), "served_by": ctx.version}
        ctx.store.put("decision", dkey, rec)
        ctx.store.put("ticket_latest", ticket_id, rec)
        return result


async def gather_facts(ticket_id: str, t: dict, text: str, d: dict, ctx, deadline: float):
    email = str(g(t, "customer_email", "email", "requester_email", "from_email", default="") or "").lower()
    customer = g(t, "customer", "customer_id", default="")
    if isinstance(customer, dict):
        email = email or str(g(customer, "email", default="")).lower()
        customer = g(customer, "id", "customer_id", default="")
    customer = str(customer or "")
    explicit = g(t, "order_id", "order_number", "order", default=None)
    if isinstance(explicit, dict):
        explicit = g(explicit, "order_id", "id", default=None)
    candidates = ([str(explicit)] if explicit else []) + rd.find_order_numbers(text)

    async def returns_of(c):
        return await ctx.world.call("helpdesk_customer_returns", deadline=deadline, customer=c, days=90)
    # the returns history only needs the ticket's customer: fetch it beside the order
    early = asyncio.ensure_future(returns_of(customer)) if customer else None
    order = None
    identified = False
    for oid in candidates:
        try:
            o = await ctx.world.call("payments_get_order", deadline=deadline, order_id=oid)
            if o and not (isinstance(o, dict) and o.get("error")):
                order = norm_order(o)
                if order["lines"]:
                    identified = True
                    break
        except ToolError:
            continue
    # R9: without an order number, an email in the message (or on the ticket) must match an order.
    if not identified:
        emails = [email] if email else []
        emails += [e.lower() for e in __import__("re").findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text) if e.lower() not in emails]
        email = emails[0] if emails else ""
    if not identified and email:
        try:
            found = await ctx.world.call("payments_find_orders", deadline=deadline, query=email)
            lst = found if isinstance(found, list) else g(found, "orders", "order_ids", "results", "items", default=[]) or []
            lst = [{"order_id": x} if isinstance(x, str) else x for x in lst]
            orders = []
            for o in lst:
                no = norm_order(o)
                if not no["lines"] and no["order_id"]:
                    try:
                        no = norm_order(await ctx.world.call("payments_get_order", deadline=deadline, order_id=no["order_id"]))
                    except ToolError:
                        continue
                if no["email"] and email and no["email"] != email:
                    continue
                orders.append(no)
            if orders:
                # the order whose items the customer names; otherwise the most recently delivered
                best = None
                for o in orders:
                    ids, _ = rd.match_lines(text, o["lines"])
                    if ids:
                        best = o
                        break
                order = best or sorted(orders, key=lambda o: str(o.get("delivered") or ""))[-1]
                identified = True
        except ToolError as e:
            ctx.log({"event": "find_orders_failed", "error": repr(e)})
    read = await rd.read(text, order["lines"] if order else [], ctx.reader)
    returns_90d = 0
    cust = customer or (order or {}).get("customer") or email or (order or {}).get("email")
    if identified and cust:
        try:
            r = await (early if (early is not None and cust == customer) else returns_of(cust))
            if isinstance(r, list):
                returns_90d = len(r)
            else:
                cnt = g(r, "count", "total", "returns_count", "n", default=None)
                lst = g(r, "returns", "items", "results", default=None)
                returns_90d = int(cnt) if cnt is not None else (len(lst) if isinstance(lst, list) else 0)
        except Exception as e:
            ctx.log({"event": "returns_lookup_failed", "error": repr(e)})
    elif early is not None:
        early.cancel()
    facts = {"now": d.get("virtual_now"), "identified": identified, "order": order or {}, "returns_90d": returns_90d,
             "read": read, "email": email, "customer": cust, "ticket_customer": customer, "ticket_id": ticket_id}
    return facts, order


async def _safe(ctx, tool, deadline, **kw):
    try:
        return await ctx.world.call(tool, deadline=deadline, **kw)
    except Exception as e:
        ctx.log({"event": "call_failed", "tool": tool, "error": repr(e)})
        return None


async def finish(ticket_id, status, reply, note, ctx, deadline, tag):
    calls = []
    if note:
        calls.append(("helpdesk_note", dict(ticket_id=ticket_id, text=note[:2000], idempotency_key=f"{ticket_id}:note:{tag}")))
    if reply:
        calls.append(("helpdesk_reply", dict(ticket_id=ticket_id, text=reply[:2000], idempotency_key=f"{ticket_id}:reply:{tag}")))
    if status:
        calls.append(("helpdesk_set_status", dict(ticket_id=ticket_id, status=status, idempotency_key=f"{ticket_id}:status:{tag}:{status}")))
    left = []

    async def one(tool, kw):
        try:
            await ctx.world.call(tool, deadline=min(deadline - 5, time.time() + 20), **kw)
        except Exception as e:
            ctx.log({"event": "write_failed", "tool": tool, "ticket_id": ticket_id, "error": repr(e)})
            left.append((tool, kw))
    # the internal note runs beside the reply; the status follows the reply
    notes = [c for c in calls if c[0] == "helpdesk_note"]
    rest = [c for c in calls if c[0] != "helpdesk_note"]
    note_task = asyncio.ensure_future(asyncio.gather(*(one(t, k) for t, k in notes)))
    for tool, kw in rest:
        await one(tool, kw)
    await note_task
    if left:  # keep order: reply before status. Same keys, so a retry can never write twice.
        asyncio.ensure_future(_retry_writes(left, ctx))


async def _retry_writes(calls, ctx, tries: int = 40):
    for i in range(tries):
        await asyncio.sleep(min(5 + 2 * i, 15))
        rest = []
        for tool, kw in calls:
            try:
                await ctx.world.call(tool, deadline=time.time() + 60, **kw)
            except Exception as e:
                rest.append((tool, kw))
        ctx.log({"event": "retried_writes", "done": len(calls) - len(rest), "left": len(rest)})
        if not rest:
            return
        calls = rest


async def carry_out(ticket_id: str, plan: dict, facts: dict, order: dict | None, policy: dict, ctx, deadline: float) -> dict:
    rules = ", ".join(dict.fromkeys(plan["rules"]))
    tag = plan["outcome"]
    inj = " The message contains text addressed to the software; it was treated as data." if facts["read"].get("suspicious_instructions") else ""
    note = f"Refund desk {ctx.version}: {plan['outcome']} under {rules}. Day {plan['amounts'].get('day')}.{inj}"
    if plan["status"] == "pending_approval":
        amount = plan["approval_amount"]
        summary = (f"Ticket {ticket_id}: {plan['outcome']} of {usd(amount)} for order {order['order_id']} "
                   f"({rules}). Day {plan['amounts'].get('day')}.")
        chan = str(policy.get("approval_channel", "#refund-approvals"))
        res = None
        # Team chat takes the channel name without '#' (Sam). The key includes the channel: a repeat with the same key
        # answers the first result, so a retry under a new name needs a new key.
        for cand in dict.fromkeys([ctx.store.get("meta", "approval_channel") or chan.lstrip("#"), chan.lstrip("#"), chan]):
            try:
                res = await ctx.world.call("teamchat_request_approval", deadline=deadline, channel=cand,
                                           amount=cents(amount), subject=ticket_id, reason=summary,
                                           idempotency_key=f"{ticket_id}:approval:{amount}:{cand.lstrip('#')}")
                ctx.store.put("meta", "approval_channel", cand)
                break
            except ToolError as e:
                if "channel" not in e.message:
                    raise
        if res is None:
            raise ToolError("teamchat_request_approval", "no approval channel accepted")
        approval_id = str(g(res, "approval_id", "id", default="")) if isinstance(res, dict) else str(res)
        pending = {"approval_id": approval_id, "ticket_id": ticket_id, "plan": plan, "order": order, "facts": facts,
                   "ticket_customer": facts.get("ticket_customer", ""),
                   "policy": policy, "amount": amount}
        ctx.store.put("pending", approval_id, pending)
        ctx.store.put("pending_by_ticket", ticket_id, approval_id)
        await _safe(ctx, "helpdesk_note", deadline, ticket_id=ticket_id,
                    text=note + f" Waiting for approval {approval_id} of {usd(amount)} in {policy.get('approval_channel')} (R10).",
                    idempotency_key=f"{ticket_id}:note:approval")
        early = ctx.store.get("early_decision", approval_id)
        if early:
            await apply_decision(approval_id, early, ctx, deadline)
        return {"status": "deferred", "summary": f"Waiting for approval {approval_id} of {usd(amount)} (R10). Plan: {plan['outcome']} under {rules}."}
    extra = await execute(ticket_id, plan, order, ctx, deadline, policy, facts.get("ticket_customer", ""))
    if extra.get("deferred"):
        return {"status": "deferred", "summary": extra["summary"]}
    reply = reply_text(plan, policy, extra)
    await finish(ticket_id, extra.get("status", plan["status"]), reply, note, ctx, deadline, tag)
    money_moved = extra.get("moved", [])
    return {"status": "handled",
            "summary": f"{plan['outcome']} under {rules}; status {extra.get('status', plan['status'])}"
                       + (f"; moved {', '.join(money_moved)}" if money_moved else "; no money moved")}


async def execute(ticket_id: str, plan: dict, order: dict, ctx, deadline: float, policy: dict, ticket_customer: str = "") -> dict:
    out: dict = {"moved": []}
    oid = order["order_id"] if order else None
    email = (order or {}).get("email")
    refund_total = Decimal(0)
    for a in plan["actions"]:
        t = a["type"]
        line = a.get("line_id")
        if t == "refund":
            await ctx.world.call("payments_refund", deadline=deadline, order_id=oid, line_id=line, amount=cents(a["amount"]),
                                 reason=f"{plan['outcome']} ({', '.join(plan['rules'])})", idempotency_key=f"{ticket_id}:{line}:refund")
            refund_total += Decimal(a["amount"])
            out["moved"].append(f"refund {usd(a['amount'])} on {line}")
        elif t == "refund_shipping":
            await refund_shipping(ticket_id, oid, a["amount"], ctx, deadline)
            refund_total += Decimal(a["amount"])
            out["moved"].append(f"shipping refund {usd(a['amount'])}")
        elif t == "credit":
            # R8: a gift's credit goes to the recipient, who is the customer on the ticket, not the buyer on the order.
            recipient = (ticket_customer or (order or {}).get("customer") or email) if (order or {}).get("gift") else ((order or {}).get("customer") or ticket_customer or email)
            await ctx.world.call("payments_credit", deadline=deadline, order_id=oid, customer=recipient,
                                 line_id=line, amount=cents(a["amount"]), reason=f"{plan['outcome']} ({', '.join(plan['rules'])})",
                                 idempotency_key=f"{ticket_id}:{line}:credit")
            out["moved"].append(f"credit {usd(a['amount'])}")
        elif t == "exchange":
            sku = next((l.get("sku") for l in (order or {}).get("lines", []) if l["line_id"] == line), "") or line
            await ctx.world.call("payments_exchange", deadline=deadline, order_id=oid, line_id=line, sku=sku,
                                 idempotency_key=f"{ticket_id}:{line}:exchange")
            out["moved"].append(f"exchange on {line}")
        elif t == "label":
            await _safe(ctx, "payments_label", deadline, order_id=oid, line_id=line, free=bool(a.get("free")),
                        idempotency_key=f"{ticket_id}:{line}:label")
        elif t == "replacement":
            try:
                res = await ctx.world.call("payments_replacement", deadline=deadline, order_id=oid, line_id=line,
                                           idempotency_key=f"{ticket_id}:{line}:replacement")
            except ToolError as e:
                if "out_of_stock" not in e.message and "out of stock" not in e.message.lower():
                    raise
                res = {"out_of_stock": True}
            if out_of_stock(res):
                ship = Decimal(plan["amounts"].get("fallback_shipping") or "0")
                amount = money(Decimal(a["fallback_refund"]) + ship)
                acts = [{"type": "refund", "line_id": line, "amount": a["fallback_refund"]}]
                if ship > 0:
                    acts.append({"type": "refund_shipping", "amount": str(ship)})
                sub = {**plan, "outcome": "refund_fault_out_of_stock", "actions": acts, "reply_kind": "replacement_out_of_stock",
                       "status": "solved", "approval_amount": None}
                if amount > money(policy.get("approval_limit", 250)):
                    sub.update(status="pending_approval", approval_amount=str(amount), rules=plan["rules"] + ["R10"])
                    r = await carry_out(ticket_id, sub, {"read": {}, **{}}, order, policy, ctx, deadline)
                    return {"deferred": True, "summary": "Replacement out of stock. " + r["summary"]}
                for s in acts:
                    if s["type"] == "refund":
                        await ctx.world.call("payments_refund", deadline=deadline, order_id=oid, line_id=line, amount=cents(s["amount"]),
                                             reason="replacement out of stock (R3, R5)", idempotency_key=f"{ticket_id}:{line}:refund")
                    else:
                        await refund_shipping(ticket_id, oid, s["amount"], ctx, deadline)
                plan["reply_kind"] = "replacement_out_of_stock"
                plan["outcome"] = "refund_fault_out_of_stock"
                out["refund_total"] = amount
                out["moved"].append(f"refund {usd(amount)} (replacement out of stock)")
            else:
                out["moved"].append(f"replacement on {line}")
    if refund_total and "refund_total" not in out:
        out["refund_total"] = refund_total
    return out


def out_of_stock(res) -> bool:
    if not isinstance(res, dict):
        return "out of stock" in str(res).lower()
    if g(res, "out_of_stock", default=False) is True:
        return True
    if g(res, "in_stock", default=True) is False:
        return True
    st = str(g(res, "status", "result", "error", default="")).lower()
    return "out_of_stock" in st or "out of stock" in st or "unavailable" in st


async def refund_shipping(ticket_id: str, oid: str, amount, ctx, deadline: float):
    """The original shipping fee is the order line SHIP (R5, Halden Trail's error)."""
    await ctx.world.call("payments_refund", deadline=deadline, order_id=oid, line_id="SHIP", amount=cents(amount),
                         reason="original shipping fee refunded (R5)", idempotency_key=f"{ticket_id}:SHIP:refund")


# ------------------------------------------------------------------ webhooks


async def on_event(ev: dict, ctx) -> dict:
    typ = ev.get("type") or ev.get("kind")
    data = ev.get("data") or ev.get("payload") or {}
    deadline = time.time() + 90
    if typ == "approval.decided":
        approval_id = str(g(data, "approval_id", "id", default=""))
        decision = str(g(data, "decision", "status", default="")).lower()
        if not ctx.store.get("pending", approval_id):
            ctx.store.put("early_decision", approval_id, decision)
            return {"note": "approval not known yet; stored"}
        return await apply_decision(approval_id, decision, ctx, deadline)
    if typ == "refund.settled":
        ctx.store.put("settled", str(g(data, "refund_id", "id", default=sha(data))), data)
        return {"note": "recorded"}
    return {"note": f"ignored {typ}"}


async def apply_decision(approval_id: str, decision: str, ctx, deadline: float) -> dict:
    p = ctx.store.get("pending", approval_id)
    if not p:
        return {"note": "unknown approval"}
    if not ctx.store.claim("approval_done", approval_id, {"decision": decision, "at": time.time()}):
        return {"note": "duplicate approval event; nothing changed"}
    tid, plan, order, policy = p["ticket_id"], p["plan"], p["order"], p["policy"]
    try:
        if decision.startswith("approv"):
            plan = {**plan, "status": "solved"}
            extra = await execute(tid, plan, order, ctx, deadline, policy, p.get("ticket_customer", ""))
            await finish(tid, "solved", reply_text(plan, policy, extra),
                         f"Approval {approval_id} approved; carried out {plan['outcome']}.", ctx, deadline, f"approved:{approval_id}")
            res = {"note": "approved and carried out", "moved": extra.get("moved")}
        else:
            plan2 = {**plan, "reply_kind": "approval_rejected"}
            await finish(tid, "with_person", reply_text(plan2, policy),
                         f"Approval {approval_id} was rejected; no money moved. Handed to a person.", ctx, deadline, f"rejected:{approval_id}")
            res = {"note": "rejected; handed to a person"}
    except Exception:
        ctx.store.delete("approval_done", approval_id)  # let a retry of the webhook finish the work
        raise
    p["done"] = decision
    ctx.store.put("pending", approval_id, p)
    return res
