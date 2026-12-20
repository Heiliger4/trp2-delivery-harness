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


def blocking(found: list[str]) -> list[str]:
    """Practice-test problems that stop a reused app: crashes, wrong amounts, and calls sent with wrong values."""
    return [p for p in found if p.startswith(("crash", "the app", "bad call")) or "amount" in p or "empty" in p]
