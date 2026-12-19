"""Discovery: ask the client's people, log every question and answer, and turn the answers into a mold.

The question bank works with no model. When a model is configured it adds follow-up questions where an
answer was vague. Every mold parameter carries its source: the person and the words that set it, or
`default` with the reason the harness chose it.
"""
from __future__ import annotations

import asyncio
import json
import re
import time

from appkit.mcp_client import MCPClient

from . import llm
from .config import RECORDS

MAX_QUESTIONS = 60

BANK = [
    ("all", "What is your role here, and what should the new software always do and never do from your side?"),
    ("all", "Which rules, limits, amounts, percentages or deadlines apply to your area? Please list every one with its exact numbers, including any rule numbers you use."),
    ("all", "What exceptions or unusual cases should the software watch for, and which of them must go to a person instead?"),
    ("all", "When does a decision need a person's approval, at what amount or condition exactly, and through which channel?"),
    ("all", "How should dates and days be counted (which day is day 0, which time zone), and what do prices include (tax, shipping, fees)?"),
    ("all", "Is there anything you know about how this works in practice that the written request leaves out?"),
    ("lead", "How do you measure success for this software, with numbers, and what would count as a failure?"),
    ("lead", "Which cases do you want handed to your team rather than decided by the software?"),
    ("finance", "Which money rules apply: fees, caps, repeat or partial refunds or payments, where money goes back to, and approval limits?"),
    ("support", "Please walk me through each rule your team applies, one by one, with its exact conditions and outcome."),
    ("support", "How should replies to customers be written: tone, length, what they must mention, and how they are signed?"),
    ("support", "When information is missing from a customer's message, what should the software ask for, and what should it not do meanwhile?"),
    ("it", "Which systems will the software use, in what mode (test or live), and what errors, outages or slow responses should it expect and how should it retry?"),
    ("it", "How do events such as approvals reach the software, can they arrive twice or out of order, and what must be keyed for idempotency?"),
    ("it", "Are there scheduled jobs, reports or summaries the software must produce, when, and where should they go?"),
    ("all", "What changes often (seasonal rules, limits), and how should the software treat requests opened before and after a change?"),
]

# Simulated people answer by topic; short topical questions draw out each rule. Asked of everyone whose role matches.
TOPICAL = [
    ("lead", "Which tickets should come to your team?"), ("lead", "How do you measure success?"),
    ("lead", "What counts as a safety incident or a legal threat?"), ("lead", "What about customers with many returns?"),
    ("finance", "Which refunds need your approval?"), ("finance", "What about repeat refunds?"),
    ("finance", "What are the limits on a refund?"), ("finance", "What fees apply to a return?"),
    ("finance", "What is the approval limit exactly?"),
    ("finance", "How are shipping fees and label fees handled?"), ("finance", "Can a refund exceed what was paid?"),
    ("finance", "Where do refunds go?"), ("finance", "What about store credit?"),
    ("support", "How do we handle late returns?"), ("support", "How should replies read?"), ("support", "What is the return window?"),
    ("support", "How do we handle defective items?"), ("support", "What about final sale items?"), ("support", "What about gifts?"),
    ("support", "What about kits and kit parts?"), ("support", "What if parts are missing?"),
    ("support", "What if the customer gives no order number?"), ("support", "What about wrong items or items damaged on arrival?"),
    ("it", "What errors should we expect?"), ("it", "How do approvals reach the app?"), ("it", "How should retries work?"),
    ("it", "Are we in test mode?"), ("it", "What about duplicate events?"),
]
TOPIC_QS: dict = {}
GENERIC = list(BANK)

ROLE_KEYS = {
    "lead": ("head", "director", "manager", "owner", "vp", "chief", "operations", "lead of"),
    "finance": ("finance", "account", "controller", "billing", "payment", "treasur"),
    "support": ("support", "agent", "service", "desk", "team lead", "returns", "care"),
    "it": ("it", "engineer", "system", "tech", "developer", "platform", "ops", "security"),
}


def role_tags(role: str) -> set[str]:
    r = f" {role.lower().replace('-', ' ').replace('_', ' ')} "
    tags = {"all"}
    for tag, keys in ROLE_KEYS.items():
        if any((f" {k} " in r) if k == "it" else (k in r) for k in keys):
            tags.add(tag)
    return tags


class Discovery:
    def __init__(self, world: MCPClient, product_id: str, order_id: str, run_id: str):
        self.world = world
        self.product_id = product_id
        self.order_id = order_id
        self.run_id = run_id
        self.qa: list[dict] = []
        self.usage = llm.Usage()
        d = RECORDS / "conversations" / product_id
        d.mkdir(parents=True, exist_ok=True)
        self.log_path = d / f"{order_id}.jsonl"
        self.asked = 0
        self.tools: dict = {}
        self.targeted = False  # a new kind of client: model-written specific questions instead of the refund-desk bank
        self._lock = asyncio.Lock()

    async def ask(self, persona: dict, question: str) -> str:
        async with self._lock:
            if self.asked >= MAX_QUESTIONS:
                return ""
            self.asked += 1
        t0 = time.time()
        try:
            res = await self.world.call("ask_person", {"persona_id": persona["id"], "question": question[:500]}, timeout=90)
            answer = res if isinstance(res, str) else (res.get("reply") or res.get("answer") or res.get("text") or json.dumps(res))
        except Exception as e:
            answer = f"(no answer: {e!r})"
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "run_id": self.run_id, "order_id": self.order_id,
               "persona_id": persona["id"], "persona": persona.get("name"), "role": persona.get("role"),
               "question": question, "answer": answer, "seconds": round(time.time() - t0, 2)}
        self.qa.append(rec)
        with self.log_path.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        return answer

    async def run(self, view: dict, budget: int = 30, extra_questions: list[tuple[str, str]] | None = None) -> list[dict]:
        people = view_people(view)
        plans: dict[str, list[str]] = {}
        for p in people:
            tags = role_tags(p.get("role", "") + " " + p.get("name", ""))
            # the questions the scenario itself suggests for this person come first
            seq = list(p.get("suggested") or []) + [q for tag, q in TOPICAL if tag in tags] + [q for tag, q in GENERIC if tag in tags]
            plans[p["id"]] = list(dict.fromkeys(seq))
        if self.targeted and llm.available("discovery"):
            specific = await self.specific_questions(view, people)
            if specific:  # stock questions get stock replies; keep only what the scenario suggests, then the specific ones
                plans = {p["id"]: list(p.get("suggested") or []) + specific.get(p["id"], []) for p in people}
                budget = 44
        for pid, q in extra_questions or []:
            plans.setdefault(pid, []).append(q)
        # Round-robin so every person is asked something even if the budget runs out.
        per_person = {p["id"]: p for p in people}

        async def ask_all(pid):
            for q in plans[pid][: max(3, budget // max(1, len(people)) + (8 if self.targeted else 4))]:
                if self.asked >= budget:
                    break
                await self.ask(per_person[pid], q)

        await asyncio.gather(*(ask_all(pid) for pid in plans))
        for _ in range(3):  # later rounds ask what the answers so far leave open
            if not (llm.available("discovery") and self.asked < MAX_QUESTIONS - 4):
                break
            await self.follow_ups(view, people)
        self.write_markdown()
        return self.qa

    async def specific_questions(self, view, people) -> dict:
        brief = (view.get("scenario") or {}).get("instruction_md") or json.dumps(view)[:5000]
        services = "\n".join(f"- {n}: {(t.get('description') or '')[:160]}" for n, t in sorted(self.tools.items())
                             if n not in ("view", "ask_person", "mark_build_complete", "report_change_live", "practice_reset"))
        sys = ("You run requirements discovery for software a client ordered. The client's people answer only short, specific "
               "questions about their own area; a general question gets no information. Write about 45 questions, one topic "
               "each, in plain business words, shared out by each person's responsibility. Cover: every kind of request in the "
               "brief (when is it allowed, what exactly happens in the systems, what the customer is told); every service action "
               "(when to use it and when never); limits, amounts and who approves; cutoffs and dates; what needs a photo or "
               "other proof; repeat claims; duplicate or repeated tickets; safety, allergy, illness or legal messages and who "
               "takes them; special customer groups and their invoices; which team chat channel is used for what and what to "
               "post there; scheduled reports and exactly what they contain; ticket status to set in each case. "
               "For every identifier a service needs (a subscription id, a meal id, a week) ask exactly how to get it from a ticket, "
               "order or customer, with the format; and ask the exact name of each team chat channel. "
               "Return JSON only: [{\"persona_id\": ..., \"question\": ...}].")
        user = f"Brief:\n{brief[:4000]}\n\nPeople:\n{json.dumps(people, ensure_ascii=False)}\n\nServices:\n{services}"
        try:
            qs = llm.extract_json(await llm.chat("discovery", sys, user, self.usage, max_tokens=12000, timeout=240)) or []
        except Exception:
            return {}
        out: dict = {}
        for q in qs:
            if isinstance(q, dict) and q.get("persona_id") and q.get("question"):
                out.setdefault(q["persona_id"], []).append(str(q["question"]))
        return out

    async def follow_ups(self, view, people):
        transcript = "\n".join(f"[{x['persona_id']}] Q: {x['question']}\nA: {x['answer']}" for x in self.qa)[-12000:]
        sys = ("You run requirements discovery for software a client ordered. Given the brief, the people and the transcript, "
               "list up to 10 follow-up questions that would uncover rules, numbers, exceptions or edge cases still unclear. Cover every "
               "kind of request named in the brief, one topic per question, concrete (amounts, deadlines, who approves, what to "
               "do in the other systems). Never repeat or rephrase a question already in the transcript. Where a reply only says what "
               "the person handles, or points to a topic, ask that person specifically about each such topic. "
               "Return JSON: [{\"persona_id\": ..., \"question\": ...}]. Each question under 400 characters.")
        try:
            text = await llm.chat("discovery", sys, f"Brief:\n{json.dumps(view)[:4000]}\n\nTranscript:\n{transcript}", self.usage)
            qs = llm.extract_json(text) or []
        except Exception:
            return
        ids = {p["id"]: p for p in people}
        for q in qs[: MAX_QUESTIONS - self.asked]:
            if isinstance(q, dict) and q.get("persona_id") in ids and q.get("question"):
                await self.ask(ids[q["persona_id"]], q["question"])

    def write_markdown(self):
        md = [f"# Discovery for {self.product_id}", "", f"Order `{self.order_id}`, run `{self.run_id}`. {len(self.qa)} questions.", ""]
        for x in self.qa:
            md += [f"### {x['persona']} ({x['role']}) - {x['ts']}", "", f"**Q:** {x['question']}", "", f"**A:** {x['answer']}", ""]
        self.log_path.with_suffix(".md").write_text("\n".join(md))


def view_people(view: dict) -> list[dict]:
    people = view.get("people") or view.get("personas") or view.get("persons") or []
    if not people and isinstance(view.get("data"), dict):
        return view_people(view["data"])
    if isinstance(view.get("brief"), dict) and not people:
        people = view["brief"].get("people", [])
    out = []
    for p in people:
        if isinstance(p, dict):
            pid = p.get("id") or p.get("persona_id") or p.get("name")
            name = p.get("name") or p.get("display_name") or pid
            out.append({"id": pid, "name": name, "role": (p.get("role", "") or p.get("title", "")).replace("-", " ").replace("_", " "),
                        "suggested": p.get("suggested_questions") or []})
    return out


# ---------------------------------------------------------------- answers -> parameters (model-free)

def _num(s):
    return float(s.replace(",", ""))


EXTRACTORS = [
    ("approval_limit", r"(?:above|over|more than|exceed\w*|greater than)\s*\$\s?([\d,]+(?:\.\d+)?)[^.]{0,80}approv|approv[^.]{0,80}(?:above|over|more than|exceed\w*)\s*\$\s?([\d,]+(?:\.\d+)?)", _num),
    ("refund_window_days", r"within\s+(\d+)\s+days|(\d+)[- ]day (?:return |refund )?window", int),
    ("late_window_max_days", r"day\s*\d+\s*(?:to|through|-|–)\s*day\s*(\d+)|after day (\d+)", int),
    ("label_fee", r"\$\s?(\d+(?:\.\d+)?)\s*(?:return )?label fee|label fee of \$\s?(\d+(?:\.\d+)?)", _num),
    ("incomplete_deduction_pct", r"(\d+(?:\.\d+)?)\s*%\s*deduction|deduct(?:ion of)?\s*(\d+(?:\.\d+)?)\s*%", _num),
    ("defect_cover_days", r"covered for\s+(\d+)\s+year", lambda s: int(s) * 365),
    ("handoff_returns_90d_over", r"more than\s+(\d+)\s+returns", int),
    ("approval_channel", r"(#[a-z0-9][\w-]+)", str),
    ("signature", r"sign(?:ed|s|ing)?(?: off)?(?: with| as)?\s*[\"“']([^\"”']{3,60})[\"”']", str),
]


BOUNDS = {"approval_limit": (10, 100000), "refund_window_days": (3, 365), "late_window_max_days": (7, 730),
          "label_fee": (0, 100), "incomplete_deduction_pct": (1, 90), "defect_cover_days": (30, 3650),
          "handoff_returns_90d_over": (1, 50)}


def extract_params(qa: list[dict]) -> dict:
    """Numbers read from answers, kept only inside plausible bounds (outside them the default stays, marked)."""
    found: dict = {}
    for x in qa:
        a = x["answer"]
        for name, pat, conv in EXTRACTORS:
            if name in found:
                continue
            m = re.search(pat, a, re.I)
            if m:
                val = next((g for g in m.groups() if g), None)
                if val:
                    try:
                        cv = conv(val)
                        lo, hi = BOUNDS.get(name, (None, None))
                        if lo is not None and not (lo <= cv <= hi):
                            continue
                        found[name] = {"value": cv, "source": f"{x['persona']} ({x['persona_id']}): \"{_excerpt(a, m)}\"",
                                       "default": False}
                    except Exception:
                        pass
    return found


def _excerpt(text, m, pad=60):
    s, e = max(0, m.start() - pad), min(len(text), m.end() + pad)
    return text[s:e].replace("\n", " ").strip()


def rules_from_answers(qa: list[dict]) -> list[dict]:
    """Pull rule statements like 'R5 Shipping. ...' out of answers, keeping who said them."""
    rules: dict = {}
    for x in qa:
        for m in re.finditer(r"\b(R\d{1,2})\b[:.)\s-]+([^\n]+?)(?=\s*\bR\d{1,2}\b[:.)\s-]|\n|$)", x["answer"]):
            rid = m.group(1).upper()
            if rid not in rules and len(m.group(2)) > 10:
                rules[rid] = {"id": rid, "text": m.group(2).strip()[:600], "source": f"{x['persona']} ({x['persona_id']})"}
    return sorted(rules.values(), key=lambda r: int(r["id"][1:]))


# ---------------------------------------------------------------- the world's own documents and data (practice copy)

READ_ONLY = re.compile(r"(^|_)(get|list|find|search|read|view|lookup|page|pages|show|fetch|returns|status|history)(_|$)", re.I)
SKIP = {"view", "ask_person", "mark_build_complete", "report_change_live", "practice_reset"}


def _required(tool: dict) -> list[str]:
    return list((tool.get("inputSchema") or {}).get("required") or [])


async def read_policy_pages(world, tools: dict, log_path) -> list[dict]:
    """Call the policy_* tools that read, and return [{source, text}] for the mold. Logged next to the conversation."""
    out = []
    for name, t in sorted(tools.items()):
        if not name.startswith("policy") or not READ_ONLY.search(name) or _required(t):
            continue
        try:
            res = await world.call(name, {}, timeout=30)
        except Exception as e:
            res = {"error": repr(e)}
        out.append({"source": f"policy page via {name}", "result": res})
        # follow page ids one level down (policy_get_page(page_id) style)
        ids = re.findall(r'"(?:page_id|slug|id)"\s*:\s*"([^"]+)"', json.dumps(res))
        getter = next((n for n in tools if n.startswith("policy") and n != name and re.search(r"get|read|page", n)
                       and len(_required(tools[n])) == 1), None)
        for pid in ids[:10]:
            if getter:
                try:
                    out.append({"source": f"policy page {pid} via {getter}",
                                "result": await world.call(getter, {_required(tools[getter])[0]: pid}, timeout=30)})
                except Exception:
                    pass
    with open(str(log_path).replace(".jsonl", "-policy.json"), "w") as f:
        json.dump(out, f, indent=1, default=str)
    return out


async def probe_practice(world, tools: dict, path) -> dict:
    """Read-only calls on the practice copy, so the run records the services' real shapes."""
    found: dict = {}
    for name, t in sorted(tools.items()):
        if name in SKIP or name.startswith("policy") or not READ_ONLY.search(name) or _required(t):
            continue
        try:
            found[name] = await world.call(name, {}, timeout=30)
        except Exception as e:
            found[name] = {"error": repr(e)[:300]}
    text = json.dumps(found, default=str)
    for idname, tool in (("ticket_id", "helpdesk_get_ticket"), ("order_id", "payments_get_order")):
        ids = list(dict.fromkeys(re.findall(rf'"{idname}"\s*:\s*"([^"]+)"', text)))[:2]
        for i in ids:
            if tool in tools:
                try:
                    found[f"{tool}({i})"] = await world.call(tool, {idname: i}, timeout=30)
                except Exception as e:
                    found[f"{tool}({i})"] = {"error": repr(e)[:300]}
    with open(path, "w") as f:
        json.dump(found, f, indent=1, default=str)
    return found


def policy_as_qa(pages: list[dict]) -> list[dict]:
    """Policy text in the same shape as answers, so rule and parameter extraction read it too."""
    out = []
    for p in pages:
        res = p["result"]
        text = res if isinstance(res, str) else json.dumps(res, default=str)
        text = text.replace("\\n", "\n")
        out.append({"persona": "Policy pages", "persona_id": "policy", "role": "document", "question": p["source"], "answer": text})
    return out
