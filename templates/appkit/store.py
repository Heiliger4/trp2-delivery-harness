"""A small key-value store on sqlite, shared by every version of a product (blue and green)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any


class Store:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=30, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA busy_timeout=30000")
        self._db.execute("CREATE TABLE IF NOT EXISTS kv (ns TEXT, k TEXT, v TEXT, ts REAL, PRIMARY KEY (ns, k))")

    def get(self, ns: str, k: str, default: Any = None) -> Any:
        with self._lock:
            row = self._db.execute("SELECT v FROM kv WHERE ns=? AND k=?", (ns, k)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, ns: str, k: str, v: Any) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO kv VALUES (?,?,?,?)", (ns, k, json.dumps(v, default=str), time.time()))

    def claim(self, ns: str, k: str, v: Any) -> bool:
        """Insert only if absent. True when this caller is first: the exactly-once primitive."""
        with self._lock:
            cur = self._db.execute("INSERT OR IGNORE INTO kv VALUES (?,?,?,?)", (ns, k, json.dumps(v, default=str), time.time()))
            return cur.rowcount == 1

    def delete(self, ns: str, k: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM kv WHERE ns=? AND k=?", (ns, k))

    def items(self, ns: str) -> list[tuple[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT k, v FROM kv WHERE ns=? ORDER BY ts", (ns,)).fetchall()
        return [(k, json.loads(v)) for k, v in rows]
