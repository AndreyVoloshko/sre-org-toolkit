"""Local session log written by the session-end hooks. Metadata only; nothing goes over the network."""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

from . import clock
from .activity import extract_ids, git_out
from .config import DEFAULT_PREFIXES, Paths


def add_entry(paths: Paths, payload: dict, source: str, *, prefixes=None, runner=None,
              now: datetime | None = None) -> dict:
    now = now or clock.now()
    cwd = str(payload.get("cwd") or os.getcwd())
    top = git_out(["rev-parse", "--show-toplevel"], cwd, runner) if Path(cwd).is_dir() else ""
    branch = head = diff = ""
    if top:
        branch = git_out(["rev-parse", "--abbrev-ref", "HEAD"], top, runner)
        head = git_out(["rev-parse", "--short", "HEAD"], top, runner)
        diff = git_out(["diff", "--shortstat", "HEAD"], top, runner)
    entry = {
        "ts": clock.iso(now),
        "source": source,
        "session": str(payload.get("session_id") or payload.get("sessionId") or ""),
        "reason": str(payload.get("reason") or ""),
        "cwd": cwd,
        "repo": Path(top).name if top else "",
        "repo_path": top,
        "branch": branch,
        "head": head,
        "diff_stat": diff,
        "ids": extract_ids(branch, prefixes or list(DEFAULT_PREFIXES)),
    }
    paths.ensure()
    day_file = paths.worklog / f"{now.astimezone():%Y-%m-%d}.jsonl"
    with open(day_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def _day(path: Path) -> date | None:
    try:
        return datetime.strptime(path.stem, "%Y-%m-%d").date()
    except ValueError:
        return None


def read_entries(paths: Paths, since: datetime) -> list[dict]:
    if not paths.worklog.is_dir():
        return []
    entries = []
    first = (since.astimezone() - timedelta(days=1)).date()
    for f in sorted(paths.worklog.glob("*.jsonl")):
        d = _day(f)
        if d is None or d < first:
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("ts") and clock.parse_iso(e["ts"]) >= since:
                entries.append(e)
    return entries


def cleanup(paths: Paths, retention_days: int, now: datetime | None = None) -> int:
    if not paths.worklog.is_dir():
        return 0
    cutoff = ((now or clock.now()).astimezone() - timedelta(days=retention_days)).date()
    removed = 0
    for f in paths.worklog.glob("*.jsonl"):
        d = _day(f)
        if d is not None and d < cutoff:
            f.unlink()
            removed += 1
    return removed
