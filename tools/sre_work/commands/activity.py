"""`sre activity`, `sre worklog`, `sre carryover`, `sre redact`: local helpers for standups and sweeps."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .. import clock, state, worklog
from ..activity import collect, parse_since
from ..config import DEFAULT_PREFIXES
from ..errors import SreError, ValidationError
from ..redact import Redactor, format_summary, make_redactor
from .reads import safe

MAX_CARRYOVER = 50


def register(sub, common) -> None:
    p = sub.add_parser("activity", parents=[common], help="my commits, PRs, agent sessions and carried-over items")
    p.add_argument("--since", default="yesterday",
                   help="today, yesterday (previous working day), last-sweep, 2d, 6h or YYYY-MM-DD")
    p.add_argument("--repo", action="append", default=[], help="extra local repository to scan (repeatable)")
    p.set_defaults(func=cmd_activity)

    w = sub.add_parser("worklog", parents=[common], help="local session log (written by the session-end hook)")
    wsub = w.add_subparsers(dest="worklog_command", metavar="<action>")
    wsub.required = True
    a = wsub.add_parser("add", parents=[common], help="record one session (hook JSON on stdin); never fails")
    a.add_argument("--source", default="manual", help="claude-code, copilot-cli, …")
    a.set_defaults(func=cmd_worklog_add)
    s = wsub.add_parser("show", parents=[common], help="sessions since a time")
    s.add_argument("--since", default="today")
    s.set_defaults(func=cmd_worklog_show)

    c = sub.add_parser("carryover", parents=[common], help="items skipped in the last sweep")
    csub = c.add_subparsers(dest="carryover_command", metavar="<action>")
    csub.required = True
    cs = csub.add_parser("show", parents=[common], help="list carried-over items")
    cs.set_defaults(func=cmd_carryover_show)
    cv = csub.add_parser("save", parents=[common], help="replace the list (JSON array on stdin or a file); marks the sweep")
    cv.add_argument("--file", required=True, help="JSON file, or - for stdin")
    cv.set_defaults(func=cmd_carryover_save)

    r = sub.add_parser("redact", parents=[common], help="redact PNR and personal data from stdin")
    r.set_defaults(func=cmd_redact)


def _lines(data: dict) -> str:
    out = [f"Activity since {data['since']}"]
    out.append(f"Commits ({len(data['commits'])}):")
    out += [f"  {c['repo']} {c['sha']} {c['date'][:16].replace('T', ' ')} {c['subject']}"
            + (f" [{', '.join(c['ids'])}]" if c["ids"] else "") for c in data["commits"]] or ["  (none)"]
    out.append(f"Pull requests ({len(data['prs'])}):")
    out += [f"  {p['repo']}#{p['number']} {p['state']}{' draft' if p['draft'] else ''} \"{p['title']}\" {p['url']}"
            for p in data["prs"]] or ["  (none)"]
    out.append(f"Agent sessions ({len(data['sessions'])}):")
    out += [f"  {s['ts'][11:16]} {s['source']} {s['repo'] or s['cwd']}"
            + (f" @ {s['branch']}" if s["branch"] else "") + (f" · {s['diff_stat']}" if s["diff_stat"] else "")
            for s in data["sessions"]] or ["  (none)"]
    if data["carryover"]:
        out.append(f"Carried over from the last sweep ({len(data['carryover'])}):")
        out += [f"  - {i.get('summary', '')}" for i in data["carryover"]]
    for w in data["warnings"]:
        out.append(f"Warning: {w}")
    return "\n".join(out)


def cmd_activity(ctx, args: argparse.Namespace) -> int:
    since = parse_since(args.since, clock.now(), last_sweep=state.last_sweep(ctx.paths))
    data = collect(ctx.paths, ctx.profile, ctx.user_cfg, since, extra_repos=args.repo)
    data = safe(ctx, data)
    ctx.out.emit(data, _lines(data))
    return 0


def cmd_worklog_add(ctx, args: argparse.Namespace) -> int:
    """Called by session-end hooks: must be quick and must never break the client."""
    try:
        payload: dict = {}
        if not ctx.stdin.isatty():
            raw = ctx.stdin.read()
            if raw.strip():
                try:
                    parsed = json.loads(raw)
                    payload = parsed if isinstance(parsed, dict) else {}
                except ValueError as e:
                    ctx.out.info(f"sre worklog: ignoring hook input that is not JSON ({e})")
        try:
            prefixes = ctx.profile.id_prefixes()
            retention = ctx.profile.limits.retention_days
        except SreError:
            prefixes, retention = list(DEFAULT_PREFIXES), 14
        worklog.add_entry(ctx.paths, payload, args.source, prefixes=prefixes)
        worklog.cleanup(ctx.paths, retention)
    except Exception as e:  # noqa: BLE001 — a hook must not fail the session
        ctx.out.info(f"sre worklog: entry not recorded ({type(e).__name__}: {e})")
    return 0


def cmd_worklog_show(ctx, args: argparse.Namespace) -> int:
    since = parse_since(args.since, clock.now(), last_sweep=state.last_sweep(ctx.paths))
    entries = safe(ctx, worklog.read_entries(ctx.paths, since))
    text = "\n".join(f"{e['ts']} {e['source']} {e['repo'] or e['cwd']} {e['branch']} {e['diff_stat']}".rstrip()
                     for e in entries) or "(no sessions)"
    ctx.out.emit({"since": clock.iso(since), "sessions": entries}, text)
    return 0


def cmd_carryover_show(ctx, args: argparse.Namespace) -> int:
    items = state.carryover(ctx.paths)
    last = state.last_sweep(ctx.paths)
    text = "\n".join(f"- {i.get('summary', '')}" for i in items) or "(nothing carried over)"
    ctx.out.emit({"items": items, "last_sweep": clock.iso(last) if last else None}, text)
    return 0


def cmd_carryover_save(ctx, args: argparse.Namespace) -> int:
    raw = ctx.stdin.read() if args.file == "-" else Path(args.file).expanduser().read_text(encoding="utf-8")
    try:
        items = json.loads(raw)
    except ValueError as e:
        raise ValidationError(f"carryover is not valid JSON: {e}") from e
    if not isinstance(items, list) or not all(isinstance(i, dict) and isinstance(i.get("summary"), str)
                                              and i["summary"].strip() for i in items):
        raise ValidationError("carryover must be a JSON array of objects with a non-empty `summary`")
    if len(items) > MAX_CARRYOVER:
        raise ValidationError(f"at most {MAX_CARRYOVER} carried-over items")
    clean = ctx.redactor.redact_obj(items)[0]
    last = state.save_carryover(ctx.paths, clean)
    ctx.out.emit({"items": clean, "last_sweep": last}, f"Saved {len(clean)} item(s) for the next sweep.")
    return 0


def cmd_redact(ctx, args: argparse.Namespace) -> int:
    try:
        redactor = make_redactor(ctx.profile)
    except SreError:
        redactor = Redactor(id_prefixes=DEFAULT_PREFIXES)
    text, counts = redactor.redact(ctx.stdin.read())
    if ctx.out.json_mode:
        ctx.out.emit({"text": text, "redactions": dict(counts)})
    else:
        ctx.out.stdout.write(text)
        ctx.out.info(f"redactions: {format_summary(counts)}")
    return 0
