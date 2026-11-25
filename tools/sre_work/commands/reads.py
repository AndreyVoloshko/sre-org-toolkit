"""Read commands: whoami, search, get, mine, iteration, discover. No approvals needed."""

from __future__ import annotations

import argparse

from ..adapters.base import SearchQuery
from ..model import ITEM_TYPES
from ..output import table

READ_KEYS = ["rally.base_url", "rally.workspace", "rally.project"]


def register(sub, common) -> None:
    p = sub.add_parser("whoami", parents=[common], help="who the read-only key belongs to; workspace and project")
    p.set_defaults(func=cmd_whoami)

    p = sub.add_parser("search", parents=[common], help="find open items by text, service, state, type")
    p.add_argument("--text", help="words from the title, or an ID like US1234")
    p.add_argument("--service", help="one of the profile services")
    p.add_argument("--state", help="workflow state or alias (done, wip, …)")
    p.add_argument("--type", choices=ITEM_TYPES)
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--include-done", action="store_true", help="also finished items")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("get", parents=[common], help="one item: fields, children, latest comments")
    p.add_argument("id", help="FormattedID, e.g. US1234")
    p.set_defaults(func=cmd_get)

    p = sub.add_parser("mine", parents=[common], help="my open items")
    p.add_argument("--state", help="only this state")
    p.add_argument("--iteration", choices=["current", "next", "previous", "any"], default="any")
    p.set_defaults(func=cmd_mine)

    p = sub.add_parser("iteration", parents=[common], help="the project's iteration: items and blockers")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--current", action="store_const", dest="which", const="current")
    g.add_argument("--next", action="store_const", dest="which", const="next")
    g.add_argument("--previous", action="store_const", dest="which", const="previous")
    p.set_defaults(func=cmd_iteration, which="current")

    p = sub.add_parser("discover", parents=[common],
                       help="list the workspace's ID prefixes, states, tags and FEAs/TFs (to fill in the profile)")
    p.add_argument("--workspaces", action="store_true", help="list workspaces your key can see")
    p.add_argument("--projects", action="store_true", help="list projects in the workspace")
    p.set_defaults(func=cmd_discover)


def _ready(ctx) -> None:
    ctx.profile.require_configured(READ_KEYS)
    ctx.creds.require("rally.ro", "read from Rally")


def safe(ctx, data):
    """Redact read output before it reaches the agent (profile: redaction.redact_reads)."""
    if ctx.profile.redaction.redact_reads:
        return ctx.redactor.redact_obj(data)[0]
    return data


def items_table(items: list[dict]) -> str:
    if not items:
        return "(no items)"
    rows = [[i["id"], i["state"], i["title"], i["owner"], i["iteration"],
             ("blocked: " + i["blocked_reason"]) if i["blocked"] else ""] for i in items]
    return table(["ID", "STATE", "TITLE", "OWNER", "ITERATION", "BLOCKED"], rows,
                 max_widths={2: 60, 3: 20, 5: 40})


def cmd_whoami(ctx, args: argparse.Namespace) -> int:
    _ready(ctx)
    t = ctx.tracker
    data = {"user": t.whoami().to_dict(), "workspace": t.workspace_info(), "project": t.project_info(),
            "profile": str(ctx.profile.path)}
    u = data["user"]
    ctx.out.emit(data, f"You are {u['display_name']} ({u['username']}) · workspace {data['workspace']['name']} · "
                       f"project {data['project']['name']}")
    return 0


def cmd_search(ctx, args: argparse.Namespace) -> int:
    _ready(ctx)
    q = SearchQuery(text=args.text, service=args.service, state=args.state, type=args.type, limit=args.limit,
                    include_done=args.include_done)
    items = safe(ctx, [i.to_dict() for i in ctx.tracker.search(q)])
    ctx.out.emit({"items": items}, items_table(items))
    return 0


def cmd_mine(ctx, args: argparse.Namespace) -> int:
    _ready(ctx)
    items = safe(ctx, [i.to_dict() for i in ctx.tracker.my_items(state=args.state, iteration=args.iteration)])
    ctx.out.emit({"items": items}, items_table(items))
    return 0


def cmd_get(ctx, args: argparse.Namespace) -> int:
    _ready(ctx)
    item = safe(ctx, ctx.tracker.get(args.id).to_dict())
    meta = [f"owner: {item['owner'] or '-'}", f"iteration: {item['iteration'] or '-'}"]
    if item["parent"]:
        meta.append(f"parent: {item['parent']}")
    if item["tags"]:
        meta.append(f"tags: {', '.join(item['tags'])}")
    if item["estimate"] is not None:
        meta.append(f"estimate: {item['estimate']:g}")
    lines = [f"{item['id']} · {item['type']} · {item['state']} · {item['title']}", " · ".join(meta), item["url"]]
    if item["blocked"]:
        lines.append(f"blocked: {item['blocked_reason'] or '(no reason)'}")
    if item["description"]:
        lines += ["", item["description"]]
    if item["children"]:
        lines += ["", "Children:"]
        lines += [f"  {c['id']} {c['type']} {c['state']} — {c['title']} ({c['owner'] or '-'})" for c in item["children"]]
    if item["discussion"]:
        lines += ["", "Latest comments:"]
        lines += [f"  {d['date'][:10]} {d['author']}: {d['text']}" for d in item["discussion"]]
    ctx.out.emit({"item": item}, "\n".join(lines))
    return 0


def cmd_iteration(ctx, args: argparse.Namespace) -> int:
    _ready(ctx)
    it = ctx.tracker.iteration(args.which)
    if it is None:
        ctx.out.emit({"iteration": None}, f"No {args.which} iteration in project {ctx.profile.rally.project}.")
        return 0
    data = safe(ctx, it.to_dict())
    blocked = [i for i in data["items"] if i["blocked"]]
    lines = [f"{data['name']} · {data['start'][:10]} → {data['end'][:10]} · {len(data['items'])} items, "
             f"{len(blocked)} blocked", items_table(data["items"])]
    if blocked:
        lines += ["", "Blockers:"]
        lines += [f"  {i['id']} {i['title']} — blocked: {i['blocked_reason'] or '(no reason)'}" for i in blocked]
    ctx.out.emit({"iteration": data}, "\n".join(lines))
    return 0


def cmd_discover(ctx, args: argparse.Namespace) -> int:
    p = ctx.profile
    p.require_configured(["rally.base_url"])
    ctx.creds.require("rally.ro", "read from Rally")
    t = ctx.tracker
    missing = set(p.placeholders())
    if args.workspaces or "rally.workspace" in missing:
        rows = t.list_workspaces()
        text = table(["WORKSPACE", "REF", "STATE"], [[w["name"], w["ref"], w["state"]] for w in rows])
        if "rally.workspace" in missing:
            text += "\n\nSet rally.workspace in the profile to one of these names, then run `sre discover` again."
        ctx.out.emit({"workspaces": rows}, text)
        return 0
    if args.projects or "rally.project" in missing:
        rows = t.list_projects()
        text = table(["PROJECT", "REF", "STATE"], [[x["name"], x["ref"], x["state"]] for x in rows])
        if "rally.project" in missing:
            text += "\n\nSet rally.project in the profile, then run `sre discover` again."
        ctx.out.emit({"projects": rows}, text)
        return 0
    d = t.discover()
    ctx.out.emit(d, _discover_text(d))
    return 0


def _discover_text(d: dict) -> str:
    lines = [f"Workspace {d['workspace']['name']} ({d['workspace']['ref']}) · project {d['project']['name']} "
             f"({d['project']['ref']}) · you are {d['user']['display_name']}", "",
             "ID prefixes — paste into [rally.types]:"]
    for t in d["types"]:
        note = "   # lowest portfolio level: stories attach here" if t.get("lowest_portfolio") else ""
        lines.append(f'{t["prefix"]} = "{t["type_path"]}"{note}')
    lines += ["", "Workflow states — use in [states.*]:"]
    for tp, fields in d["states"].items():
        for f, values in fields.items():
            lines.append(f"  {tp}.{f}: {', '.join(values)}")
    lines += ["", f"Tags in the workspace ({len(d['tags'])}): {', '.join(d['tags'][:60])}"
              + (" …" if len(d["tags"]) > 60 else "")]
    lines += ["", "Portfolio items in the project — candidates for [[parents]]:"]
    rows = [[x["id"], x["name"], x["type_path"].split("/")[-1], x["state"], x["parent"],
             "yes" if x["lowest_portfolio"] else ""] for x in d["portfolio"]]
    lines.append(table(["ID", "NAME", "TYPE", "STATE", "PARENT", "OWNS STORIES"], rows, max_widths={1: 50})
                 if rows else "  (none)")
    lines += ["", f"Current iteration: {d['iteration'] or 'none'}"]
    return "\n".join(lines)
