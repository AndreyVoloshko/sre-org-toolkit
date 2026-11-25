"""`sre snow mine|get`: read-only ServiceNow. Output is always redacted."""

from __future__ import annotations

import argparse

from .. import clock, state
from ..activity import parse_since
from ..adapters.servicenow import ServiceNow
from ..errors import ValidationError
from ..output import table


def register(sub, common) -> None:
    p = sub.add_parser("snow", parents=[common], help="ServiceNow incidents (read-only, optional)")
    ssub = p.add_subparsers(dest="snow_command", metavar="<action>")
    ssub.required = True
    m = ssub.add_parser("mine", parents=[common], help="the team's incidents updated since a time")
    m.add_argument("--since", default="1d", help="today, yesterday, 1d, 6h, last-sweep or YYYY-MM-DD (default 1d)")
    m.set_defaults(func=cmd_mine)
    g = ssub.add_parser("get", parents=[common], help="an incident, problem or change by number")
    g.add_argument("number", help="INC…, PRB… or CHG…")
    g.set_defaults(func=cmd_get)


def _snow(ctx) -> ServiceNow:
    p = ctx.profile
    if not p.servicenow.enabled:
        raise ValidationError("ServiceNow is not enabled in the profile",
                              hint="Paste the incident text into the chat instead, or set [servicenow] enabled = true "
                                   "once your account can reach the Table API.")
    p.require_configured(["servicenow.instance", "servicenow.assignment_group"])
    return ServiceNow(p, ctx.creds, ctx.http)


def cmd_get(ctx, args: argparse.Namespace) -> int:
    inc = ctx.redactor.redact_obj(_snow(ctx).get(args.number))[0]
    lines = [f"{inc['number']} · {inc['priority']} · {inc['state']} · {inc['short_description']}",
             f"CI: {inc['ci'] or '-'} · group: {inc['group'] or '-'} · assigned: {inc['assigned_to'] or '-'} · "
             f"opened {inc['opened_at'] or '-'} · resolved {inc['resolved_at'] or '-'}", inc["url"]]
    if inc["description"]:
        lines += ["", inc["description"]]
    if inc["close_notes"]:
        lines += ["", f"Close notes: {inc['close_notes']}"]
    ctx.out.emit({"incident": inc}, "\n".join(lines))
    return 0


def cmd_mine(ctx, args: argparse.Namespace) -> int:
    since = parse_since(args.since, clock.now(), last_sweep=state.last_sweep(ctx.paths))
    rows = ctx.redactor.redact_obj(_snow(ctx).mine(since))[0]
    text = table(["NUMBER", "PRIORITY", "STATE", "SHORT DESCRIPTION", "UPDATED"],
                 [[r["number"], r["priority"], r["state"], r["short_description"], r["updated"]] for r in rows],
                 max_widths={3: 70}) if rows else f"No incidents for {ctx.profile.servicenow.assignment_group} since {since:%Y-%m-%d %H:%M}."
    ctx.out.emit({"since": since.isoformat(), "incidents": rows}, text)
    return 0
