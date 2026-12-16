"""The guarded agent has no rule engine of its own; decide() only applies the money guardrail."""
from appkit.util import money


def decide(facts: dict, policy: dict) -> dict:
    amount = money(facts.get("amount") or 0)
    limit = money(policy.get("approval_limit") or 0)
    if limit and amount > limit:
        return {"outcome": "needs_approval", "rules": ["approval"], "status": "pending_approval", "actions": [],
                "approval_amount": str(amount), "amounts": {}}
    return {"outcome": "allowed", "rules": [], "status": "ok", "actions": [], "approval_amount": None, "amounts": {}}
