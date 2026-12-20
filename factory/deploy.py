"""Deployment: each released version of each product runs as its own process on 127.0.0.1.

The registry knows every version, its port, its health, and which one is live. A switch is a single
pointer change after the new version answers its health check; the old version keeps running until its
in-flight deliveries finish (blue-green). Nothing is stopped while it still holds a request.
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import socket
import subprocess
import sys
import time

import httpx

from .config import APP_PORT_BASE, VAR

REGISTRY = VAR / "registry.json"


def free_port(start: int) -> int:
    p = start
    while True:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                p += 1


class Version:
    def __init__(self, product_id, version, port, release_dir, env):
        self.product_id = product_id
        self.version = version
        self.port = port
        self.release_dir = str(release_dir)
        self.env = env
        self.proc: subprocess.Popen | None = None
        self.inflight = 0
        self.started_at = time.time()
        self.healthy = False

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"


class Deployer:
    def __init__(self):
        self.versions: dict[str, dict[str, Version]] = {}
        self.live: dict[str, str] = {}
        self.history: list[dict] = []
        self._next_port = APP_PORT_BASE
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=5))

    def save(self):
        data = {"live": self.live, "history": self.history,
                "versions": {p: {v: {"port": x.port, "release_dir": x.release_dir, "env": x.env} for v, x in vs.items()}
                             for p, vs in self.versions.items()}}
        REGISTRY.write_text(json.dumps(data, indent=1))

    async def restore(self):
        """After a harness restart, bring the live versions back."""
        if not REGISTRY.exists():
            return
        data = json.loads(REGISTRY.read_text())
        self.history = data.get("history", [])
        for product, ver in data.get("live", {}).items():
            info = data["versions"].get(product, {}).get(ver)
            if info:
                try:
                    await self.start(product, ver, pathlib.Path(info["release_dir"]), info["env"])
                    self.live[product] = ver
                except Exception:
                    pass
        self.save()

    async def start(self, product_id: str, version: str, release_dir: pathlib.Path, env: dict) -> Version:
        existing = self.versions.get(product_id, {}).get(version)
        if existing and existing.proc and existing.proc.poll() is None:
            return existing
        port = free_port(self._next_port)
        self._next_port = port + 1
        v = Version(product_id, version, port, release_dir, env)
        full_env = {**os.environ, **env, "PORT": str(port), "PRODUCT_ID": product_id, "VERSION": version,
                    "PYTHONPATH": str(release_dir), "PYTHONUNBUFFERED": "1"}
        log = open(pathlib.Path(env["PRODUCT_STATE"]) / f"process-{version}.log", "a")
        v.proc = subprocess.Popen([sys.executable, "-m", "appkit.server"], cwd=str(release_dir), env=full_env,
                                  stdout=log, stderr=subprocess.STDOUT)
        self.versions.setdefault(product_id, {})[version] = v
        for _ in range(100):
            await asyncio.sleep(0.2)
            if v.proc.poll() is not None:
                raise RuntimeError(f"version {version} exited with {v.proc.returncode}; see process-{version}.log")
            if await self.health(v):
                v.healthy = True
                self.save()
                return v
        v.proc.terminate()  # never leave a version that failed its health check running
        raise RuntimeError(f"version {version} did not become healthy")

    async def health(self, v: Version) -> bool:
        try:
            r = await self.http.get(v.url + "/health", timeout=2)
            return r.status_code == 200 and r.json().get("version") == v.version
        except Exception:
            return False

    async def switch(self, product_id: str, version: str, reason: str) -> dict:
        v = self.versions[product_id][version]
        if not await self.health(v):
            raise RuntimeError(f"refusing to switch to unhealthy {version}")
        old = self.live.get(product_id)
        self.live[product_id] = version  # the switch: one assignment, no gap
        rec = {"product_id": product_id, "from": old, "to": version, "at": time.time(), "reason": reason}
        self.history.append(rec)
        self.save()
        if old and old != version:
            asyncio.create_task(self._drain_and_stop(product_id, old))
        return rec

    async def _drain_and_stop(self, product_id: str, version: str, grace: float = 180):
        v = self.versions[product_id][version]
        t0 = time.time()
        while v.inflight > 0 or time.time() - t0 < grace:
            await asyncio.sleep(2)
            if time.time() - t0 > 900:
                break
        if self.live.get(product_id) != version and v.proc and v.proc.poll() is None:
            v.proc.terminate()

    def live_version(self, product_id: str) -> Version | None:
        ver = self.live.get(product_id)
        return self.versions.get(product_id, {}).get(ver) if ver else None

    def any_product(self) -> str | None:
        return next(iter(self.live), None)

    def stop_all(self):
        for vs in self.versions.values():
            for v in vs.values():
                if v.proc and v.proc.poll() is None:
                    v.proc.terminate()
