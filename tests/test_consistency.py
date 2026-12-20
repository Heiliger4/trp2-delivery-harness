import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from factory.consistency import blocking, check

mold = {"policy": {"refund_approval_threshold_eur": 20},
        "rules": [{"id": "R6", "text": "Refunds of €20.00 or more require approval."}],
        "decisions": [{"decision": "Apply the €300.00 approval threshold."}],
        "changes": [{"text": "Refunds for missing items over €20 need approval (none below €300 before)."}]}
found = check(mold)
assert any("€300" in p for p in found), found
assert any("over €20" in p for p in found), found
assert check({"policy": {"refund_approval_threshold_eur": 20},
              "rules": [{"id": "R6", "text": "Refunds over €20 require approval."}]}) == []
assert blocking(["subscription_swap was called with an empty meal: ask the customer instead"])
assert not blocking(["LR-1: an error occurred"])
print("consistency tests passed")
for p in check(json.loads(pathlib.Path("products/larkspur-pantry-generic-desk/mold.json").read_text())):
    print("  Larkspur mold:", p[:170])
