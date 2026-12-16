"""Orders: the stage loop from a client's request to a live product, and from a change order to a new live version.

new_product: discover -> analyse (mold) -> plan -> implement -> evaluate (gate) -> deploy -> mark_build_complete
change:      analyse-change (mold v+1) -> implement -> evaluate (gate) -> deploy beside -> switch -> report_change_live
Every stage run goes to the ledger; every commit names its issue and run.
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import re
import shutil
import time
import traceback

from appkit.mcp_client import MCPClient

from . import discovery, examiner, llm, mold as moldlib
from .config import (GITHUB_TOKEN, KILL_SWITCH, PUBLIC_URL, RECORDS, TEMPLATES, VAR)
from .deploy import Deployer
from .ledger import Stage
from .repo import ProductRepo

STATE_FILE = VAR / "orders.json"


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
        if order_id in self.orders:  # the same order_id twice is one order
            o = self.orders[order_id]
            return {"accepted": True, "product_id": o.get("product_id"), "message": "already received"}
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
        return {"accepted": True, "product_id": product_id, "message": f"{kind} order accepted"}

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
        return MCPClient(o["world"]["mcp_url"], o["world"]["factory_token"], timeout=90, name="delivery-harness-factory")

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
            try:
                tools = await world.list_tools()
                services = sorted(t for t in tools if t not in ("view", "ask_person", "mark_build_complete", "report_change_live", "practice_reset"))
                (RECORDS / "runs" / f"{run_id}-tools.json").write_text(json.dumps(tools, indent=1))
            except Exception:
                services = []
            d = discovery.Discovery(world, product_id, order_id, run_id)
            await d.run(view if isinstance(view, dict) else {"brief": view})
            s.tokens_in, s.tokens_out, s.cost = d.usage.tokens_in, d.usage.tokens_out, d.usage.cost
            s.notes = f"{d.asked} questions"
        self.check_kill()

        self.set_state(order_id, "building", "analyse")
        repo = ProductRepo(product_id).ensure(f"{o.get('client_name')}: {o.get('request_text', '')[:200]}")
        issue = repo.open_issue(f"Build {template.replace('_', ' ')} for {o.get('client_name')} (order {order_id})",
                                f"Request:\n\n> {o.get('request_text')}\n\nRun: {run_id}", ["build"])
        with Stage(product_id, "analyse", "mold-builder", "none", run_id, order_id) as s:
            params = discovery.extract_params(d.qa)
            rules = discovery.rules_from_answers(d.qa)
            m = moldlib.build_refund_mold(product_id, o, view if isinstance(view, dict) else {}, d.qa, params, rules, services)
            m["template"] = template
            (repo.path / "mold.json").write_text(json.dumps(m, indent=1))
            (repo.path / "MOLD.md").write_text(moldlib.render_md(m))
            convo = repo.path / "conversations"
            convo.mkdir(exist_ok=True)
            shutil.copy(d.log_path, convo / d.log_path.name)
            s.commit = repo.commit(f"Mold v1 from discovery ({d.asked} questions)", issue, run_id, s.id)
            s.notes = f"{len(params)} parameters confirmed by people, {len(m['defaults'])} defaults"
        version = self.next_version(repo)
        sha = await self.build_and_release(o, product_id, repo, m, version, issue, initial=True)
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

    async def build_and_release(self, o, product_id, repo: ProductRepo, m: dict, version: str, issue: int, initial: bool) -> str | None:
        order_id, run_id = o["order_id"], o.get("run_id") or "local"
        template = m.get("template", "refund_desk")
        self.set_state(order_id, "building", "implement")
        with Stage(product_id, "implement", "template-instantiate", "none", run_id, order_id, version=version) as s:
            src = TEMPLATES / template
            if not src.exists():
                src = TEMPLATES / "refund_desk"
            shutil.rmtree(repo.path / "app", ignore_errors=True)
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
            res = examiner.run_checks(rel, "refund_desk" if template == "refund_desk" else template, k=3)
            gate = {"product_id": product_id, "version": version, "commit": sha, "run_id": run_id, "order_id": order_id,
                    "passed": res.get("passed"), "total": res.get("total"), "k": res.get("k"), "ok": res["ok"],
                    "failures": [r for r in res.get("results", []) if not r["pass"]], "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            gdir = RECORDS / "gate"
            gdir.mkdir(exist_ok=True)
            with (gdir / "gate.jsonl").open("a") as f:
                f.write(json.dumps(gate) + "\n")
            s.outcome = "pass" if res["ok"] else f"fail ({res.get('passed')}/{res.get('total')})"
            s.commit = sha
        if not res["ok"]:
            repo.open_issue(f"Gate failed for {version}", json.dumps(gate["failures"], indent=1)[:5000], ["gate"])
            self.set_state(order_id, "failed", "evaluate", f"gate failed: {res.get('error', '')[:200]} {gate['failures'][:3]}")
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
