"""Plans: the only way anything reaches the tracker.

`sre plan …` validates, redacts and resolves drafts into a plan file signed with an HMAC key from
the credential store. `sre apply <id>` re-checks the plan (status, expiry, signature, author,
size, a second redaction pass) and executes it once.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

from . import clock as clock_mod
from .config import Paths
from .errors import AuthError, PlanError, ValidationError
from .output import table
from .redact import format_summary

PLAN_VERSION = 1
PLAN_ID = re.compile(r"^p-[0-9a-f]{6}$")
FINAL_STATUSES = ("applied", "partial", "failed")


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


@dataclass
class Plan:
    id: str
    created_at: str
    expires_at: str
    author: dict
    tracker: str
    scope: dict
    operations: list[dict]
    duplicates: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    redactions: dict[str, int] = field(default_factory=dict)
    ops_sha256: str = ""
    mac: str = ""
    status: str = "pending"
    results: list[dict] = field(default_factory=list)
    applied_at: str | None = None
    version: int = PLAN_VERSION

    def signed_payload(self) -> bytes:
        return canonical({
            "id": self.id, "created_at": self.created_at, "expires_at": self.expires_at,
            "author": self.author, "tracker": self.tracker, "scope": self.scope,
            "operations": self.operations, "version": self.version,
        })


class PlanStore:
    def __init__(self, paths: Paths, key_provider: Callable[[], bytes],
                 clock: Callable[[], datetime] | None = None, ttl_minutes: int = 15):
        self.paths = paths
        self.key_provider = key_provider
        self.clock = clock or (lambda: clock_mod.now())
        self.ttl = timedelta(minutes=ttl_minutes)

    # -- files ----------------------------------------------------------------------
    def path(self, plan_id: str) -> Path:
        return self.paths.plans / f"{plan_id}.json"

    def new_id(self) -> str:
        while True:
            plan_id = "p-" + secrets.token_hex(3)
            if not self.path(plan_id).exists():
                return plan_id

    def _write(self, plan: Plan) -> None:
        self.paths.ensure()
        data = json.dumps(asdict(plan), indent=2, ensure_ascii=False)
        fd, tmp = tempfile.mkstemp(dir=str(self.paths.plans), prefix=".plan-")
        try:
            if sys.platform != "win32":
                os.chmod(tmp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data + "\n")
            os.replace(tmp, self.path(plan.id))
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    # -- lifecycle ------------------------------------------------------------------
    def _sign(self, plan: Plan) -> str:
        return hmac.new(self.key_provider(), plan.signed_payload(), hashlib.sha256).hexdigest()

    def create(self, *, author: dict, tracker: str, scope: dict, operations: list[dict],
               duplicates: list[dict] | None = None, warnings: list[str] | None = None,
               redactions: dict[str, int] | None = None) -> Plan:
        now = self.clock()
        plan = Plan(id=self.new_id(), created_at=clock_mod.iso(now), expires_at=clock_mod.iso(now + self.ttl),
                    author=author, tracker=tracker, scope=scope, operations=operations,
                    duplicates=list(duplicates or []), warnings=list(warnings or []),
                    redactions=dict(redactions or {}))
        plan.ops_sha256 = hashlib.sha256(canonical(plan.operations)).hexdigest()
        plan.mac = self._sign(plan)
        self._write(plan)
        return plan

    def load(self, plan_id: str) -> Plan:
        if not PLAN_ID.match(plan_id or ""):
            raise PlanError(f"'{plan_id}' is not a plan id", hint="Plan ids look like p-7f3a1c.")
        path = self.path(plan_id)
        if not path.is_file():
            raise PlanError(f"no plan {plan_id}", hint="Plans expire and are cleaned up; create the plan again.")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return Plan(**data)
        except (ValueError, TypeError) as e:
            raise PlanError(f"plan {plan_id} is unreadable", hint="Create the plan again; never edit plan files.") from e

    def verify(self, plan: Plan, *, user_ref: str, redactor, max_ops: int) -> None:
        if plan.status != "pending":
            raise PlanError(f"plan {plan.id} is already {plan.status}; it cannot be applied again",
                            hint="Create a new plan for anything that is still missing.")
        now = self.clock()
        if now > clock_mod.parse_iso(plan.expires_at):
            raise PlanError(f"plan {plan.id} expired at {plan.expires_at}",
                            hint="Run the plan command again to get a fresh preview.")
        changed = PlanError(f"plan {plan.id} changed after the preview",
                            hint="Create the plan again; plan files must never be edited.")
        if not hmac.compare_digest(plan.mac or "", self._sign(plan)):
            raise changed
        if hashlib.sha256(canonical(plan.operations)).hexdigest() != plan.ops_sha256:
            raise changed
        if plan.author.get("ref") != user_ref:
            raise AuthError(f"plan {plan.id} was created by {plan.author.get('username')}, "
                            f"not by the owner of the current full-access key")
        if len(plan.operations) > max_ops:
            raise ValidationError(f"plan {plan.id} has {len(plan.operations)} operations; the limit is {max_ops}")
        found = redactor.find_obj(plan.operations)
        if found:
            raise PlanError(f"plan {plan.id} contains unredacted data ({', '.join(sorted(set(found)))})",
                            hint="Create the plan again so redaction runs on the current text.")

    @contextmanager
    def lock(self, plan_id: str) -> Iterator[None]:
        self.paths.ensure()
        lock_path = self.paths.plans / f"{plan_id}.lock"
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as e:
            raise PlanError(f"plan {plan_id} is being applied in another session") from e
        try:
            yield
        finally:
            os.close(fd)
            try:
                os.unlink(lock_path)
            except FileNotFoundError:
                pass

    def mark(self, plan: Plan, status: str, results: list[dict] | None = None) -> None:
        plan.status = status
        if results is not None:
            plan.results = results
        if status in FINAL_STATUSES:
            plan.applied_at = clock_mod.iso(self.clock())
        self._write(plan)

    def cleanup(self, retention_days: int) -> int:
        if not self.paths.plans.is_dir():
            return 0
        cutoff = time.time() - retention_days * 86400
        removed = 0
        for p in self.paths.plans.glob("p-*.json"):
            if p.stat().st_mtime < cutoff:
                p.unlink()
                removed += 1
        return removed


# --------------------------------------------------------------------------- preview


def _pr_ref(url: str) -> str:
    m = re.search(r"/pull/(\d+)", url or "")
    return f"#{m.group(1)}" if m else url


def describe_change(op: dict) -> str:
    change = op.get("change", {})
    before = op.get("before", {}) or {}
    parts = []
    if change.get("state"):
        parts.append(f"state: {before['state']} → {change['state']}" if before.get("state")
                     else f"state → {change['state']}")
    if change.get("block_reason"):
        parts.append(f"blocked: {change['block_reason']}")
    if change.get("unblock"):
        parts.append("unblock")
    if change.get("comment"):
        c = " ".join(change["comment"].split())
        parts.append(f"comment: {c[:57] + '…' if len(c) > 58 else c}")
    if change.get("pr_url"):
        parts.append(f"PR {_pr_ref(change['pr_url'])}")
    return "; ".join(parts)


def _expires_in(plan: Plan, now: datetime) -> str:
    left = (clock_mod.parse_iso(plan.expires_at) - now).total_seconds()
    if left <= 0:
        return "expired"
    return f"expires in {math.ceil(left / 60)} min"


def render_preview(plan: Plan, now: datetime) -> str:
    n = len(plan.operations)
    head = (f"Plan {plan.id} · {n} operation{'s' if n != 1 else ''} · {_expires_in(plan, now)} · "
            f"redactions: {format_summary(plan.redactions)}")
    rows = []
    for i, op in enumerate(plan.operations, 1):
        if op["op"] == "create":
            item = op["item"]
            rows.append([i, "create", item["type"], item["title"], item.get("service", ""), ", ".join(item.get("tags", []))])
        else:
            rows.append([i, "update", op["target"], describe_change(op), "", ""])
    lines = [head, table(["#", "OP", "TARGET", "TITLE / CHANGE", "SERVICE", "TAGS"], rows,
                         max_widths={3: 46, 4: 16, 5: 24})]
    lines.append("")
    lines.append("Details")
    for i, op in enumerate(plan.operations, 1):
        lines += _details(i, op)
    for d in plan.duplicates:
        lines.append(f'Duplicates: #{d["op"]} looks like {d["id"]} "{d["title"]}" ({d.get("state", "")}) '
                     f"— check before apply")
    for w in plan.warnings:
        lines.append(f"Warning: {w}")
    lines.append(f"Apply: sre apply {plan.id}")
    return "\n".join(lines)


def _details(i: int, op: dict) -> list[str]:
    if op["op"] == "create":
        item, res = op["item"], op.get("resolved", {})
        out = [f"#{i} create {item['type']} — {item['title']}"]
        meta = []
        if res.get("parent"):
            origin = " (profile default)" if res.get("parent_source") == "profile" else ""
            meta.append(f"parent: {res['parent']} {res.get('parent_name', '')}".rstrip() + origin)
        meta.append(f"owner: {res.get('owner_name') or item.get('owner') or 'you'}")
        it = res.get("iteration_name") or item.get("iteration")
        meta.append(f"iteration: {it}")
        if item.get("estimate") is not None:
            meta.append(f"estimate: {item['estimate']:g}")
        out.append("   " + " · ".join(meta))
        src = item.get("source", {})
        out.append(f"   source: {src.get('kind')} {src.get('ref')}" + (f" — {src['note']}" if src.get("note") else ""))
        if item.get("done_criteria"):
            out.append("   done when:")
            out += [f"     - {c}" for c in item["done_criteria"]]
        if item.get("context"):
            ctx_lines = item["context"].splitlines() or [""]
            out.append(f"   context: {ctx_lines[0]}")
            out += [f"            {ln}" for ln in ctx_lines[1:]]
        return out
    owner = op.get("owner_name") or ""
    mine = " — not you" if op.get("not_mine") else ""
    out = [f'#{i} update {op["target"]} "{op.get("title", "")}"' + (f" (owner: {owner}{mine})" if owner else "")]
    change = op.get("change", {})
    if change.get("comment"):
        out.append(f"   comment: {change['comment']}")
    if change.get("pr_url"):
        out.append(f"   PR: {change['pr_url']}")
    return out
