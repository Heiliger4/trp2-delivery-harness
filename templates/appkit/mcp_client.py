"""A small MCP client over Streamable HTTP (JSON or SSE responses).

Used for the world's MCP server (with the factory or app token) and for the Sim Hours relay.
"""
from __future__ import annotations

import asyncio
import itertools
import json
from typing import Any

import httpx

PROTOCOL = "2025-06-18"


class ToolError(Exception):
    def __init__(self, tool: str, message: str, payload: Any = None, status: int | None = None):
        super().__init__(f"{tool}: {message}")
        self.tool = tool
        self.message = message
        self.payload = payload
        self.status = status

    @property
    def transient(self) -> bool:
        m = (self.message or "").lower()
        return bool(self.status and self.status >= 500) or any(
            s in m for s in ("503", "502", "504", "unavailable", "timeout", "temporar", "try again", "overloaded", "rate")
        )


def parse_tool_result(result: dict) -> Any:
    """structuredContent first, then JSON in the text content, then raw text."""
    if not isinstance(result, dict):
        return result
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    texts = [c.get("text", "") for c in result.get("content", []) if isinstance(c, dict) and c.get("type") == "text"]
    joined = "\n".join(texts).strip()
    if not joined:
        return {}
    try:
        return json.loads(joined)
    except Exception:
        return {"text": joined}


class MCPClient:
    def __init__(self, url: str, token: str = "", timeout: float = 60.0, name: str = "delivery-harness"):
        self.url = url
        self.token = token
        self.timeout = timeout
        self.name = name
        self.session_id: str | None = None
        self._ids = itertools.count(1)
        self._init_lock = asyncio.Lock()
        self._initialized = False
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=15.0))
        self.tools: dict[str, dict] = {}

    async def close(self):
        await self._http.aclose()

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": PROTOCOL}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        return h

    async def _post(self, msg: dict, timeout: float | None = None) -> dict | None:
        r = await self._http.post(self.url, json=msg, headers=self._headers(),
                                  timeout=timeout or self.timeout)
        sid = r.headers.get("mcp-session-id")
        if sid:
            self.session_id = sid
        if r.status_code in (202, 204) or "id" not in msg:
            return None
        if r.status_code == 404 and self.session_id:
            raise _SessionExpired()
        if r.status_code >= 400:
            raise ToolError(msg.get("params", {}).get("name", msg["method"]), f"HTTP {r.status_code}: {r.text[:500]}",
                            status=r.status_code)
        ctype = r.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    data = line[5:].strip()
                    if not data:
                        continue
                    try:
                        obj = json.loads(data)
                    except Exception:
                        continue
                    if isinstance(obj, dict) and obj.get("id") == msg["id"]:
                        return obj
            raise ToolError(msg["method"], "no response in event stream")
        return r.json()

    async def initialize(self):
        async with self._init_lock:
            if self._initialized:
                return
            self.session_id = None
            resp = await self._post({"jsonrpc": "2.0", "id": next(self._ids), "method": "initialize",
                                     "params": {"protocolVersion": PROTOCOL, "capabilities": {},
                                                "clientInfo": {"name": self.name, "version": "1"}}})
            if resp and "error" in resp:
                raise ToolError("initialize", json.dumps(resp["error"]))
            await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self._initialized = True

    async def request(self, method: str, params: dict | None = None, timeout: float | None = None) -> Any:
        if not self._initialized:
            await self.initialize()
        msg = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params or {}}
        try:
            resp = await self._post(msg, timeout)
        except _SessionExpired:
            self._initialized = False
            await self.initialize()
            resp = await self._post(msg, timeout)
        if resp is None:
            return None
        if "error" in resp:
            err = resp["error"]
            raise ToolError(params.get("name", method) if params else method, err.get("message", json.dumps(err)), err)
        return resp.get("result")

    async def list_tools(self) -> dict[str, dict]:
        res = await self.request("tools/list")
        self.tools = {t["name"]: t for t in (res or {}).get("tools", [])}
        return self.tools

    async def call_raw(self, name: str, args: dict, timeout: float | None = None) -> dict:
        return await self.request("tools/call", {"name": name, "arguments": args}, timeout)

    async def call(self, name: str, args: dict, timeout: float | None = None) -> Any:
        res = await self.call_raw(name, args, timeout)
        parsed = parse_tool_result(res or {})
        if (res or {}).get("isError"):
            msg = parsed.get("error") if isinstance(parsed, dict) else None
            msg = msg or (parsed.get("text") if isinstance(parsed, dict) else None) or json.dumps(parsed)[:500]
            if isinstance(msg, dict):
                msg = json.dumps(msg)
            raise ToolError(name, str(msg), parsed)
        return unwrap(name, parsed)


def unwrap(name: str, parsed: Any) -> Any:
    """Sim Hours answers {ok, data: {status, response, ...}, error}. Return the response; raise on an error status."""
    if isinstance(parsed, dict) and "ok" in parsed and ("data" in parsed or "error" in parsed):
        if parsed.get("ok") is False:
            err = parsed.get("error")
            raise ToolError(name, json.dumps(err) if isinstance(err, (dict, list)) else str(err), parsed)
        data = parsed.get("data")
        if isinstance(data, dict) and "status" in data and "response" in data:
            resp = data.get("response")
            if data.get("status") == "error" or (isinstance(resp, dict) and resp.get("error") and len(resp) <= 3):
                code = resp.get("error") if isinstance(resp, dict) else resp
                raise ToolError(name, str(code if not isinstance(code, dict) else json.dumps(code)), resp,
                                status=503 if "unavailable" in str(code) else None)
            return resp
        return data if data is not None else parsed
    return parsed


class _SessionExpired(Exception):
    pass
