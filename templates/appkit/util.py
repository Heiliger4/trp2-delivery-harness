from __future__ import annotations

import datetime as dt
import hashlib
import json
from decimal import ROUND_HALF_UP, Decimal
from typing import Any


def money(x: Any) -> Decimal:
    """Round to cents, half up. Every amount the app moves goes through this."""
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def sha(*parts: Any, n: int = 16) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:n]


def _norm(k: str) -> str:
    return k.lower().replace("-", "_").replace(" ", "_")


def g(d: Any, *names: str, default: Any = None) -> Any:
    """Get the first present key among names (case-insensitive), searching one level into dicts too."""
    if not isinstance(d, dict):
        return default
    low = {_norm(k): v for k, v in d.items()}
    for n in names:
        v = low.get(_norm(n))
        if v is not None:
            return v
    for v in d.values():
        if isinstance(v, dict):
            low2 = {_norm(k): vv for k, vv in v.items()}
            for n in names:
                if low2.get(_norm(n)) is not None:
                    return low2[_norm(n)]
    return default


def _local(d: dt.datetime) -> dt.date:
    """Business dates are counted in the shop's time zone (Halden Trail: US Eastern)."""
    if d.tzinfo is None:
        return d.date()
    try:
        from zoneinfo import ZoneInfo
        import os
        return d.astimezone(ZoneInfo(os.environ.get("BUSINESS_TZ", "America/New_York"))).date()
    except Exception:
        return d.date()


def parse_date(v: Any) -> dt.date | None:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return _local(v)
    if isinstance(v, dt.date):
        return v
    s = str(v).strip()
    try:
        return _local(dt.datetime.fromisoformat(s.replace("Z", "+00:00")))
    except Exception:
        pass
    for fmt in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(s[: len(fmt) + 6], fmt).date()
        except Exception:
            continue
    try:
        return dt.datetime.fromisoformat(s[:10]).date()
    except Exception:
        return None


def parse_dt(v: Any) -> dt.datetime | None:
    if not v:
        return None
    try:
        d = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except Exception:
        d = parse_date(v)
        return dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc) if d else None
