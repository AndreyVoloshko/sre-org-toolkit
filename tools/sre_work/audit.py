"""Append-only audit trail: who did what to which item. Field names only — never field text."""

from __future__ import annotations

import json
import os
import sys
from typing import Iterable

from . import clock
from .config import Paths


def record(paths: Paths, *, event: str, user: str, plan_id: str | None = None, op: str | None = None,
           target: str | None = None, item_id: str | None = None, fields: Iterable[str] = (),
           plan_sha256: str | None = None, result: str = "ok", error: str | None = None) -> None:
    entry = {
        "ts": clock.iso(clock.now()),
        "event": event,
        "user": user,
        "plan_id": plan_id,
        "op": op,
        "target": target,
        "item_id": item_id,
        "fields": list(fields),
        "plan_sha256": plan_sha256,
        "result": result,
        "error": error,
    }
    paths.ensure()
    new = not paths.audit.exists()
    with open(paths.audit, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    if new and sys.platform != "win32":
        os.chmod(paths.audit, 0o600)
