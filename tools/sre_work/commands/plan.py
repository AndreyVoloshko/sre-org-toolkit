"""`sre plan …` prepares writes (nothing reaches Rally); `sre apply <id>` is the only command that writes."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from .. import audit, clock
from ..confirm import confirm_apply
from ..errors import SreError, ValidationError
from ..model import Change, Draft, PlanInput, branch_name, parse_change, parse_plan_input
from ..output import table
from ..plans import PlanStore, describe_change, render_preview
from .reads import READ_KEYS

WRITE_KEYS = READ_KEYS + ["services"]


def register(sub, common) -> None:
    plan = sub.add_parser("plan", parents=[common], help="prepare a write: validate, redact, preview (writes nothing)")
    psub = plan.add_subparsers(dest="plan_command", metavar="<action>")
    psub.required = True
    c = psub.add_parser("create", parents=[common], help="plan new items (and updates) from drafts JSON")
    c.add_argument("--file", required=True, help="drafts JSON file, or - to read stdin")
    c.set_defaults(func=cmd_plan_create)

    u = psub.add_parser("update", parents=[common], help="plan a change to one item")
    u.add_argument("id", help="FormattedID, e.g. US1234")
    u.add_argument("--state", help="new state or alias (done, wip, …)")
    u.add_argument("--block", metavar="REASON", help="mark blocked; a reason is required")
    u.add_argument("--unblock", action="store_true")
    u.add_argument("--comment", help="add a Discussion comment")
    u.add_argument("--link-pr", metavar="URL", help="link a pull request")
    u.add_argument("--pr-title", help="title for the linked pull request")
    u.set_defaults(func=cmd_plan_update)

    s = psub.add_parser("show", parents=[common], help="show a plan's preview again")
    s.add_argument("plan_id")
    s.set_defaults(func=cmd_plan_show)

    a = sub.add_parser("apply", parents=[common], help="execute an approved plan — the only command that writes")
    a.add_argument("plan_id")
    a.set_defaults(func=cmd_apply)


def _store(ctx) -> PlanStore:
    return PlanStore(ctx.paths, ctx.creds.plan_key, ttl_minutes=ctx.profile.limits.plan_ttl_minutes)


def _read_input(ctx, source: str):
    if source == "-":
        raw = ctx.stdin.read()
    else:
        path = Path(source).expanduser()
        if not path.is_file():
            raise ValidationError(f"drafts file not found: {path}")
        raw = path.read_text(encoding="utf-8")
    try:
        return json.loads(raw)
    except ValueError as e:
        raise ValidationError(f"the drafts are not valid JSON: {e}",
                              hint="Pass one JSON object with a `create` (or `items`) and/or `update` list.") from e


def cmd_plan_create(ctx, args: argparse.Namespace) -> int:
    ctx.profile.require_configured(WRITE_KEYS)
    data = _read_input(ctx, args.file)
    return _make_plan(ctx, parse_plan_input(data, ctx.profile))


def cmd_plan_update(ctx, args: argparse.Namespace) -> int:
    ctx.profile.require_configured(READ_KEYS)
    fields = {"state": args.state, "block": args.block, "unblock": args.unblock, "comment": args.comment,
              "pr_url": args.link_pr, "pr_title": args.pr_title}
    change = parse_change(args.id, fields, ctx.profile)
    return _make_plan(ctx, PlanInput(creates=[], updates=[(args.id.strip().upper(), change)]))


def _make_plan(ctx, plan_input: PlanInput) -> int:
    ctx.creds.require("rally.ro", "read from Rally")
    t, red = ctx.tracker, ctx.redactor
    me = t.whoami()
    ops: list[dict] = []
    duplicates: list[dict] = []
    warnings: list[str] = []
    counts: Counter = Counter()
    for draft in plan_input.creates:
        clean, c = red.redact_obj(draft.to_dict())
        counts.update(c)
        draft = Draft.from_dict(clean)
        op = t.plan_create(draft)
        index = len(ops) + 1
        duplicates += [{"op": index, **d} for d in t.find_duplicates(draft)]
        warnings += [f"#{index}: {w}" for w in op.pop("warnings", [])]
        ops.append(op)
    for item_id, change in plan_input.updates:
        clean, c = red.redact_obj(change.to_dict())
        counts.update(c)
        op = t.plan_update(item_id, Change.from_dict(clean))
        index = len(ops) + 1
        warnings += [f"#{index}: {w}" for w in op.pop("warnings", [])]
        if op.get("not_mine"):
            warnings.append(f"#{index}: {item_id} belongs to {op.get('owner_name') or 'someone else'}")
        ops.append(op)
    # Text that came from Rally (titles, parent names) is redacted too, so the second pass in apply is clean.
    cleaned_ops = []
    for op in ops:
        clean, c = red.redact_obj(op)
        counts.update(c)
        cleaned_ops.append(clean)
    store = _store(ctx)
    store.cleanup(ctx.profile.limits.retention_days)
    plan = store.create(author=me.to_dict(), tracker=t.name,
                        scope={"workspace": t.workspace_ref(), "project": t.project_ref()},
                        operations=cleaned_ops, duplicates=duplicates, warnings=warnings, redactions=dict(counts))
    preview = render_preview(plan, clock.now())
    ctx.out.emit({"plan_id": plan.id, "expires_at": plan.expires_at, "operations": plan.operations,
                  "duplicates": plan.duplicates, "warnings": plan.warnings, "redactions": plan.redactions,
                  "preview": preview}, preview)
    return 0


def cmd_plan_show(ctx, args: argparse.Namespace) -> int:
    plan = _store(ctx).load(args.plan_id)
    text = render_preview(plan, clock.now())
    if plan.status != "pending":
        text += f"\nstatus: {plan.status}" + (f" at {plan.applied_at}" if plan.applied_at else "")
        if plan.results:
            text += "\n" + _results_table(plan.operations, plan.results, ctx.profile)
    ctx.out.emit({"plan": plan.__dict__, "preview": text}, text)
    return 0


def _results_table(operations: list[dict], results: list[dict], profile) -> str:
    rows = []
    for i, op in enumerate(operations, 1):
        r = results[i - 1] if i - 1 < len(results) else None
        if r is None:
            what = f"create {op['item']['type']}: {op['item']['title']}" if op["op"] == "create" \
                else f"update {op['target']}: {describe_change(op)}"
            rows.append([i, "not run", "", what, ""])
            continue
        if not r["ok"]:
            rows.append([i, "failed", r.get("id") or "", r["error"]["message"], ""])
            continue
        if op["op"] == "create":
            branch = branch_name(r["id"], r.get("title", ""), profile.conventions.get("branch", "{id}-{slug}"))
            rows.append([i, "created", r["id"], r.get("title", ""), f"{r.get('url', '')}  branch: {branch}"])
        else:
            rows.append([i, "updated", r["id"], describe_change(op), r.get("url", "")])
    return table(["#", "RESULT", "ID", "TITLE / CHANGE", "LINK"], rows, max_widths={3: 60})


def cmd_apply(ctx, args: argparse.Namespace) -> int:
    p = ctx.profile
    p.require_configured(READ_KEYS)
    store = _store(ctx)
    store.load(args.plan_id)  # fail fast on a bad id before taking the lock
    with store.lock(args.plan_id):
        plan = store.load(args.plan_id)
        t = ctx.tracker
        me = t.whoami(write_key=True)
        store.verify(plan, user_ref=me.ref, redactor=ctx.redactor, max_ops=p.limits.max_items_per_plan)
        dialog = ctx.user_cfg.apply_dialog if ctx.user_cfg.apply_dialog is not None else p.safety.apply_dialog
        confirm_apply(plan, enabled=dialog)
        store.mark(plan, "applying")
        results: list[dict] = []
        status, exit_code, failure = "applied", 0, None
        for i, op in enumerate(plan.operations, 1):
            try:
                res = t.apply(op)
            except SreError as e:  # adapter failure outside a step: record it like an API error
                res = {"ok": False, "op": op["op"], "actions": [], "id": op.get("target"),
                       "error": {"code": e.code, "message": e.message, "exit_code": e.exit_code, "hint": e.hint}}
            except Exception as e:  # noqa: BLE001 — never leave a plan stuck in "applying" without results
                res = {"ok": False, "op": op["op"], "actions": [], "id": op.get("target"),
                       "error": {"code": "internal", "message": f"{type(e).__name__}: {e}", "exit_code": 1,
                                 "hint": "Check Rally for this item before planning it again."}}
            results.append(res)
            for action in res.get("actions") or [{"action": op["op"], "ok": res["ok"], "fields": []}]:
                audit.record(ctx.paths, event=f"apply.{action['action']}", user=me.username, plan_id=plan.id,
                             op=op["op"], target=op.get("target") or op["item"]["type"], item_id=res.get("id"),
                             fields=action.get("fields", []), plan_sha256=plan.ops_sha256,
                             result="ok" if action["ok"] else "error",
                             error=None if action["ok"] else (res.get("error") or {}).get("code"))
            if not res["ok"]:
                done_before = any(r["ok"] for r in results[:-1]) or any(a["ok"] for a in res.get("actions", []))
                status = "partial" if done_before else "failed"
                exit_code = res["error"]["exit_code"]
                failure = res["error"]
                break
        store.mark(plan, status, results)
    not_run = list(range(len(results) + 1, len(plan.operations) + 1))
    done = sum(1 for r in results if r["ok"])
    if status == "applied":
        head = f"Applied plan {plan.id} · {done} of {len(plan.operations)} operations"
    else:
        head = (f"Plan {plan.id} {'partly applied' if status == 'partial' else 'failed'}: {done} of "
                f"{len(plan.operations)} operations done; stopped at #{len(results)}")
    text = head + "\n" + _results_table(plan.operations, results, p)
    if failure:
        text += f"\nerror: {failure['message']}"
        if failure.get("hint"):
            text += f"\nhint: {failure['hint']}"
        text += "\nCreate a new plan for the operations that did not run."
    ctx.out.emit({"plan_id": plan.id, "status": status, "results": results, "not_run": not_run}, text)
    return exit_code
