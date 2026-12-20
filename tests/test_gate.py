import json, pathlib, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from factory import examiner
from factory.consistency import check, missing_boundaries, supersede
from factory.orders import Orders

root = pathlib.Path(__file__).resolve().parent.parent
o = Orders.__new__(Orders)
tmp = pathlib.Path(tempfile.mkdtemp())
(tmp / "app").mkdir()
# 1. required checks absent: blocked
assert o.gate_checks(tmp, "generic_desk", "no-such-product", {})["ok"] is False
# 2. a holding version that could move money: blocked; the real holding template: passes
(tmp / "app" / "desk.py").write_text('call("payments_refund")')
assert o.gate_checks(tmp, "safe_triage", "x", {})["ok"] is False
assert o.gate_checks(root / "templates" / "safe_triage", "safe_triage", "x", {})["ok"] is True
# 3. boundary cases around a threshold
mold = {"policy": {"refund_approval_threshold_eur": 20}}
assert missing_boundaries({"decision_cases": [{"facts": {"refund_amount_eur": 450}}]}, mold)
assert not missing_boundaries({"decision_cases": [{"facts": {"refund_amount_eur": a}} for a in ("19.99", "20", "20.01")]}, mold)
# 4. an old decision is marked superseded, and no longer counts as a conflict
m = {**mold, "decisions": [{"decision": "Apply the €300 approval threshold."}]}
assert check(m)
supersede(m)
assert m["decisions"][0]["decision"].startswith("Superseded") and not check(m)
# 5. a rule without a check, and a setting without a source
from factory.consistency import uncovered_rules, undocumented
assert uncovered_rules({"decision_cases": [{"rules": ["R1"]}]}, {"rules": [{"id": "R1"}, {"id": "R2"}]}) == ["no check for rule R2"]
assert undocumented({"policy": {"limit": 1}}) == ["setting limit has no source"]
print("gate tests passed")
p = root / "checks" / "larkspur-pantry-generic-desk" / "cases.json"
lm = json.loads((root / "products" / "larkspur-pantry-generic-desk" / "mold.json").read_text())
print("Larkspur checks:", missing_boundaries(json.loads(p.read_text()), lm))
