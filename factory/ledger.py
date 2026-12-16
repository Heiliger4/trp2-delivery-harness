"""The ledger: one line per stage run (product, stage, harness, model, tokens, cost, time, outcome, commit)."""
from __future__ import annotations

import json
import time
import uuid

from .config import RECORDS

LEDGER = RECORDS / "ledger" / "ledger.jsonl"


def record(**e) -> dict:
    e = {"stage_run_id": "sr_" + uuid.uuid4().hex[:10], "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **e}
    e.setdefault("tokens_in", 0)
    e.setdefault("tokens_out", 0)
    e.setdefault("cost_usd", 0.0)
    with LEDGER.open("a") as f:
        f.write(json.dumps(e, default=str) + "\n")
    return e


class Stage:
    """with Stage(product, stage, harness, model, run_id) as s: ...; s.commit = sha; s.outcome = 'pass'"""

    def __init__(self, product_id: str, stage: str, harness: str, model: str, run_id: str, order_id: str, **extra):
        self.id = "sr_" + uuid.uuid4().hex[:10]
        self.f = dict(stage_run_id=self.id, product_id=product_id, stage=stage, harness=harness, model=model, run_id=run_id,
                      order_id=order_id, **extra)
        self.outcome = "ok"
        self.commit = None
        self.tokens_in = 0
        self.tokens_out = 0
        self.cost = 0.0
        self.notes = ""

    def __enter__(self):
        self.t0 = time.time()
        return self

    def __exit__(self, et, ev, tb):
        if et is not None:
            self.outcome = f"error: {ev!r}"[:300]
        self.entry = record(**self.f, seconds=round(time.time() - self.t0, 3), outcome=self.outcome, commit=self.commit,
                            tokens_in=self.tokens_in, tokens_out=self.tokens_out, cost_usd=round(self.cost, 6), notes=self.notes)
        return False


def read_all() -> list[dict]:
    if not LEDGER.exists():
        return []
    return [json.loads(l) for l in LEDGER.read_text().splitlines() if l.strip()]
