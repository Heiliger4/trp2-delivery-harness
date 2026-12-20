"""A model of another family than the one that wrote the refund desk and its checks reads the policy and every check,
and says which expected results it disagrees with. Recorded as it answers; a person still has to judge."""
import json, pathlib, sys, time
import asyncio
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from factory import llm

def parsed(text):
    try:
        return llm.extract_json(text)
    except ValueError:
        return {"unparsed_reply": text}


async def main():
    spec = json.loads((ROOT / "checks/refund_desk/cases.json").read_text())
    mold = json.loads((ROOT / "products/halden-trail-refund-desk/mold.json").read_text())
    system = ("You audit test cases written by someone else. Given a client's rules and policy settings, say for each case "
              "whether its expected result follows from them. Reply as JSON: {\"reviewed\": n, \"disagree\": [{\"id\":.., \"why\":..}], "
              "\"missing\": [rules or boundaries with no case]}. Valid JSON only. At most 8 disagreements and 8 missing, each under 20 words, no double quotes inside strings.")
    user = json.dumps({"rules": mold["rules"], "policy_v1": spec["policy_v1"], "policy_v2": spec["policy_v2"],
                       "cases": spec["decision_cases"]}, separators=(",", ":"))
    usage = llm.Usage()
    text = await llm.chat("examine", system, user, usage, max_tokens=6000)
    out = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "model": llm.ROUTES["examine"],
           "cases_sent": len(spec["decision_cases"]), "cost_usd_estimate": round(usage.cost, 4), "answer": parsed(text)}
    (ROOT / "gate" / "independent-review.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1)[:2500])

asyncio.run(main())
