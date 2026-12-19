"""Planted-bug test for model-built products. Each mutant changes one thing in the released decide.py; the holdout
checks should then fail. Usage: python -m factory.mutate_built <product_id> <version>"""
from __future__ import annotations

import ast
import json
import shutil
import sys
import tempfile
import time
import pathlib

from . import examiner
from .config import CHECKS, RECORDS, TEMPLATES, VAR

SWAP = {ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}


def sites(tree):
    """(node number, description) for every place a single fault can be planted."""
    for i, n in enumerate(ast.walk(tree)):
        if isinstance(n, ast.Compare) and type(n.ops[0]) in SWAP:
            yield i, f"line {n.lineno}: comparison {type(n.ops[0]).__name__} -> {SWAP[type(n.ops[0])].__name__}"
        elif isinstance(n, ast.Constant) and n.value in ("solved", "pending"):
            yield i, f"line {n.lineno}: status {n.value!r} flipped"
        elif isinstance(n, ast.If):
            yield i, f"line {n.lineno}: condition negated"


def mutate(source: str, target: int) -> str:
    tree = ast.parse(source)
    for i, n in enumerate(ast.walk(tree)):
        if i != target:
            continue
        if isinstance(n, ast.Compare):
            n.ops[0] = SWAP[type(n.ops[0])]()
        elif isinstance(n, ast.Constant):
            n.value = "pending" if n.value == "solved" else "solved"
        elif isinstance(n, ast.If):
            n.test = ast.UnaryOp(op=ast.Not(), operand=n.test)
    return ast.unparse(ast.fix_missing_locations(tree))


def main(product_id: str, version: str):
    rel = VAR / "releases" / product_id / version
    source = (rel / "app" / "decide.py").read_text()
    base = examiner.run_checks(rel, product_id, 1)
    passing = {r["id"] for r in base["results"] if r["pass"]}
    detail = []
    for target, what in list(sites(ast.parse(source)))[:40]:
        with tempfile.TemporaryDirectory() as d:
            copy = pathlib.Path(d) / "r"
            shutil.copytree(rel, copy, ignore=shutil.ignore_patterns("__pycache__"))
            (copy / "app" / "decide.py").write_text(mutate(source, target))
            res = examiner.run_checks(copy, product_id, 1)
        # caught: a check that passed on the released code now fails (or the code no longer runs)
        by = sorted(passing - {r["id"] for r in res.get("results", []) if r["pass"]})
        detail.append({"what": what, "applied": True, "caught": bool(by), "by": by[:3]})
    out = {"product_id": product_id, "version": version, "applied": len(detail), "caught": sum(x["caught"] for x in detail),
           "checks_passing_before": len(passing), "checks_total": len(base["results"]), "detail": detail,
           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "note": "run after the shift, on the released code"}
    with (RECORDS / "gate" / "mutation.jsonl").open("a") as f:
        f.write(json.dumps(out) + "\n")
    print(product_id, version, "caught", out["caught"], "of", out["applied"], "| checks passing before:", len(passing), "of", len(base["results"]))
    print("missed:", [x["what"] for x in detail if not x["caught"]][:8])


if __name__ == "__main__":
    main(*sys.argv[1:3])
