"""`sre doctor`: checks the setup end to end and says what to fix. Read-only, safe to run any time."""

from __future__ import annotations

import json
import os
import platform
import shlex
import shutil
import stat
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from .clients import install_drift
from .config import PLACEHOLDER, toolkit_root
from .credentials import describe_backend
from .errors import ApiError, AuthError, SreError, ValidationError
from .updates import upstream_status

MARK = {"ok": "✓", "warn": "!", "fail": "✗", "skip": "–"}
BLOCKING = ("rally.base_url", "rally.workspace", "rally.project", "services")
RALLY_CHECKS = ("workspace", "types", "states", "tags", "service_field", "done_criteria_field", "pull_request",
                "discussion", "required_fields", "parents", "iteration")
COVERED = {
    "Name", "Description", "Project", "Owner", "Iteration", "Tags", "PlanEstimate", "Estimate", "ScheduleState",
    "State", "WorkProduct", "PortfolioItem", "Parent", "Requirement", "Blocked", "BlockedReason", "Workspace",
    "Subscription", "ObjectID", "ObjectUUID", "FormattedID", "CreationDate", "LastUpdateDate", "VersionId",
    "CreatedBy", "DragAndDropRank", "Rank", "FlowState", "FlowStateChangedDate", "Ready", "Notes",
}
ITEM_TYPES = (("story", "HierarchicalRequirement"), ("defect", "Defect"), ("task", "Task"))


@dataclass
class Check:
    name: str
    status: str
    detail: str
    hint: str = ""
    code: int = 0


def _code(e: SreError) -> int:
    return e.exit_code if isinstance(e, (ValidationError, AuthError, ApiError)) else 4


def run(ctx, offline: bool = False) -> list[Check]:
    checks: list[Check] = []

    def add(name: str, status: str, detail: str, hint: str = "", code: int = 0) -> None:
        checks.append(Check(name, status, detail, hint, code if status == "fail" else 0))

    # --- local ----------------------------------------------------------------------
    add("python", "ok", f"{platform.python_version()} ({sys.executable})")
    pinned = ctx.user_cfg.python
    if pinned and not Path(pinned).exists():
        add("pinned_python", "warn", f"the interpreter written into the skills is gone: {pinned}",
            "Rerun install.py with a current python3.")
    home = ctx.paths.home
    if home.is_dir() and sys.platform != "win32":
        mode = stat.S_IMODE(home.stat().st_mode)
        add("home", "ok" if not mode & 0o077 else "warn", f"{home} (mode {mode:o})",
            "" if not mode & 0o077 else f"chmod 700 {home}")
    else:
        add("home", "ok" if home.is_dir() else "warn", str(home), "" if home.is_dir() else "Run install.py.")

    profile = None
    try:
        profile = ctx.profile
    except SreError as e:
        add("profile", "fail", "; ".join([e.message] + e.details), e.hint or "", 2)
    blocking: list[str] = []
    if profile:
        placeholders = profile.placeholders()
        blocking = [x for x in placeholders if x.startswith(BLOCKING)]
        if blocking:
            add("profile", "fail", f"{profile.path}: not filled in: {', '.join(placeholders)}",
                "Fill these in; `sre discover` lists the real names from Rally.", 2)
        elif placeholders:
            add("profile", "warn", f"{profile.path}: optional values not filled in: {', '.join(placeholders)}",
                "Parents and ServiceNow can wait; the rest works.")
        else:
            add("profile", "ok", str(profile.path))

    backend = ctx.creds.backend
    detail = describe_backend(backend)
    if backend.name == "file" and getattr(backend, "path", None) and Path(backend.path).exists() \
            and sys.platform != "win32":
        mode = stat.S_IMODE(Path(backend.path).stat().st_mode)
        if mode & 0o077:
            add("credentials", "warn", f"{backend.path} has mode {mode:o}", f"chmod 600 {backend.path}")
        else:
            add("credentials", "ok", detail)
    elif backend.name == "file":
        add("credentials", "ok", f"{getattr(backend, 'path', '')} (not created yet)")
    else:
        add("credentials", "ok", detail)

    # --- Rally ----------------------------------------------------------------------
    rally_scope_ready = bool(profile) and not any(x.startswith(("rally.base_url", "rally.workspace", "rally.project"))
                                                  for x in blocking)
    online = not offline and rally_scope_ready
    ro_source = ctx.creds.source("rally.ro")
    rw_source = ctx.creds.source("rally.rw")
    me = None
    t = ctx.tracker if online and ro_source else None
    if not ro_source:
        add("rally.ro", "fail", "the read-only key is not set", "Run `sre auth` in your own terminal.", 3)
    elif not online:
        add("rally.ro", "skip", f"set ({ro_source}); not checked" + (" offline" if offline else ""))
    else:
        try:
            me = t.whoami()
            add("rally.ro", "ok", f"valid — {me.display_name} ({me.username}), from {ro_source}")
        except SreError as e:
            add("rally.ro", "fail", e.message, e.hint or "Store a new key with `sre auth`.", _code(e))
    if not rw_source:
        add("rally.rw", "warn", "the full-access key is not set: `sre apply` cannot write",
            "Run `sre auth set rally.rw` in your own terminal.")
    elif not online or me is None:
        add("rally.rw", "skip", f"set ({rw_source}); not checked")
    else:
        try:
            rw_user = t.whoami(write_key=True)
            if rw_user.ref != me.ref:
                add("rally.rw", "warn", f"belongs to {rw_user.display_name}, the read-only key to {me.display_name}",
                    "Both keys must be yours; plans are refused when the owners differ.")
            else:
                add("rally.rw", "ok", f"valid — same user, from {rw_source}")
        except SreError as e:
            add("rally.rw", "fail", e.message, e.hint or "Store a new key with `sre auth set rally.rw`.", _code(e))

    if t is not None and me is not None:
        _rally_checks(t, profile, add)
    else:
        reason = "offline" if offline else "needs a filled-in profile and a valid read-only key"
        for name in RALLY_CHECKS:
            add(name, "skip", reason)

    # --- tools ----------------------------------------------------------------------
    git = shutil.which("git")
    add("git", "ok" if git else "warn", git or "git is not installed", "" if git else "Install git.")
    gh = shutil.which("gh")
    host = profile.github.host if profile else "github.com"
    if not gh:
        add("gh", "warn", "GitHub CLI is not installed: PRs are left out of standups and sweeps",
            "Install gh, then `gh auth login`.")
    elif offline:
        add("gh", "skip", f"{gh}; sign-in not checked offline")
    else:
        try:
            proc = subprocess.run(["gh", "auth", "status", "--hostname", host], capture_output=True, text=True,
                                  timeout=20)
            ok = proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        add("gh", "ok" if ok else "warn", f"signed in to {host}" if ok else f"not signed in to {host}",
            "" if ok else f"gh auth login --hostname {host}")

    if not profile or not profile.servicenow.enabled:
        add("servicenow", "skip", "disabled in the profile — incidents are pasted as text")
    elif offline or any(x.startswith("servicenow.") for x in (profile.placeholders() if profile else [])):
        add("servicenow", "skip", "not checked" + (" offline" if offline else ": instance not filled in"))
    else:
        from .adapters.servicenow import ServiceNow

        try:
            ServiceNow(profile, ctx.creds, ctx.http).ping()
            add("servicenow", "ok", f"Table API reachable at {profile.servicenow.instance}")
        except SreError as e:
            add("servicenow", "fail", e.message, e.hint or "Check the ServiceNow credentials with `sre auth`.",
                _code(e))

    add(*_clients(ctx))
    if offline:
        add("updates", "skip", "not checked offline")
    else:
        add("updates", *upstream_status(toolkit_root(), ctx.user_cfg.python or sys.executable))
    return checks


def _rally_checks(t, p, add) -> None:
    try:
        ws, pj = t.workspace_info(), t.project_info()
        add("workspace", "ok", f"{ws['name']} ({ws['ref']}) · project {pj['name']} ({pj['ref']})")
    except SreError as e:
        add("workspace", "fail", e.message, e.hint or "", _code(e))
        for name in RALLY_CHECKS[1:]:
            add(name, "skip", "needs the workspace and project")
        return

    attrs_cache: dict[str, dict] = {}

    def attrs(type_path: str) -> dict:
        if type_path not in attrs_cache:
            attrs_cache[type_path] = t.attributes(type_path)
        return attrs_cache[type_path]

    def guarded(name: str, fn) -> None:
        try:
            fn()
        except SreError as e:
            add(name, "fail", e.message, e.hint or "", _code(e))

    def types() -> None:
        defs = {d["prefix"].upper(): d["type_path"] for d in t.type_definitions()}
        problems = []
        for prefix, tp in p.rally.types.items():
            actual = defs.get(prefix.upper())
            if actual is None:
                problems.append(f"{prefix} is not an ID prefix in this workspace")
            elif actual.lower() != tp.lower():
                problems.append(f"{prefix} is {actual} in Rally; the profile says {tp}")
        if problems:
            add("types", "warn", "; ".join(problems), "Run `sre discover` and copy its [rally.types] block.")
        else:
            add("types", "ok", f"{len(p.rally.types)} ID prefixes match: {', '.join(p.rally.types)}")

    def states() -> None:
        problems = []
        for item_type, tp in ITEM_TYPES:
            st = p.states[item_type]
            a = attrs(tp)
            if st.field not in a:
                problems.append(f"{tp}.{st.field} does not exist")
                continue
            allowed = a[st.field]["allowed"]
            missing = [v for v in st.values if allowed and v not in allowed]
            if missing:
                problems.append(f"{tp}.{st.field}: {', '.join(missing)} not allowed (Rally has {', '.join(allowed)})")
        if problems:
            add("states", "warn", "; ".join(problems), "Copy the values `sre discover` prints into [states.*].")
        else:
            add("states", "ok", "workflow states match Rally")

    def tags() -> None:
        names = list(p.tags)
        if p.rally.service_mode == "tag":
            names += [p.rally.service_tag_prefix + s for s in p.services if not PLACEHOLDER.match(s)]
        existing = {n.lower() for n in t.tag_names()}
        missing = [n for n in names if n.lower() not in existing]
        if missing:
            add("tags", "fail", f"missing in Rally: {', '.join(missing)}",
                "Create these tags in Rally (the toolkit never creates tags) or remove them from the profile.", 2)
        else:
            add("tags", "ok", f"{len(names)} tags exist")

    def service_field() -> None:
        if p.rally.service_mode != "field":
            add("service_field", "ok" if p.rally.service_mode == "tag" else "skip",
                f"services are marked with {'tags' if p.rally.service_mode == 'tag' else 'nothing'}")
            return
        a = attrs("HierarchicalRequirement").get(p.rally.service_field)
        if not a:
            add("service_field", "fail", f"{p.rally.service_field} is not a story field",
                "Check rally.service.field (custom fields start with c_).", 2)
            return
        unknown = [s for s in p.services if a["allowed"] and s not in a["allowed"]]
        add("service_field", "warn" if unknown else "ok",
            f"not allowed values: {', '.join(unknown)}" if unknown else f"{p.rally.service_field} accepts every service",
            "Align profile services with the field's values." if unknown else "")

    def done_field() -> None:
        f = p.rally.done_criteria_field
        if not f:
            add("done_criteria_field", "ok", "criteria go into the Description")
        elif f in attrs("HierarchicalRequirement"):
            add("done_criteria_field", "ok", f"{f} exists")
        else:
            add("done_criteria_field", "fail", f"{f} is not a story field", "Fix rally.fields.done_criteria.", 2)

    def pull_request() -> None:
        if p.rally.pr_mode != "connection":
            add("pull_request", "ok", "PR links go to the Discussion")
            return
        try:
            names = set(attrs("PullRequest"))
        except ApiError:
            add("pull_request", "warn", "this workspace has no PullRequest type",
                'Set [rally.pull_request] mode = "discussion".')
            return
        problems = []
        for configured in p.rally.pr_fields.values():
            if configured in names:
                continue
            exact = [n for n in names if n.lower() == configured.lower()]
            problems.append(f"{configured} → use {exact[0]}" if exact else f"{configured} is not a PullRequest field")
        if problems:
            add("pull_request", "warn", "; ".join(problems), "Fix the field names in [rally.pull_request].")
        else:
            add("pull_request", "ok", "PullRequest fields match")

    def discussion() -> None:
        names = set(attrs("ConversationPost"))
        missing = [f for f in ("Artifact", "Text") if f not in names]
        add("discussion", "warn" if missing else "ok",
            f"ConversationPost lacks {', '.join(missing)}" if missing else "comments go to Discussion")

    def required_fields() -> None:
        missing = []
        for item_type, tp in ITEM_TYPES:
            defaults = p.rally.defaults.get(item_type, {})
            for name, a in attrs(tp).items():
                if not a["required"] or a.get("read_only") or name in COVERED or name in defaults:
                    continue
                if name in (p.rally.service_field, p.rally.done_criteria_field):
                    continue
                missing.append(f"{tp}.{name}")
        if missing:
            add("required_fields", "warn", f"required in Rally but not set by the toolkit: {', '.join(missing)}",
                "Add constant values under [rally.defaults.<story|defect|task>] in the profile.")
        else:
            add("required_fields", "ok", "every required field is covered")

    def parents() -> None:
        real = p.real_parents()
        if not real:
            add("parents", "warn", "no key parents (FEAs/TFs) in the profile yet",
                "Run `sre discover` and add [[parents]] entries.")
            return
        defs = t.type_definitions()
        lowest = {d["type_path"].lower() for d in defs if d.get("lowest_portfolio")}
        problems, found = [], []
        for parent in real:
            try:
                tp, obj = t.lookup(parent.id)
            except SreError as e:
                problems.append(f"{parent.id}: {e.message}")
                continue
            if tp.lower().startswith("portfolioitem/") and lowest and tp.lower() not in lowest:
                problems.append(f"{parent.id} is a {tp}; stories attach only to the lowest portfolio level")
            else:
                found.append(f"{parent.id} {obj.get('Name', '')}")
        if problems:
            add("parents", "warn", "; ".join(problems), "Use the lowest portfolio items (see `sre discover`).")
        else:
            add("parents", "ok", "; ".join(found))

    def iteration() -> None:
        it = t.find_iteration("current")
        add("iteration", "ok" if it else "warn", f"current: {it['name']}" if it else "no current iteration",
            "" if it else "New items will be unscheduled until the project has a current iteration.")

    for name, fn in (("types", types), ("states", states), ("tags", tags), ("service_field", service_field),
                     ("done_criteria_field", done_field), ("pull_request", pull_request),
                     ("discussion", discussion), ("required_fields", required_fields), ("parents", parents),
                     ("iteration", iteration)):
        guarded(name, fn)


def _clients(ctx) -> tuple[str, str, str, str]:
    root = toolkit_root()
    python = ctx.user_cfg.python or sys.executable
    rerun = f"Run {shlex.quote(python)} {shlex.quote(str(root / 'install.py'))}, then restart your clients."
    manifest = ctx.paths.manifest
    if not manifest.is_file():
        return "clients", "warn", "skills, agent and hooks are not installed", rerun
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except ValueError:
        return "clients", "warn", "install manifest is unreadable", rerun
    missing = [x["path"] for x in data.get("files", []) if not Path(x["path"]).exists()]
    if data.get("toolkit_root") and Path(data["toolkit_root"]) != root:
        return "clients", "warn", f"installed from {data['toolkit_root']}, running from {root}", rerun
    if missing:
        return "clients", "warn", f"missing: {', '.join(missing[:5])}", rerun
    stale = install_drift(data, root)
    if stale:
        more = f" and {len(stale) - 4} more" if len(stale) > 4 else ""
        return "clients", "warn", f"out of date with this toolkit: {', '.join(stale[:4])}{more}", rerun
    return ("clients", "ok", f"installed for {', '.join(data.get('clients', []))} on {data.get('installed_at', '?')}; "
            "matches this toolkit", "")


def exit_code(checks: list[Check]) -> int:
    for c in checks:
        if c.status == "fail":
            return c.code or 1
    return 0


def render(checks: list[Check], profile_path: str | None) -> str:
    width = max(len(c.name) for c in checks) + 2
    lines = ["SRE toolkit doctor" + (f" — profile {profile_path}" if profile_path else "")]
    for c in checks:
        lines.append(f"{MARK[c.status]} {c.name.ljust(width)}{c.detail}")
        if c.hint and c.status in ("fail", "warn"):
            lines.append(f"  {' ' * width}hint: {c.hint}")
    fails = sum(c.status == "fail" for c in checks)
    warns = sum(c.status == "warn" for c in checks)
    lines.append("")
    lines.append("All good." if not fails and not warns else
                 f"{fails} problem(s), {warns} warning(s)." + (" Fix the ✗ lines first." if fails else ""))
    return "\n".join(lines)


def cmd_doctor(ctx, args) -> int:
    checks = run(ctx, offline=args.offline)
    code = exit_code(checks)
    try:
        path = str(ctx.profile.path)
    except SreError:
        path = None
    ctx.out.emit({"checks": [asdict(c) for c in checks], "ok": code == 0, "exit_code": code}, render(checks, path))
    return code


def register(sub, common) -> None:
    p = sub.add_parser("doctor", parents=[common], help="check Python, keys, Rally access, profile, gh, ServiceNow")
    p.add_argument("--offline", action="store_true", help="skip network checks")
    p.set_defaults(func=cmd_doctor)
