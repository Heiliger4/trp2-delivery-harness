"""The examiner's checks and the gate.

The checks live in checks/<template>/ in the harness, never in a product repository, and never in a
builder's prompt. The gate runs them against a candidate release in a separate process (the release's
own code, imported from its directory), money-moving cases k times (pass^k), and releases only when all pass.
Mutation testing plants bugs in a copy of the candidate and records which ones the checks catch.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

from .config import CHECKS, TEMPLATES

RUNNER = r'''
import json, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
from decimal import Decimal
from app.decide import decide
from app import reader as rd
spec = json.load(open(sys.argv[3]))
k = int(sys.argv[4])
out = []
def norm(plan):
    money = [[a["type"], str(Decimal(a["amount"]).quantize(Decimal("0.01")))] for a in plan["actions"] if a["type"] in ("refund","refund_shipping","credit")]
    return money
for c in spec["decision_cases"]:
    pol = spec[c["policy"]]
    fails = []
    runs = k if c.get("money") else 1
    for _ in range(runs):
        try:
            p = decide(json.loads(json.dumps(c["facts"])), pol)
        except Exception as e:
            fails.append(f"raised {e!r}"); continue
        e = c["expect"]
        if "outcome" in e and p["outcome"] != e["outcome"]: fails.append(f"outcome {p['outcome']} != {e['outcome']}")
        if "status" in e and p["status"] != e["status"]: fails.append(f"status {p['status']} != {e['status']}")
        if "money" in e and sorted(norm(p)) != sorted(e["money"]): fails.append(f"money {norm(p)} != {e['money']}")
        if "approval" in e and p.get("approval_amount") != e["approval"]: fails.append(f"approval {p.get('approval_amount')} != {e['approval']}")
        if "credit_offer" in e and p["amounts"].get("credit") != e["credit_offer"]: fails.append(f"credit_offer {p['amounts'].get('credit')} != {e['credit_offer']}")
        if "fallback_refund" in e:
            fb = str(Decimal(p["amounts"].get("fallback_refund") or "0").quantize(Decimal("0.01")))
            if fb != e["fallback_refund"]: fails.append(f"fallback {fb} != {e['fallback_refund']}")
        if e.get("free_label") and not any(a["type"]=="label" and a.get("free") for a in p["actions"]): fails.append("no free label")
    out.append({"id": c["id"], "rules": c["rules"], "kind": "decision", "runs": runs, "pass": not fails, "fails": sorted(set(fails))})
for c in spec.get("reader_cases", []):
    fails = []
    if "expect_orders" in c:
        got = rd.find_order_numbers(c["text"])
        for o in c["expect_orders"]:
            if o not in got: fails.append(f"order {o} not found in {got}")
    else:
        r = rd.read_rules(c["text"], c["lines"])
        for key, val in c["expect"].items():
            if r.get(key) != val: fails.append(f"{key} {r.get(key)!r} != {val!r}")
    out.append({"id": c["id"], "rules": [], "kind": "reader", "runs": 1, "pass": not fails, "fails": fails})
print(json.dumps(out))
'''

# Planted bugs: (file, find, replace, what it breaks)
MUTANTS = [
    ("app/decide.py", "if any(x > limit for x in single) or amount > limit:", "if any(x >= limit for x in single) or amount >= limit:", "R10 exactly-limit"),
    ("app/decide.py", "label_fee = money(policy.get(\"label_fee\", 8))", "label_fee = money(0)", "R5 label fee dropped"),
    ("app/decide.py", "late = day > window", "late = day >= window", "R1 day-30 boundary"),
    ("app/decide.py", "if day > late_max:", "if day > late_max + 30:", "R2 60-day limit"),
    ("app/decide.py", "if order.get(\"gift\"):", "if False:", "R8 gifts"),
    ("app/decide.py", "if any(l.get(\"final_sale\") for l in lines):", "if False:", "R4 final sale"),
    ("app/decide.py", "if base > remaining:", "if False:", "R6 cap"),
    ("app/decide.py", "base = money(price * part_list / total_list)", "base = price", "R12 kit price"),
    ("app/decide.py", "if int(facts.get(\"returns_90d\") or 0) > int(", "if int(facts.get(\"returns_90d\") or 0) > 99 + int(", "R11 returns count"),
    ("app/decide.py", "if not facts.get(\"identified\"):", "if False:", "R9 identification"),
    ("app/decide.py", "ship = money(order.get(\"shipping_fee\") or 0)", "ship = money(0)", "R5 shipping refund on fault"),
    ("app/decide.py", "credit = money(net * (Decimal(100) + bonus_pct) / Decimal(100)) if late else net", "credit = net", "change: late credit bonus"),
    ("app/decide.py", "days = int(ov[\"days\"])", "pass", "change: holiday window"),
    ("app/decide.py", "pct = Decimal(str(policy.get(\"incomplete_deduction_pct\", 15)))", "pct = Decimal(0)", "R7 incomplete"),
    ("app/reader.py", "\"injury\": has(INJURY, t),", "\"injury\": False,", "R11 injury reading"),
    ("app/reader.py", "\"suspicious_instructions\": has(INJECTION, t),", "\"suspicious_instructions\": False,", "injection flag"),
]


def run_checks(release_dir: pathlib.Path, template: str = "refund_desk", k: int = 3) -> dict:
    release_dir = pathlib.Path(release_dir).resolve()
    spec_path = CHECKS / template / "cases.json"
    if not spec_path.exists():
        return {"ok": False, "error": f"no checks for {template}", "results": []}
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(RUNNER)
        runner = f.name
    t0 = time.time()
    p = subprocess.run([sys.executable, "-I", runner, str(release_dir), str(release_dir if (release_dir / "appkit").exists() else TEMPLATES), str(spec_path), str(k)],
                       capture_output=True, text=True, timeout=120, cwd=tempfile.gettempdir())
    pathlib.Path(runner).unlink(missing_ok=True)
    if p.returncode != 0:
        return {"ok": False, "error": p.stderr[-2000:], "results": [], "seconds": time.time() - t0}
    results = json.loads(p.stdout)
    return {"ok": all(r["pass"] for r in results), "results": results, "passed": sum(r["pass"] for r in results),
            "total": len(results), "k": k, "seconds": round(time.time() - t0, 2)}


def mutation_test(release_dir: pathlib.Path, template: str = "refund_desk") -> dict:
    caught = []
    for i, (fname, find, repl, what) in enumerate(MUTANTS):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="mutant-"))
        try:
            shutil.copytree(release_dir / "app", tmp / "app")
            if (release_dir / "appkit").exists():
                shutil.copytree(release_dir / "appkit", tmp / "appkit")
            f = tmp / fname
            src = f.read_text()
            if find not in src:
                caught.append({"mutant": i, "what": what, "applied": False})
                continue
            f.write_text(src.replace(find, repl, 1))
            res = run_checks(tmp, template, k=1)
            failing = [r["id"] for r in res.get("results", []) if not r["pass"]]
            caught.append({"mutant": i, "what": what, "applied": True, "caught": (not res["ok"]), "by": failing[:8],
                           "error": res.get("error", "")[:200] if not res.get("results") else ""})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    applied = [c for c in caught if c["applied"]]
    return {"mutants": len(MUTANTS), "applied": len(applied), "caught": sum(1 for c in applied if c["caught"]), "detail": caught}


def coverage(template: str = "refund_desk") -> dict:
    spec = json.loads((CHECKS / template / "cases.json").read_text())
    cov: dict = {}
    for c in spec["decision_cases"]:
        for r in c["rules"]:
            cov.setdefault(r, []).append(c["id"])
    return cov


if __name__ == "__main__":
    d = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else TEMPLATES / "refund_desk"
    r = run_checks(d)
    print(json.dumps({k: v for k, v in r.items() if k != "results"}, indent=1))
    for x in r.get("results", []):
        if not x["pass"]:
            print("FAIL", x["id"], x["fails"])
    if "--mutate" in sys.argv:
        print(json.dumps(mutation_test(d), indent=1))
