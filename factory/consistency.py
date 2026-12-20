"""Cross-checks the text of a mold against its numbers, so an old approval limit or a changed boundary
("over 20" rewritten as "20 or more") is seen before a release instead of by a grader."""
from __future__ import annotations

import re

MONEY = re.compile(r"(?:€|\bEUR ?)\s?(\d+(?:\.\d{1,2})?)")
HISTORY = re.compile(r"\b(before|previously|used to|was|below .* before)\b", re.I)


def _amounts(text: str) -> set[float]:
    return {float(x) for x in MONEY.findall(text)}


def _limits(mold: dict) -> set[float]:
    return {float(v) for k, v in (mold.get("policy") or {}).items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and ("approval" in k or "max_" in k)}


def check(mold: dict) -> list[str]:
    problems: list[str] = []
    limits = _limits(mold)
    texts = [(str(r.get("id")), str(r.get("text", ""))) for r in mold.get("rules", [])]
    texts += [(f"decision {i + 1}", str(d.get("decision", ""))) for i, d in enumerate(mold.get("decisions", []))]
    for where, text in texts:
        if text.startswith("Superseded"):
            continue
        for sentence in re.split(r"(?<=[.;])\s+(?=[A-Z])", text):
            if "approv" not in sentence.lower() or HISTORY.search(sentence):
                continue
            stale = _amounts(sentence) - limits
            if limits and stale:
                problems.append(f"{where} names {', '.join(f'€{a:g}' for a in sorted(stale))}, "
                                f"which is not a current limit in the policy: {sentence[:120]}")
    for change in mold.get("changes", []):
        for amount in re.findall(r"\bover (?:€|EUR ?)\s?(\d+(?:\.\d{1,2})?)", str(change.get("text", "")), re.I):
            for where, text in texts:
                if re.search(rf"(?:€|EUR ?)\s?{re.escape(amount)}(?:\.00)? or more", text, re.I):
                    problems.append(f"the change says over €{amount}, but {where} says €{amount} or more")
    return list(dict.fromkeys(problems))


def supersede(mold: dict) -> None:
    """After a change order, mark earlier decisions that still name an old approval limit, so no reader takes them
    as current. The text is kept."""
    limits = _limits(mold)
    for d in mold.get("decisions", []):
        text = str(d.get("decision", ""))
        if "approv" in text.lower() and limits and _amounts(text) - limits and not text.startswith("Superseded"):
            d["decision"] = "Superseded by a change order: " + text


def missing_boundaries(spec: dict, mold: dict) -> list[str]:
    """Required checks: for each approval threshold, cases just below, exactly at and above it."""
    amounts = [float(v) for c in spec.get("decision_cases", []) for k, v in (c.get("facts") or {}).items()
               if "amount" in k and re.fullmatch(r"\d+(\.\d+)?", str(v))]
    problems = []
    for name, limit in (mold.get("policy") or {}).items():
        if "approval" not in name or "without" in name or isinstance(limit, bool) or not isinstance(limit, (int, float)) or limit <= 0:
            continue
        want = {"just below": any(limit - 1 <= a < limit for a in amounts), "exactly at": limit in amounts,
                "above": any(a > limit for a in amounts)}
        absent = [k for k, ok in want.items() if not ok]
        if absent:
            problems.append(f"no check {', '.join(absent)} {name} = {limit:g}")
    return problems


def undocumented(mold: dict) -> list[str]:
    """Every rule names its source, every policy setting has a source or is a default with a reason, and every
    decision says why."""
    problems = []
    for r in mold.get("rules", []):
        if not r.get("source"):
            problems.append(f"rule {r.get('id')} has no source")
        elif r.get("default") and not r.get("reason"):
            problems.append(f"rule {r.get('id')} is a default with no reason")
    sources = mold.get("param_sources", {})
    for name in mold.get("policy", {}):
        entry = sources.get(name)
        if name != "version" and not (isinstance(entry, dict) and entry.get("source")):
            problems.append(f"setting {name} has no source")
        elif name != "version" and entry.get("default") and not entry.get("reason"):
            problems.append(f"setting {name} is a default with no reason")
    problems += [f"decision {i + 1} has no reason" for i, d in enumerate(mold.get("decisions", [])) if not d.get("reason")]
    return problems


def uncovered_rules(spec: dict, mold: dict) -> list[str]:
    """Required checks: every rule of the mold is named by at least one check."""
    covered = {r for key in ("decision_cases", "reader_cases") for c in spec.get(key, []) for r in c.get("rules", [])}
    return [f"no check for rule {r.get('id')}" for r in mold.get("rules", []) if r.get("id") not in covered]


def blocking(found: list[str]) -> list[str]:
    """Practice-test problems that stop a reused app: crashes, wrong amounts, and calls sent with wrong values."""
    return [p for p in found if p.startswith(("crash", "the app", "bad call")) or "amount" in p or "empty" in p]
