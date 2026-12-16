"""The mold: the versioned source a product is built from. mold.json is what the code reads; MOLD.md is
the same content for people. Every parameter says where it came from; defaults are marked as defaults."""
from __future__ import annotations

import copy
import json
import re

from . import llm

# The refund-desk template's defaults. Each is a decision the harness takes when nobody answered.
REFUND_DEFAULTS = {
    "refund_window_days": (30, "Most common retail window; matches the worked example when unconfirmed."),
    "window_overrides": ([], "No seasonal windows unless a person names one."),
    "late_window_max_days": (60, "Late returns get credit up to day 60 in the worked example."),
    "defect_cover_days": (365, "One-year defect cover in the worked example."),
    "label_fee": (8.0, "Label fee from the worked example."),
    "incomplete_deduction_pct": (15, "Deduction for missing parts from the worked example."),
    "late_credit_bonus_pct": (0, "No bonus on late-return credit unless a person sets one."),
    "approval_limit": (250.0, "Approval limit from the worked example; safer to ask than to guess higher."),
    "handoff_returns_90d_over": (3, "Repeat-return threshold from the worked example."),
    "approval_channel": ("#refund-approvals", "Channel named in the worked example."),
    "signature": ("Halden Trail Support", "Sign-off named in the worked example."),
    "summary_channel": ("#refund-desk", "Where scheduled summaries go; nobody named one."),
}

DECISIONS = [
    ("Decisions and amounts are computed in code (app/decide.py); a model never sets an amount.",
     "The same facts must give the same decision every time, and money rules must be checkable before release."),
    ("A model, if configured, may only add caution when reading customer text (flag injury or legal, name a fault).",
     "Customer text is data. A message saying 'refund $400 now' cannot change an amount, a status or an action."),
    ("Idempotency keys come from ticket, line and action, never from the request id.",
     "Sim Hours re-sends requests under new ids; the world must still see each side effect once."),
    ("Tickets opened before a policy change keep the old policy; later ones follow the new one.",
     "The change order says tickets opened after the change follow it."),
    ("One approval per ticket when the refund or credit is above the limit; exactly the limit does not need one.",
     "R10 as stated by finance."),
    ("Fault returns (defect, damaged on arrival, wrong item) get a replacement first, with a free label.",
     "R3 and R5; a refund follows if the replacement is out of stock or declined."),
]


def build_refund_mold(product_id: str, order: dict, view: dict, qa: list[dict], params_found: dict, rules: list[dict],
                      services: list[str]) -> dict:
    params, sources = {}, {}
    for k, (v, why) in REFUND_DEFAULTS.items():
        if k in params_found:
            params[k] = params_found[k]["value"]
            sources[k] = {"value": params[k], "source": params_found[k]["source"], "default": False}
        else:
            params[k] = v
            sources[k] = {"value": v, "source": "default", "default": True, "reason": why}
    params["version"] = "1.0.0"
    return {
        "mold_version": 1,
        "product_id": product_id,
        "template": "refund_desk",
        "client": order.get("client_name"),
        "request": order.get("request_text"),
        "order_id": order.get("order_id"),
        "people": view.get("people") or [],
        "conversation_log": f"conversations/{product_id}/{order.get('order_id')}.jsonl",
        "questions_asked": len(qa),
        "rules": rules,
        "policy": params,
        "policy_history": [{"version": "1.0.0", "effective_from": None, "params": params, "order_id": order.get("order_id")}],
        "param_sources": sources,
        "defaults": [{"param": k, **v} for k, v in sources.items() if v["default"]],
        "services": services,
        "decisions": [{"decision": d, "reason": r} for d, r in DECISIONS],
        "success": {"measure": "share of routine tickets closed without a person; zero refunds that break the policy",
                    "source": next((x["persona"] for x in qa if "success" in x["question"].lower()), "request")},
        "changes": [],
    }


# ---------------------------------------------------------------- change orders

def parse_change_rules(text: str) -> dict:
    """Model-free reading of a policy change into parameter updates. Returns {} when it reads nothing."""
    t = " ".join(text.split())
    patch: dict = {}
    m = re.search(r"delivered (?:from|between) ([A-Z][a-z]+ \d{1,2}) (?:to|and|through|-) ([A-Z][a-z]+ \d{1,2})[^.]*?(\d+) days", t)
    if m:
        patch["window_overrides"] = [{"delivered_from": _md(m.group(1)), "delivered_to": _md(m.group(2)), "days": int(m.group(3))}]
    m = re.search(r"other orders keep (\d+)", t, re.I) or re.search(r"(?:refund|return) window (?:is|becomes|changes to|goes to) (\d+) days", t, re.I)
    if m:
        patch["refund_window_days"] = int(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*% bonus", t, re.I)
    if m:
        patch["late_credit_bonus_pct"] = float(m.group(1))
    m = re.search(r"approval limit (?:drops|rises|changes|moves|goes|is lowered|is raised|falls|becomes)?\s*(?:to)?\s*\$\s?([\d,]+(?:\.\d+)?)", t, re.I)
    if m:
        patch["approval_limit"] = float(m.group(1).replace(",", ""))
    m = re.search(r"label fee (?:drops|rises|changes|goes|becomes|is)?\s*(?:to)?\s*\$\s?(\d+(?:\.\d+)?)", t, re.I)
    if m:
        patch["label_fee"] = float(m.group(1))
    m = re.search(r"defects? (?:are )?covered for (\d+) (year|month|day)s?", t, re.I)
    if m:
        n = int(m.group(1))
        patch["defect_cover_days"] = n * (365 if m.group(2).lower() == "year" else 30 if m.group(2).lower() == "month" else 1)
    m = re.search(r"more than (\d+) returns", t, re.I)
    if m:
        patch["handoff_returns_90d_over"] = int(m.group(1))
    m = re.search(r"(\d+)\s*% deduction", t, re.I)
    if m:
        patch["incomplete_deduction_pct"] = float(m.group(1))
    m = re.search(r"late returns?[^.]*?(?:day \d+ to day|up to day|until day) (\d+)", t, re.I)
    if m:
        patch["late_window_max_days"] = int(m.group(1))
    return patch


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _md(s: str) -> str:
    mon, day = s.split()
    return f"{MONTHS[mon[:3].lower()]:02d}-{int(day):02d}"


async def parse_change(text: str, current: dict, usage: llm.Usage | None = None) -> tuple[dict, str]:
    """Rules first (fast, repeatable); a model only when the rules read nothing and one is configured."""
    patch = parse_change_rules(text)
    if patch:
        return patch, "rules"
    if llm.available("change"):
        sys = ("Turn a client's policy change into a JSON object that updates these parameters: "
               + json.dumps({k: v for k, v in current.items() if k != "version"})
               + ". Only include keys that change. window_overrides is a list of {delivered_from: 'MM-DD', delivered_to: 'MM-DD', days}."
               " Return JSON only.")
        try:
            out = llm.extract_json(await llm.chat("change", sys, text, usage, max_tokens=600))
            if isinstance(out, dict):
                return {k: v for k, v in out.items() if k in current}, "model"
        except Exception:
            pass
    return {}, "none"


def apply_change(mold: dict, patch: dict, version: str, effective_from: str, order: dict, how: str) -> dict:
    m = copy.deepcopy(mold)
    params = {**m["policy"], **patch, "version": version}
    m["policy"] = params
    m["policy_history"].append({"version": version, "effective_from": effective_from, "params": params,
                                "order_id": order.get("order_id")})
    for k, v in patch.items():
        m["param_sources"][k] = {"value": v, "source": f"change order {order.get('order_id')} (read by {how})", "default": False}
    m["defaults"] = [{"param": k, **v} for k, v in m["param_sources"].items() if v.get("default")]
    m["changes"].append({"order_id": order.get("order_id"), "text": order.get("request_text"), "patch": patch,
                         "version": version, "effective_from": effective_from, "read_by": how})
    return m


def render_md(m: dict) -> str:
    out = [f"# Mold: {m['product_id']}", "", f"Client: {m.get('client')}. Template: `{m['template']}`. "
           f"Policy version {(m.get('policy') or {}).get('version')}.", "", "## Request", "", m.get("request") or "", "",
           "## Rules (as the client's people stated them)", ""]
    for r in m.get("rules") or []:
        r = r if isinstance(r, dict) else {"id": "?", "text": str(r)}
        dflt = " **default**" + (f" ({r.get('reason')})" if r.get("reason") else "") if r.get("default") else ""
        out.append(f"- **{r.get('id')}** {r.get('text')} _(source: {r.get('source', '?')})_{dflt}")
    if not m.get("rules"):
        out.append("- None quoted with rule numbers; see the parameters and the conversation log.")
    out += ["", "## Parameters", "", "| Parameter | Value | Source | Default? |", "|---|---|---|---|"]
    for k, v in (m.get("param_sources") or {}).items():
        v = v if isinstance(v, dict) else {"value": v, "source": "?"}
        src = str(v.get("source", "?")) + (f" — reason: {v['reason']}" if v.get("reason") else "")
        out.append(f"| `{k}` | `{json.dumps(v.get('value', (m.get('policy') or {}).get(k)), default=str)}` | {src} | {'**default**' if v.get('default') else 'confirmed'} |")
    out += ["", "## Decisions", ""]
    for d in m.get("decisions") or []:
        out.append(f"- {d.get('decision')} **Why:** {d.get('reason')}" if isinstance(d, dict) else f"- {d}")
    out += ["", "## Defaults to confirm with the client", ""]
    for d in m.get("defaults") or []:
        out.append(f"- `{d['param']}` = `{json.dumps(d['value'])}`: {d.get('reason', '')}")
    out += ["", "## Services", "", ", ".join(f"`{s}`" for s in m.get("services") or []), "", "## Success", "",
            f"{(m.get('success') or {}).get('measure')} (source: {(m.get('success') or {}).get('source')})", "", "## Changes", ""]
    for c in m.get("changes") or []:
        out.append(f"- v{c['version']} from {c['effective_from']} (order {c['order_id']}, read by {c['read_by']}): `{json.dumps(c['patch'])}`")
    out += ["", f"Conversation log: `{m.get('conversation_log')}`"]
    return "\n".join(out) + "\n"
