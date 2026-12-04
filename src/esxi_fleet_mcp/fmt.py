"""Formato y accesos tolerantes a objetos de pyVmomi."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def attr(obj: Any, *path: str, default: Any = None) -> Any:
    cur = obj
    for key in path:
        if cur is None:
            return default
        cur = getattr(cur, key, None)
    return default if cur is None else cur


def human_bytes(value: Any) -> str | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num < 0:
        return None
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if num < 1024 or unit == "PB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return None


def pct(used: Any, total: Any) -> float | None:
    try:
        used_f, total_f = float(used), float(total)
    except (TypeError, ValueError):
        return None
    if total_f <= 0:
        return None
    return round(used_f / total_f * 100, 1)


def iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return None


def age_days(value: Any) -> float | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    delta = datetime.now(timezone.utc) - value.astimezone(timezone.utc)
    return round(delta.total_seconds() / 86400, 1)


def uptime(seconds: Any) -> str | None:
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    out = []
    if days:
        out.append(f"{days}d")
    if hours or days:
        out.append(f"{hours}h")
    out.append(f"{minutes}m")
    return " ".join(out)
