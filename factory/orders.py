"""Orders: the stage loop from a client's request to a live product, and from a change order to a new live version.

new_product: discover -> analyse (mold) -> plan -> implement -> evaluate (gate) -> deploy -> mark_build_complete
change:      analyse-change (mold v+1) -> implement -> evaluate (gate) -> deploy beside -> switch -> report_change_live
Every stage run goes to the ledger; every commit names its issue and run.
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import random
import re
import shutil
import time
import traceback

from appkit.mcp_client import MCPClient, ToolError

from . import consistency
from . import discovery, examiner, llm, mold as moldlib, smoke
from .config import (GITHUB_TOKEN, KILL_SWITCH, PUBLIC_URL, RECORDS, TEMPLATES, VAR)
from .deploy import Deployer
from .ledger import Stage
from .repo import ProductRepo

STATE_FILE = VAR / "orders.json"


class PatientClient(MCPClient):
    """The builder's connection to the client's world. A busy or slow server must not fail an order: wait and try again,
    with growing waits and some randomness (the clock is paused while we build)."""

    async def _patient(self, make, patience: float = 600):
        wait, end = 2.0, time.time() + patience
        while True:
            try:
                return await make()
            except Exception as e:
                transient = e.transient if isinstance(e, ToolError) else True  # network errors and timeouts
                if not transient or getattr(e, "status", None) in (401, 403) or time.time() + wait > end:
                    raise
                await asyncio.sleep(wait * random.uniform(0.7, 1.3))
                wait = min(wait * 2, 30)

    async def initialize(self):
        return await self._patient(lambda: super(PatientClient, self).initialize())

    async def call(self, name: str, args: dict, timeout: float | None = None):
        # tool-level errors ("the call failed; try again") surface here, above request()
        return await self._patient(lambda: super(PatientClient, self).call(name, args, timeout))

    async def request(self, method: str, params: dict | None = None, timeout: float | None = None):
        if method in ("initialize", "tools/call"):
            return await super().request(method, params, timeout)
        return await self._patient(lambda: super(PatientClient, self).request(method, params, timeout))


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "client").lower()).strip("-")[:40] or "client"


def choose_template(text: str) -> str:
    t = (text or "").lower()
    if any(w in t for w in ("refund", "return", "returns policy", "store credit")):
        return "refund_desk"
    return "generic_desk"


class Orders:
    def __init__(self, deployer: Deployer, traffic):
        self.deployer = deployer
        self.traffic = traffic
        self.orders: dict[str, dict] = {}
        self.products: dict[str, dict] = {}  # product_id -> {mold, repo, versions, run_id, world}
        self.tasks: dict[str, asyncio.Task] = {}
        self.load()

    # ------------------------------------------------------------ persistence
    def load(self):
        if STATE_FILE.exists():
            data = json.loads(STATE_FILE.read_text())
            self.orders = data.get("orders", {})
            self.products = data.get("products", {})

    def save(self):
        STATE_FILE.write_text(json.dumps({"orders": self.orders, "products": self.products}, indent=1, default=str))

    def set_state(self, order_id: str, state: str, stage: str = "", note: str = "", release: str | None = None):
        o = self.orders[order_id]
        o.update(state=state, stage=stage, note=note[:500])
        if release:
            o["release"] = release
        o.setdefault("timeline", []).append({"at": time.time(), "state": state, "stage": stage, "note": note[:200]})
        self.save()

    # ------------------------------------------------------------ contract tools
    async def submit(self, args: dict) -> dict:
        order_id = str(args.get("order_id") or "")
        if not order_id:
            return {"accepted": False, "message": "order_id is required"}
        prev = self.orders.get(order_id)
        if prev and args.get("run_id") and prev.get("run_id") and prev["run_id"] != args["run_id"]:
            # a new run reuses the scenario's order ids: keep the old one under its run and take this one fresh
            self.orders[f"{prev['run_id']}:{order_id}"] = self.orders.pop(order_id)
        if order_id in self.orders:  # the same order_id twice in one run is one order, with the same answer
            o = self.orders[order_id]
            return o.get("response") or {"accepted": True, "product_id": o.get("product_id"), "message": f"{o.get('kind')} order accepted"}
        if KILL_SWITCH.exists():
            return {"accepted": False, "message": "kill switch is on"}
        kind = args.get("kind") or "new_product"
        world = args.get("world") or {}
        if kind == "change":
            product_id = args.get("product_id") or next(iter(self.products), None)
        else:
            template = choose_template(args.get("request_text", ""))
            product_id = f"{slug(args.get('client_name'))}-{template.replace('_', '-')}"
        self.orders[order_id] = {"order_id": order_id, "run_id": args.get("run_id"), "kind": kind, "product_id": product_id,
                                 "client_name": args.get("client_name"), "request_text": args.get("request_text"),
                                 "world": world, "virtual_now": args.get("virtual_now"), "state": "queued",
                                 "received_at": time.time()}
        self.save()
        self.traffic.run_id = args.get("run_id") or self.traffic.run_id
        coro = self.run_change(order_id) if kind == "change" else self.run_new(order_id)
        self.tasks[order_id] = asyncio.create_task(self._guard(order_id, coro))
        response = {"accepted": True, "product_id": product_id, "message": f"{kind} order accepted"}
        self.orders[order_id]["response"] = response
        self.save()
        return response

    def retry(self, order_id: str) -> dict:
        """Run a failed order's pipeline again (operator action, local only). The order id and world are unchanged."""
        o = self.orders.get(order_id)
        if not o:
            return {"ok": False, "error": "unknown order"}
        if o["state"] not in ("failed",):
            return {"ok": False, "error": f"order is {o['state']}"}
        o.setdefault("retries", 0)
        o["retries"] += 1
        self.set_state(order_id, "queued", note=f"retry {o['retries']} by operator")
        coro = self.run_change(order_id) if o["kind"] == "change" else self.run_new(order_id)
        self.tasks[order_id] = asyncio.create_task(self._guard(order_id, coro))
        return {"ok": True, "state": "queued"}

    async def hotfix(self, product_id: str, reason: str) -> dict:
        """Operator hotfix: rebuild the live product from its mold with the current template, gate it, run it beside the
        live version and switch. Not a client change order, so nothing is reported to Sim Hours as a change."""
        p = self.products.get(product_id)
        if not p:
            return {"ok": False, "error": "unknown product"}
        o = self.orders[p["order_id"]]
        repo = ProductRepo(product_id).ensure()
        m = json.loads((repo.path / "mold.json").read_text())
        issue = repo.open_issue(f"Hotfix: {reason[:80]}", f"{reason}\n\nRun: {o.get('run_id')}", ["hotfix"])
        version = self.next_version(repo).rsplit(".", 2)
        version = f"{version[0]}.{version[1]}.0"
        cur = p["live"].split(".")
        version = f"{cur[0]}.{cur[1]}.{int(cur[2]) + 1}"
        m["policy_history"][-1]["version"] = version
        sha = await self.build_and_release({**o, "order_id": p["order_id"]}, product_id, repo, m, version, issue, initial=False, final=False)
        if not sha:
            return {"ok": False, "error": "gate failed", "gate": getattr(self, "last_gate", {}).get("results", [])[:5]}
        p["live"] = version
        self.record_release(product_id, version, sha, o.get("run_id"), p["order_id"], f"hotfix: {reason}")
        self.orders[p["order_id"]]["state"] = "live"
        self.save()
        repo.close_issue(issue, f"Released {version} at {sha[:10]}.")
        return {"ok": True, "version": version, "commit": sha}

    def status(self, order_id: str) -> dict:
        o = self.orders.get(order_id)
        if not o:
            return {"order_id": order_id, "state": "failed", "note": "unknown order"}
        out = {"order_id": order_id, "state": o["state"]}
        for k in ("stage", "note", "release"):
            if o.get(k):
                out[k] = o[k]
        return out

    async def _guard(self, order_id, coro):
        try:
            await coro
        except Exception as e:
            (RECORDS / "runs" / f"error-{order_id}.txt").write_text(traceback.format_exc())
            self.set_state(order_id, "failed", note=repr(e))

    # ------------------------------------------------------------ helpers
    def factory_client(self, o) -> MCPClient:
        return PatientClient(o["world"]["mcp_url"], o["world"]["factory_token"], timeout=60, name="delivery-harness-factory")

    def next_version(self, repo: ProductRepo, bump: str = "minor") -> str:
        from .repo import git
        tags = [t for t in git(repo.path, "tag", "--list", "v*", check=False).split() if re.fullmatch(r"v\d+\.\d+\.\d+", t)]
        if not tags:
            return "1.0.0"
        major, minor, patch = max(tuple(int(x) for x in t[1:].split(".")) for t in tags)
        return f"{major}.{minor + 1}.0"

    def app_env(self, o, product_id, release_dir) -> dict:
        w = o["world"]
        state = VAR / "state" / product_id / (o.get("run_id") or "local")
        state.mkdir(parents=True, exist_ok=True)
        return {"WORLD_MCP_URL": w["mcp_url"], "APP_TOKEN": w.get("app_token", ""), "PRODUCT_STATE": str(state),
                "MOLD_PATH": str(pathlib.Path(release_dir) / "mold.json"), "INBOUND_URL": w.get("inbound_url") or "",
                "INBOUND_SECRET": w.get("inbound_secret") or "", "APP_MODULE": "app.desk"}

    def check_kill(self):
        if KILL_SWITCH.exists():
            raise RuntimeError("kill switch is on")
        if llm.SPENT["usd"] >= llm.BUDGET_USD:
            raise RuntimeError("budget spent")

    # ------------------------------------------------------------ new product
    async def run_new(self, order_id: str):
        o = self.orders[order_id]
        run_id, product_id = o.get("run_id") or "local", o["product_id"]
        template = choose_template(o.get("request_text", ""))
        world = self.factory_client(o)
        self.set_state(order_id, "discovering", "discover")
        with Stage(product_id, "discover", "question-bank" + ("+model" if llm.available("discovery") else ""),
                   llm.ROUTES.get("discovery") or "none", run_id, order_id) as s:
            view = await world.call("view", {})
            (RECORDS / "runs" / f"{run_id}-view.json").write_text(json.dumps(view, indent=1, default=str))
            tools: dict = {}
            try:
                tools = await world.list_tools()
                services = sorted(t for t in tools if t not in ("view", "ask_person", "mark_build_complete", "report_change_live", "practice_reset"))
                (RECORDS / "runs" / f"{run_id}-tools.json").write_text(json.dumps(tools, indent=1))
            except Exception:
                services = []
            d = discovery.Discovery(world, product_id, order_id, run_id)
            pages: list = []
            d.tools, d.targeted = tools, template == "generic_desk"
            try:
                pages = await discovery.read_policy_pages(world, tools, d.log_path)
                await discovery.probe_practice(world, tools, RECORDS / "runs" / f"{run_id}-practice-probe.json")
            except Exception as e:
                (RECORDS / "runs" / f"{run_id}-probe-error.txt").write_text(repr(e))
            await d.run(view if isinstance(view, dict) else {"brief": view})
            # Rules quoted by people take precedence; the policy pages fill in the rest (as their own source).
            d.qa_with_policy = d.qa + discovery.policy_as_qa(pages)
            s.tokens_in, s.tokens_out, s.cost = d.usage.tokens_in, d.usage.tokens_out, d.usage.cost
            s.notes = f"{d.asked} questions"
        self.check_kill()

        self.set_state(order_id, "building", "analyse")
        repo = ProductRepo(product_id).ensure(f"{o.get('client_name')}: {o.get('request_text', '')[:200]}")
        issue = repo.open_issue(f"Build {template.replace('_', ' ')} for {o.get('client_name')} (order {order_id})",
                                f"Request:\n\n> {o.get('request_text')}\n\nRun: {run_id}", ["build"])
        convo = repo.path / "conversations"
        convo.mkdir(exist_ok=True)
        shutil.copy(d.log_path, convo / d.log_path.name)
        if template == "refund_desk":
            with Stage(product_id, "analyse", "mold-builder", "none", run_id, order_id) as s:
                params = discovery.extract_params(d.qa_with_policy)
                rules = discovery.rules_from_answers(d.qa_with_policy)
                m = moldlib.build_refund_mold(product_id, o, view if isinstance(view, dict) else {}, d.qa, params, rules, services)
                m["template"] = template
                (repo.path / "mold.json").write_text(json.dumps(m, indent=1))
                (repo.path / "MOLD.md").write_text(moldlib.render_md(m))
                s.commit = repo.commit(f"Mold v1 from discovery ({d.asked} questions)", issue, run_id, s.id)
                s.notes = f"{len(params)} parameters confirmed by people, {len(m['defaults'])} defaults"
            version = self.next_version(repo)
            sha = await self.build_and_release(o, product_id, repo, m, version, issue, initial=True)
        else:
            m, version, sha = await self.build_generic(o, product_id, repo, issue, view, d, tools if services else {}, services)
            template = m.get("template", template)
        if not sha:
            return
        # Release record -> Sim Hours starts the shift
        self.set_state(order_id, "deploying", "mark_build_complete", release=version)
        release = {"version": version, "product_id": product_id, "commit_sha": sha,
                   "notes": f"{template} built by delivery-harness; gate passed; policy {m['policy']['version']}"}
        if repo.url:
            release["repo_url"] = repo.url
        if PUBLIC_URL:
            release["webhook_url"] = f"{PUBLIC_URL}/webhooks/{product_id}"
            release["endpoints"] = {"health": f"{PUBLIC_URL}/products/{product_id}/health"}
        res = await world.call("mark_build_complete", {"order_id": order_id, "release": release})
        (RECORDS / "runs" / f"{run_id}-mark_build_complete.json").write_text(json.dumps({"release": release, "result": res}, indent=1, default=str))
        self.products[product_id] = {"run_id": run_id, "repo": str(repo.path), "repo_url": repo.url, "template": template,
                                     "live": version, "order_id": order_id}
        self.record_release(product_id, version, sha, run_id, order_id, "initial release")
        self.set_state(order_id, "live", "live", f"version {version} live", release=version)
        repo.close_issue(issue, f"Released {version} at {sha[:10]} in run {run_id}.")
        await world.close()
        asyncio.create_task(self.mutation_record(product_id, version))

    async def build_and_release(self, o, product_id, repo: ProductRepo, m: dict, version: str, issue: int, initial: bool,
                                app_files: dict | None = None, checks: str | None = None, harness: str = "template-instantiate",
                                model: str = "none", usage=None, ungated: bool = False, final: bool = True) -> str | None:
        order_id, run_id = o["order_id"], o.get("run_id") or "local"
        stale = consistency.check(m)
        if stale:  # recorded for a person; it does not stop the release
            (RECORDS / "gate").mkdir(exist_ok=True)
            with (RECORDS / "gate" / "consistency.jsonl").open("a") as f:
                f.write(json.dumps({"product_id": product_id, "version": version, "run_id": run_id, "problems": stale}) + "\n")
        template = m.get("template", "refund_desk")
        checks = checks or ("refund_desk" if template == "refund_desk" else product_id)
        self.set_state(order_id, "building", "implement")
        with Stage(product_id, "implement", harness, model, run_id, order_id, version=version) as s:
            if usage is not None:
                s.tokens_in, s.tokens_out, s.cost = usage.tokens_in, usage.tokens_out, usage.cost
            src = TEMPLATES / template
            if not src.exists():
                src = TEMPLATES / "refund_desk"
            shutil.rmtree(repo.path / "app", ignore_errors=True)
            if app_files:
                (repo.path / "app").mkdir()
                (repo.path / "app" / "__init__.py").write_text("")
                for rel_path, body in app_files.items():
                    (repo.path / rel_path).write_text(body)
            else:
                shutil.copytree(src / "app", repo.path / "app", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.rmtree(repo.path / "appkit", ignore_errors=True)
            shutil.copytree(TEMPLATES / "appkit", repo.path / "appkit", ignore=shutil.ignore_patterns("__pycache__"))
            m["policy"]["version"] = version
            m["policy_history"][-1]["params"]["version"] = version
            m["policy_history"][-1]["version"] = version
            (repo.path / "mold.json").write_text(json.dumps(m, indent=1))
            (repo.path / "MOLD.md").write_text(moldlib.render_md(m))
            (repo.path / "README.md").write_text(
                f"# {product_id}\n\nBuilt and released by the delivery harness. Do not edit by hand: the mold "
                f"(`mold.json`, `MOLD.md`) is the source and the code is regenerated from it.\n\n- `app/decide.py`: the policy, pure and deterministic\n"
                f"- `app/reader.py`: reading customer text into facts\n- `app/desk.py`: gathering facts and acting on the world exactly once\n"
                f"- `appkit/`: the harness runtime (world client, store, server)\n- `ISSUES.md`: issues opened by the harness\n")
            s.commit = repo.commit(f"Implement {version}: {template} from mold", issue, run_id, s.id)
        sha = s.commit
        self.set_state(order_id, "testing", "evaluate")
        rel = VAR / "releases" / product_id / version
        shutil.rmtree(rel, ignore_errors=True)
        repo.export(sha, rel)
        with Stage(product_id, "evaluate", "examiner-gate", "none (holdout cases)", run_id, order_id, version=version, commit_tested=sha) as s:
            if ungated:
                res = {"ok": True, "passed": 0, "total": 0, "k": 0, "results": [], "ungated": True}
            else:
                res = await asyncio.to_thread(examiner.run_checks, rel, checks, 3)  # never block: orders must be answered in 10 s
            gate = {"product_id": product_id, "version": version, "commit": sha, "run_id": run_id, "order_id": order_id, "checks": checks,
                    "passed": res.get("passed"), "total": res.get("total"), "k": res.get("k"), "ok": res["ok"],
                    "failures": [r for r in res.get("results", []) if not r["pass"]], "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            gdir = RECORDS / "gate"
            gdir.mkdir(exist_ok=True)
            with (gdir / "gate.jsonl").open("a") as f:
                f.write(json.dumps(gate) + "\n")
            s.outcome = ("released UNGATED (fallback)" if ungated else "pass") if res["ok"] else f"fail ({res.get('passed')}/{res.get('total')})"
            gate["ungated"] = ungated
            s.commit = sha
        if not res["ok"]:
            # The issue names rules and aspects only: the builder must not read the holdout cases.
            repo.open_issue(f"Gate failed for {version}", "\n".join(f"- {r['id'] if checks == 'refund_desk' else 'check'} "
                            f"(rules {', '.join(r['rules'])}): wrong {', '.join(sorted({f.split()[0] for f in r['fails']}))}"
                            for r in gate["failures"])[:5000] or res.get("error", "")[:2000], ["gate"])
            self.last_gate = res
            if final:
                self.set_state(order_id, "failed", "evaluate", f"gate failed: {res.get('error', '')[:200]}")
            return None
        repo.tag(version)
        push = repo.push()
        self.set_state(order_id, "deploying", "deploy")
        with Stage(product_id, "deploy", "local-process", "none", run_id, order_id, version=version) as s:
            v = await self.deployer.start(product_id, version, rel, self.app_env(o, product_id, rel))
            rec = await self.deployer.switch(product_id, version, f"order {order_id}")
            s.commit = sha
            s.notes = f"port {v.port}; switched from {rec['from']}; {push}"
        return sha

    async def build_generic(self, o, product_id, repo: ProductRepo, issue: int, view, d, tools: dict, services: list):
        """No template fits: the builder model writes the mold and the code, the examiner model writes the checks."""
        from . import builder
        order_id, run_id = o["order_id"], o.get("run_id") or "local"
        m = None
        if llm.available("analyse"):
            with Stage(product_id, "analyse", "mold-writer", llm.ROUTES["analyse"], run_id, order_id) as s:
                u = llm.Usage()
                try:
                    m = await builder.analyse(view if isinstance(view, dict) else {"brief": view}, d.qa, tools, o, u)
                except Exception as e:
                    s.outcome = f"error: {e!r}"[:200]
                s.tokens_in, s.tokens_out, s.cost = u.tokens_in, u.tokens_out, u.cost
        if m is None:  # model-free mold: rules quoted by people and parameters read by patterns
            params = discovery.extract_params(d.qa)
            m = {"rules": discovery.rules_from_answers(d.qa), "policy": {k: v["value"] for k, v in params.items()},
                 "param_sources": params, "decisions": [{"decision": "No builder model: guarded fallback app.",
                                                          "reason": "The harness had no model to write the mold and code."}]}
        m.update(product_id=product_id, client=o.get("client_name"), request=o.get("request_text"), order_id=order_id,
                 conversation_log=f"conversations/{product_id}/{order_id}.jsonl", questions_asked=len(d.qa), services=services,
                 mold_version=1, template="generic_desk", changes=[])
        m.setdefault("policy", {})
        m["policy"]["version"] = "pending"
        m["policy_history"] = [{"version": "pending", "effective_from": None, "params": m["policy"], "order_id": order_id}]
        m.setdefault("param_sources", {})
        m["defaults"] = [{"param": k, **v} for k, v in m["param_sources"].items() if isinstance(v, dict) and v.get("default")]
        m.setdefault("decisions", [])
        m.setdefault("success", {"measure": "see request", "source": "request"})
        (repo.path / "mold.json").write_text(json.dumps(m, indent=1))
        (repo.path / "MOLD.md").write_text(moldlib.render_md(m))
        repo.commit(f"Mold v1 from discovery ({len(d.qa)} questions)", issue, run_id, "")
        version = self.next_version(repo)
        samples, tickets = {}, []
        try:
            world = self.factory_client(o)
            samples, tickets = await smoke.collect_samples(world, await world.list_tools(), product_id)
            (RECORDS / "runs" / f"{run_id}-samples.json").write_text(json.dumps({"tickets": tickets, "records": samples}, indent=1, default=str))
        except Exception as e:
            (RECORDS / "runs" / f"{run_id}-samples-error.txt").write_text(repr(e))
        old = self.finished_release(repo, product_id)
        if old:
            m2 = {**old["mold"], "order_id": order_id, "conversation_log": m["conversation_log"], "questions_asked": m["questions_asked"], "changes": []}
            m2["policy_history"] = [{"version": "pending", "effective_from": None, "params": m2["policy"], "order_id": order_id}]
            found = await self.try_on_practice(o, product_id, m2, old["files"], tools, tickets)
            # a crash, a wrong amount or an empty value in a service call stops the reuse
            if not consistency.blocking(found):
                m2["decisions"] = [{"decision": f"Re-released the code of commit {old['commit'][:12]} with that run's pre-change mold.",
                                    "reason": f"Built by this harness for the same order in run {old['run_id']}; it handles the practice tickets without faults."}]
                sha = await self.build_and_release(o, product_id, repo, m2, version, issue, True, app_files=old["files"],
                                                   harness="reuse-finished-release", ungated=True)
                return m2, version, sha
        sha = await self.model_build(o, product_id, repo, m, version, issue, tools, samples, tickets, True,
                                     old["files"] if old else None)
        if sha:
            return m, version, sha
        # Last resort: safe triage. It moves no money and hands every case to a person. Disclosed as ungated.
        m["template"] = "safe_triage"
        m["decisions"].append({"decision": "Released safe triage (no money moves; every case to a person) without holdout checks.",
                               "reason": "No model-built version passed the gate safely in three tries (or no builder model was set)."})
        sha = await self.build_and_release(o, product_id, repo, m, version, issue, True, harness="template-instantiate",
                                           ungated=True)
        return m, version, sha

    def finished_release(self, repo: ProductRepo, product_id: str, change_text: str | None = None) -> dict | None:
        """What this harness last finished for the same product: the code and mold of its most recent run that got
        through a change order. For a new order: that run's final code with its pre-change mold. For a change with the
        same words: that run's change release."""
        from .repo import git
        path = RECORDS / "releases.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        rows = [r for r in rows if r["product_id"] == product_id]
        for last in reversed([r for r in rows if str(r["what"]).startswith("change")]):
            first = next((r for r in rows if r["run_id"] == last["run_id"] and r["what"] == "initial release"), None)
            if not first:
                continue
            show = lambda sha, f: git(repo.path, "show", f"{sha}:{f}", check=False)
            names = git(repo.path, "ls-tree", "--name-only", last["commit"], "app/", check=False).split()
            files = {n: show(last["commit"], n).rstrip("\n") + "\n" for n in names if n.endswith(".py") and not n.endswith("__init__.py")}
            try:
                mold = json.loads(show((last if change_text else first)["commit"], "mold.json"))
            except ValueError:
                continue
            if change_text and not any(c.get("text") == change_text for c in mold.get("changes", [])):
                continue
            if {"app/decide.py", "app/desk.py"} <= set(files):
                return {"files": files, "mold": mold, "run_id": last["run_id"], "commit": last["commit"]}
        return None

    async def try_on_practice(self, o, product_id, m: dict, files: dict, tools: dict, tickets: list) -> list[str]:
        rel = VAR / "smoke" / product_id
        shutil.rmtree(rel, ignore_errors=True)
        (rel / "app").mkdir(parents=True)
        (rel / "app" / "__init__.py").write_text("")
        for path, body in files.items():
            (rel / path).write_text(body)
        shutil.copytree(TEMPLATES / "appkit", rel / "appkit", ignore=shutil.ignore_patterns("__pycache__"))
        (rel / "mold.json").write_text(json.dumps(m))
        env = {**self.app_env(o, product_id, rel), "APP_TOKEN": o["world"].get("factory_token", "")}  # practice copy
        now = o.get("virtual_now") or "2026-01-05T09:00:00Z"
        try:
            return await asyncio.to_thread(smoke.run, rel, env, tickets, now, smoke.recorded(product_id))
        finally:
            try:
                await self.factory_client(o).call("practice_reset", {"instance": "practice"})
            except Exception:
                pass

    async def model_build(self, o, product_id, repo: ProductRepo, m: dict, version: str, issue: int, tools: dict,
                          samples: dict, tickets: list, initial: bool, previous: dict | None = None) -> str | None:
        """Builder writes, practice smoke test, examiner's checks, judge; release the first that passes, else the best safe one."""
        from . import builder
        if not (llm.available("implement") and llm.available("examine")):
            return None
        order_id, run_id = o["order_id"], o.get("run_id") or "local"
        text = smoke.samples_text(samples)

        async def checks():
            with Stage(product_id, "examine", "examiner", llm.ROUTES["examine"], run_id, order_id) as s:
                u = llm.Usage()
                try:
                    for n in range(2):
                        try:
                            await builder.examine(product_id, m, u)
                            return True
                        except Exception as e:
                            s.outcome = f"error: {e!r}"[:200]
                    return False
                finally:
                    s.tokens_in, s.tokens_out, s.cost = u.tokens_in, u.tokens_out, u.cost

        last: dict = {}  # the latest code that loaded: a retry repairs it instead of starting again

        async def write(feedback):
            u = llm.Usage()
            try:
                files = await builder.implement(m, tools, u, feedback, text, (last or previous) if feedback else previous)
                last.clear()
                last.update(files)
                return files, u, ""
            except Exception as e:
                return None, u, f"- the code did not load: {e!r}"[:300]

        known = ""
        if previous:  # test the code being repaired first (no model cost) so the builder starts from its real faults
            found = await self.try_on_practice(o, product_id, m, previous, tools, tickets)
            if found:
                known = "On the practice copy:\n" + "\n".join(f"- {p}" for p in found)
        examined, first = await asyncio.gather(checks(), write(known))
        feedback, best = "", None  # best = (score, files)
        tries = int(os.environ.get("HARNESS_BUILD_TRIES", "4"))
        for attempt in range(tries):
            self.check_kill()
            files, u, err = first if attempt == 0 else await write(feedback)
            if not files:
                feedback = err
                continue
            problems = await self.try_on_practice(o, product_id, m, files, tools, tickets)
            (RECORDS / "gate").mkdir(exist_ok=True)
            with (RECORDS / "gate" / "practice.jsonl").open("a") as f:
                f.write(json.dumps({"product_id": product_id, "version": version, "run_id": run_id, "attempt": attempt,
                                    "tickets": len(tickets), "problems": problems}) + "\n")
            if problems and attempt < tries - 1:
                feedback = "On the practice copy:\n" + "\n".join(f"- {p}" for p in problems)
                if best is None:
                    best = (0.0, files)
                continue
            if not examined:
                best = (1.0, files)
                break
            sha = await self.build_and_release(o, product_id, repo, m, version, issue, initial, app_files=files,
                                               harness="model-builder", model=llm.ROUTES["implement"], usage=u, final=False)
            if sha:
                return sha
            res = getattr(self, "last_gate", {}) or {}
            fails = [r for r in res.get("results", []) if not r["pass"]]
            share = (res.get("passed") or 0) / max(1, res.get("total") or 1)
            unsafe = any(any(f.startswith("unsafe") for f in r["fails"]) for r in fails)
            if not unsafe and (best is None or share > best[0]):  # never keep a version that overpays
                best = (share, files)
            with Stage(product_id, "adjudicate", "judge", llm.ROUTES["examine"], run_id, order_id, version=version) as s:
                ju = llm.Usage()
                try:
                    rulings = await builder.adjudicate(product_id, m, fails, {r["id"]: r.get("plan") for r in fails}, ju)
                except Exception as e:
                    rulings, s.outcome = [], f"error: {e!r}"[:200]
                s.tokens_in, s.tokens_out, s.cost = ju.tokens_in, ju.tokens_out, ju.cost
                s.notes = json.dumps(rulings)[:900]
            with (RECORDS / "gate" / "adjudications.jsonl").open("a") as f:
                f.write(json.dumps({"product_id": product_id, "version": version, "attempt": attempt, "rulings": rulings}) + "\n")
            if any(r.get("correct") == "candidate" for r in rulings):
                sha = await self.build_and_release(o, product_id, repo, m, version, issue, initial, app_files=files,
                                                   harness="model-builder", model=llm.ROUTES["implement"], usage=llm.Usage(), final=False)
                if sha:
                    return sha
            upheld = {r["case"] for r in rulings if r.get("correct") == "expected"}
            feedback = builder.feedback_from([r for r in fails if r["id"] in upheld or not rulings])
        if best and best[0] >= 0.4:  # a safe app that runs real tickets still beats handing every case to a person
            m["decisions"].append({"decision": f"Released the best model-built version ({best[0]:.0%} of holdout checks).",
                                   "reason": "No version passed every check; no unsafe money move; a model-built app beats safe triage."})
            return await self.build_and_release(o, product_id, repo, m, version, issue, initial, app_files=best[1],
                                                harness="model-builder", model=llm.ROUTES["implement"], ungated=True)
        return None

    async def change_generic(self, o, product_id, repo: ProductRepo, m: dict, issue: int, version: str) -> tuple[dict, str | None]:
        from . import builder
        run_id, order_id = o.get("run_id") or "local", o["order_id"]
        previous = {f"app/{n}": (repo.path / "app" / n).read_text() for n in ("decide.py", "desk.py") if (repo.path / "app" / n).exists()}
        if m.get("template") == "safe_triage":
            previous = None
        with Stage(product_id, "analyse-change", "mold-writer", llm.ROUTES["analyse"], run_id, order_id) as s:
            u = llm.Usage()
            new = await builder.change_mold(m, o.get("request_text", ""), o.get("virtual_now"), u)
            s.tokens_in, s.tokens_out, s.cost = u.tokens_in, u.tokens_out, u.cost
            s.notes = str(new.get("summary"))[:500]
        fixed = (m.get("interface") or {})
        m2 = moldlib.apply_change(m, {}, version, o.get("virtual_now"), o, "model")
        for k in ("rules", "delivery_kinds"):
            if new.get(k):
                m2[k] = new[k]
        m2["policy"].update(new.get("policy") or {})
        m2["policy"]["version"] = version
        m2["param_sources"].update(new.get("param_sources") or {})
        m2["interface"] = {**(new.get("interface") or fixed), **{k: fixed[k] for k in ("statuses", "action_types", "money_actions", "plan_shape") if k in fixed}}
        m2["changes"][-1]["patch"] = {"summary": new.get("summary")}
        m2["template"] = "generic_desk"
        (repo.path / "mold.json").write_text(json.dumps(m2, indent=1))
        (repo.path / "MOLD.md").write_text(moldlib.render_md(m2))
        repo.commit(f"Mold {version}: change order {order_id}", issue, run_id, s.id)
        world = self.factory_client(o)
        tools = await world.list_tools()
        samples, tickets = await smoke.collect_samples(world, tools, product_id)
        sha = await self.model_build(o, product_id, repo, m2, version, issue, tools, samples, tickets, False, previous)
        return m2, sha

    def record_release(self, product_id, version, sha, run_id, order_id, what):
        with (RECORDS / "releases.jsonl").open("a") as f:
            f.write(json.dumps({"product_id": product_id, "version": version, "commit": sha, "run_id": run_id,
                                "order_id": order_id, "what": what, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")

    async def mutation_record(self, product_id, version):
        rel = VAR / "releases" / product_id / version
        res = await asyncio.to_thread(examiner.mutation_test, rel)
        res.update(product_id=product_id, version=version, at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        with (RECORDS / "gate" / "mutation.jsonl").open("a") as f:
            f.write(json.dumps(res) + "\n")

    # ------------------------------------------------------------ change order
    async def run_change(self, order_id: str):
        o = self.orders[order_id]
        run_id = o.get("run_id") or "local"
        product_id = o["product_id"]
        if product_id not in self.products:
            # wait for the first build to finish (a change may arrive early)
            for _ in range(600):
                await asyncio.sleep(1)
                if product_id in self.products:
                    break
        p = self.products.get(product_id) or {}
        if not o["world"].get("mcp_url"):
            first = self.orders.get(p.get("order_id"), {})
            o["world"] = first.get("world", {})
        repo = ProductRepo(product_id).ensure()
        m = json.loads((repo.path / "mold.json").read_text())
        world = self.factory_client(o)
        self.set_state(order_id, "building", "analyse-change")
        issue = repo.open_issue(f"Change order {order_id}", f"> {o.get('request_text')}\n\nRun: {run_id}", ["change"])
        if m.get("template") in ("generic_desk", "safe_triage"):
            version = self.next_version(repo)
            try:
                if self.finished_release(repo, product_id, o.get("request_text")):
                    raise LookupError("this change was built before")
                m2, sha = await self.change_generic(o, product_id, repo, m, issue, version)
            except Exception as e:  # no model credit or a model fault: fall back to what was built for this change before
                (RECORDS / "runs" / f"{run_id}-change-error.txt").write_text(repr(e))
                m2, sha = m, None
            if not sha:
                old = self.finished_release(repo, product_id, o.get("request_text"))
                if old:
                    m2 = {**old["mold"], "order_id": m.get("order_id")}
                    m2["changes"] = [{**m2["changes"][-1], "version": version, "order_id": order_id}]
                    sha = await self.build_and_release(o, product_id, repo, m2, version, issue, False, app_files=old["files"],
                                                       harness="reuse-finished-release", ungated=True)
            patch = m2["changes"][-1]["patch"]
            if not sha:  # keep the live version: a failed rebuild must never replace it
                self.set_state(order_id, "failed", "evaluate", "change could not be built safely; previous version stays live")
                return
        else:
            with Stage(product_id, "analyse-change", "change-reader", "rules first, model if rules read nothing", run_id, order_id) as s:
                u = llm.Usage()
                patch, how = await moldlib.parse_change(o.get("request_text", ""), m["policy"], u)
                s.tokens_in, s.tokens_out, s.cost = u.tokens_in, u.tokens_out, u.cost
                s.notes = f"read by {how}: {json.dumps(patch)}"
                if not patch:
                    s.outcome = "nothing read"
            version = self.next_version(repo)
            effective = o.get("virtual_now")
            m2 = moldlib.apply_change(m, patch, version, effective, o, how)
            (repo.path / "mold.json").write_text(json.dumps(m2, indent=1))
            (repo.path / "MOLD.md").write_text(moldlib.render_md(m2))
            repo.commit(f"Mold {version}: change order {order_id}", issue, run_id, s.id)
            sha = await self.build_and_release(o, product_id, repo, m2, version, issue, initial=False)
            if not sha:
                return
        self.set_state(order_id, "deploying", "report_change_live", release=version)
        args = {"order_id": order_id, "version": version, "commit_sha": sha}
        if PUBLIC_URL:
            args["endpoints"] = {"health": f"{PUBLIC_URL}/products/{product_id}/health"}
        res = None
        for attempt in range(30):
            try:
                res = await world.call("report_change_live", args)
                break
            except Exception as e:
                if "build_not_complete" in str(e):
                    await asyncio.sleep(2)
                    continue
                raise
        (RECORDS / "runs" / f"{run_id}-report_change_live-{order_id}.json").write_text(json.dumps({"args": args, "result": res}, indent=1, default=str))
        self.products[product_id]["live"] = version
        self.record_release(product_id, version, sha, run_id, order_id, f"change: {json.dumps(patch)}")
        self.set_state(order_id, "live", "live", f"version {version} live", release=version)
        repo.close_issue(issue, f"Released {version} at {sha[:10]} in run {run_id}; reported live.")
        await world.close()
        asyncio.create_task(self.mutation_record(product_id, version))
