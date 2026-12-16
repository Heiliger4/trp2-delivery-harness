"""Safe triage: no rule engine. Every case goes to a person; no money ever moves."""


def decide(facts: dict, policy: dict) -> dict:
    return {"outcome": "hand_to_person", "rules": [], "status": "with_person", "actions": [], "approval_amount": None, "amounts": {}}
