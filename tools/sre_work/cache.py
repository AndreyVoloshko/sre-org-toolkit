"""Tiny JSON cache for stable lookups (workspace, project, user, iteration). Never holds secrets."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import clock as clock_mod


class Cache:
    def __init__(self, path: Path, clock: Callable[[], datetime] | None = None):
        self.path = Path(path)
        self.clock = clock or (lambda: clock_mod.now())

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def get(self, key: str, ttl_s: float) -> Any | None:
        entry = self._load().get(key)
        if not isinstance(entry, dict) or "ts" not in entry:
            return None
        try:
            age = (self.clock() - clock_mod.parse_iso(entry["ts"])).total_seconds()
        except ValueError:
            return None
        return entry.get("value") if 0 <= age <= ttl_s else None

    def put(self, key: str, value: Any) -> None:
        data = self._load()
        data[key] = {"ts": clock_mod.iso(self.clock()), "value": value}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            if sys.platform != "win32":
                os.chmod(self.path, 0o600)
        except OSError:
            pass  # a cache that cannot be written is only slower
