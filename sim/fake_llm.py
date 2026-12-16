"""A stand-in OpenAI-compatible model for testing the generic (model-built) path's plumbing only.
It answers the analyst with a mold, the examiner with the refund-desk cases, and the builder with the
refund-desk code (the first builder answer is deliberately broken to exercise the gate's retry)."""
import json, pathlib, sys
import uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

ROOT = pathlib.Path(__file__).resolve().parent.parent
CALLS = {"implement": 0}


def answer(system: str) -> str:
    if system.startswith("You are the analyst"):
        return json.dumps({"rules": [{"id": "R1", "text": "30-day refunds", "source": "ivy", "default": False}],
                           "policy": json.load(open(ROOT / "checks/refund_desk/cases.json"))["policy_v1"],
                           "param_sources": {"approval_limit": {"value": 250, "source": "tomas", "default": False}},
                           "interface": {"facts": {}, "outcomes": [], "action_types": []}, "decisions": []})
    if system.startswith("You are the examiner"):
        spec = json.load(open(ROOT / "checks/refund_desk/cases.json"))
        spec["policy_mold"] = spec["policy_v1"]
        spec["decision_cases"] = [c for c in spec["decision_cases"] if c["policy"] == "policy_v1"]
        for c in spec["decision_cases"]:
            c["policy"] = "policy_mold"
        return json.dumps({k: spec[k] for k in ("policy_mold", "decision_cases")})
    if system.startswith("You are the builder"):
        CALLS["implement"] += 1
        dec = (ROOT / "templates/refund_desk/app/decide.py").read_text()
        if CALLS["implement"] == 1:
            dec = dec.replace('label_fee = money(policy.get("label_fee", 8))', "label_fee = money(0)")
        desk = (ROOT / "templates/refund_desk/app/desk.py").read_text().replace("from . import reader as rd", "from . import reader as rd  # noqa")
        rd = (ROOT / "templates/refund_desk/app/reader.py").read_text()
        return f"=== FILE: app/decide.py ===\n{dec}\n=== FILE: app/desk.py ===\n{desk}\n=== FILE: app/reader.py ===\n{rd}\n"
    return "[]"


async def chat(req):
    body = await req.json()
    sysmsg = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
    return JSONResponse({"choices": [{"message": {"role": "assistant", "content": answer(sysmsg)}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 500}})

app = Starlette(routes=[Route("/v1/chat/completions", chat, methods=["POST"])])
if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
