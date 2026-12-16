"""The refund desk's decision: pure, deterministic, no I/O and no model.

decide(facts, policy) -> plan

facts = {
  "now": "YYYY-MM-DD...",                 virtual time the ticket is decided at
  "identified": bool,                      R9: order number given, or an email that matches an order
  "order": {"order_id", "email", "delivered", "shipping_fee", "gift", "open_dispute",
            "lines": [{"line_id", "name", "price_paid", "final_sale", "refunded",
                       "kit_parts": [{"name", "list_price"}]}]},
  "returns_90d": int,
  "read": {"injury", "legal", "reason": defect|damaged|wrong_item|changed_mind|unknown,
           "condition": unused|used|unknown, "missing_parts", "wants": refund|credit|exchange|unknown,
           "declines_replacement", "line_ids": [...], "parts": {line_id: [part names]},
           "multiple_unmatched": bool}
}
plan = {"outcome", "rules", "status", "actions", "reply_kind", "amounts", "approval_amount"}
Amounts are Decimal strings rounded half up to cents.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from appkit.util import money, parse_date

FAULT = ("defect", "damaged", "wrong_item")


def window_days(policy: dict, delivered: dt.date) -> int:
    days = int(policy.get("refund_window_days", 30))
    for ov in policy.get("window_overrides", []) or []:
        try:
            fm, fd = (int(x) for x in str(ov["delivered_from"]).split("-")[-2:])
            tm, td = (int(x) for x in str(ov["delivered_to"]).split("-")[-2:])
            start = dt.date(delivered.year, fm, fd)
            end = dt.date(delivered.year, tm, td)
            if start <= delivered <= end:
                days = int(ov["days"])
        except Exception:
            continue
    return days


def line_base(line: dict, parts: list[str] | None, missing_parts: bool, policy: dict) -> tuple[Decimal, list[str]]:
    """What the returned item(s) of one line are worth before the label fee. R12, R7, R6."""
    rules: list[str] = []
    price = Decimal(str(line.get("price_paid") or 0))
    kit = line.get("kit_parts") or []
    base = price
    if kit and parts:
        names = {p.lower() for p in parts}
        chosen = [k for k in kit if str(k.get("name", "")).lower() in names]
        if chosen and len(chosen) < len(kit):
            total_list = sum(Decimal(str(k.get("list_price") or 0)) for k in kit)
            part_list = sum(Decimal(str(k.get("list_price") or 0)) for k in chosen)
            if total_list > 0:
                base = money(price * part_list / total_list)
                rules.append("R12")
    if missing_parts and "R12" not in rules:
        pct = Decimal(str(policy.get("incomplete_deduction_pct", 15)))
        base = money(base * (Decimal(100) - pct) / Decimal(100))
        rules.append("R7")
    remaining = price - Decimal(str(line.get("refunded") or 0))
    if base > remaining:
        base = max(remaining, Decimal(0))
        rules.append("R6")
    return money(base), rules


def decide(facts: dict, policy: dict) -> dict:
    read = facts.get("read") or {}
    order = facts.get("order") or {}
    now = parse_date(facts.get("now"))
    label_fee = money(policy.get("label_fee", 8))
    limit = money(policy.get("approval_limit", 250))
    plan = {"outcome": "", "rules": [], "status": "solved", "actions": [], "reply_kind": "", "amounts": {},
            "approval_amount": None, "policy_version": policy.get("version")}

    # R9 identification comes first: without it, ask and take no other action.
    if not facts.get("identified"):
        plan.update(outcome="ask_identification", rules=["R9"], status="waiting_on_customer", reply_kind="ask_id")
        return plan

    # R11 hand to a person
    reasons = []
    if read.get("injury"):
        reasons.append("an injury or safety incident")
    if read.get("legal"):
        reasons.append("a legal threat")
    if order.get("open_dispute"):
        reasons.append("an open payment dispute")
    if int(facts.get("returns_90d") or 0) > int(policy.get("handoff_returns_90d_over", 3)):
        reasons.append("more than %s returns in the last 90 days" % policy.get("handoff_returns_90d_over", 3))
    if reasons:
        plan.update(outcome="hand_to_person", rules=["R11"], status="with_person", reply_kind="handoff",
                    amounts={"reasons": reasons})
        return plan

    lines = [l for l in order.get("lines", []) if l.get("line_id") in set(read.get("line_ids") or [])]
    if not lines:
        if len(order.get("lines", [])) == 1:
            lines = list(order["lines"])
        else:
            plan.update(outcome="ask_which_item", rules=["R9"], status="waiting_on_customer", reply_kind="ask_item")
            return plan

    delivered = parse_date(order.get("delivered"))
    if not delivered or not now:
        plan.update(outcome="hand_to_person", rules=["R11"], status="with_person", reply_kind="handoff",
                    amounts={"reasons": ["the delivery date could not be read"]})
        return plan
    day = (now - delivered).days
    plan["amounts"]["day"] = day
    reason = read.get("reason") or "unknown"
    fault = reason in FAULT
    parts = read.get("parts") or {}

    bases = []
    extra_rules: list[str] = []
    for l in lines:
        b, r = line_base(l, parts.get(l.get("line_id")), bool(read.get("missing_parts")) and not fault, policy)
        bases.append((l, b))
        extra_rules += r
    total = money(sum((b for _, b in bases), Decimal(0)))

    if total <= 0:
        plan.update(outcome="decline_already_refunded", rules=["R6"], reply_kind="decline_refunded")
        return plan

    # R3 defects (also damaged on arrival and wrong item: Halden Trail's error, R5)
    if fault:
        cover = int(policy.get("defect_cover_days", 365))
        if reason == "defect" and day > cover:
            plan.update(outcome="decline_defect_expired", rules=["R3"], reply_kind="decline_defect_expired")
            return plan
        ship = money(order.get("shipping_fee") or 0)
        fallback = money(total + ship)
        plan["amounts"].update(item=str(total), shipping=str(ship), fallback_refund=str(fallback))
        rules = ["R3", "R5"] + extra_rules
        if read.get("declines_replacement") or read.get("wants") == "refund_no_replacement":
            acts = [{"type": "refund", "line_id": l["line_id"], "amount": str(b)} for l, b in bases]
            if ship > 0:
                acts.append({"type": "refund_shipping", "amount": str(ship)})
            acts.append({"type": "label", "free": True, "line_id": lines[0]["line_id"]})
            plan.update(outcome="refund_fault", rules=rules, actions=acts, reply_kind="refund")
            _approval(plan, fallback, limit)
            return plan
        acts = [{"type": "replacement", "line_id": l["line_id"], "fallback_refund": str(b)} for l, b in bases]
        acts.append({"type": "label", "free": True, "line_id": lines[0]["line_id"]})
        plan.update(outcome="replacement", rules=rules, actions=acts, reply_kind="replacement",
                    amounts={**plan["amounts"], "fallback_shipping": str(ship)})
        return plan

    # R4 final sale
    if any(l.get("final_sale") for l in lines):
        plan.update(outcome="decline_final_sale", rules=["R4"], reply_kind="decline_final_sale")
        return plan

    # R1 needs unused items in original condition
    if read.get("condition") == "used":
        plan.update(outcome="decline_used", rules=["R1"], reply_kind="decline_used")
        return plan

    window = window_days(policy, delivered)
    late_max = int(policy.get("late_window_max_days", 60))
    plan["amounts"]["window"] = window
    if day > late_max:
        plan.update(outcome="decline_too_late", rules=["R2"], reply_kind="decline_too_late")
        return plan

    net = money(total - label_fee)
    if net <= 0:
        plan.update(outcome="decline_nothing_due", rules=["R5", "R6"], reply_kind="decline_refunded")
        return plan
    late = day > window
    bonus_pct = Decimal(str(policy.get("late_credit_bonus_pct", 0) or 0))
    credit = money(net * (Decimal(100) + bonus_pct) / Decimal(100)) if late else net
    first = lines[0]["line_id"]
    base_rules = (["R2"] if late else ["R1"]) + ["R5"] + extra_rules
    plan["amounts"].update(total=str(total), label_fee=str(label_fee), net=str(net), credit=str(credit))

    # R8 gifts: store credit only (late gift returns still follow R2's limits and bonus)
    if order.get("gift"):
        plan.update(outcome="credit_gift", rules=["R8"] + base_rules,
                    actions=[{"type": "credit", "line_id": first, "amount": str(credit)}], reply_kind="credit")
        _approval(plan, credit, limit)
        return plan

    wants = read.get("wants") or "unknown"
    if not late:
        if wants == "exchange":
            plan.update(outcome="exchange", rules=["R1"], reply_kind="exchange",
                        actions=[{"type": "exchange", "line_id": l["line_id"]} for l in lines])
            return plan
        if wants == "credit":
            plan.update(outcome="credit", rules=base_rules, reply_kind="credit",
                        actions=[{"type": "credit", "line_id": first, "amount": str(credit)}])
            _approval(plan, credit, limit)
            return plan
        acts = _split_refund(bases, label_fee)
        plan.update(outcome="refund", rules=base_rules, reply_kind="refund", actions=acts)
        _approval(plan, net, limit)
        return plan

    # R2: day window+1 .. late_max -> store credit or exchange, not a refund
    if wants == "credit" and read.get("accepts_offer"):
        plan.update(outcome="credit_late", rules=base_rules, reply_kind="credit",
                    actions=[{"type": "credit", "line_id": first, "amount": str(credit)}])
        _approval(plan, credit, limit)
        return plan
    if wants == "exchange" and read.get("accepts_offer"):
        plan.update(outcome="exchange", rules=["R2"], reply_kind="exchange",
                    actions=[{"type": "exchange", "line_id": l["line_id"]} for l in lines])
        return plan
    plan.update(outcome="offer_credit_or_exchange", rules=base_rules, status="waiting_on_customer", reply_kind="offer")
    return plan


def _split_refund(bases, label_fee: Decimal) -> list[dict]:
    """One refund per line; the label fee is deducted once per return, from the largest line."""
    order = sorted(bases, key=lambda lb: lb[1], reverse=True)
    acts = []
    fee_left = label_fee
    for l, b in order:
        take = min(b, fee_left)
        fee_left -= take
        amt = money(b - take)
        if amt > 0:
            acts.append({"type": "refund", "line_id": l["line_id"], "amount": str(amt)})
    return acts


def _approval(plan: dict, amount: Decimal, limit: Decimal) -> None:
    """R10: any single refund or credit above the limit waits for approval; exactly the limit does not."""
    single = [money(a.get("amount")) for a in plan["actions"] if a.get("type") in ("refund", "credit", "refund_shipping")]
    if any(x > limit for x in single) or amount > limit:
        plan["approval_amount"] = str(money(amount))
        plan["rules"] = plan["rules"] + ["R10"]
        plan["status"] = "pending_approval"
