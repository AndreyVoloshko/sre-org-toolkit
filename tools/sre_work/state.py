"""Small local state: items skipped in the last sweep (carryover) and when that sweep happened."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime

from . import clock
from .config import Paths


def load(paths: Paths) -> dict:
    try:
        data = json.loads(paths.state.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(paths: Paths, data: dict) -> None:
    paths.ensure()
    tmp = paths.state.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, paths.state)
    if sys.platform != "win32":
        os.chmod(paths.state, 0o600)


def carryover(paths: Paths) -> list[dict]:
    items = load(paths).get("carryover", [])
    return items if isinstance(items, list) else []


def last_sweep(paths: Paths) -> datetime | None:
    value = load(paths).get("last_sweep")
    try:
        return clock.parse_iso(value) if value else None
    except ValueError:
        return None


def save_carryover(paths: Paths, items: list[dict], now: datetime | None = None) -> str:
    data = load(paths)
    data["carryover"] = items
    data["last_sweep"] = clock.iso(now or clock.now())
    _save(paths, data)
    return data["last_sweep"]
