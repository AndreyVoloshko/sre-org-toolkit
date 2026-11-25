"""Canonical work item model, shared by every tracker. Drafts are validated here, deterministically."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any

from .errors import ValidationError

ITEM_TYPES = ("story", "defect", "task")
SOURCE_KINDS = ("thread", "email", "incident", "session", "pr", "manual")
ITERATIONS = ("current", "next", "none")
MAX_TITLE = 120

DRAFT_KEYS = ("type", "title", "context", "done_criteria", "service", "owner", "parent", "iteration",
              "estimate", "tags", "source")
SOURCE_KEYS = ("kind", "ref", "note")
UPDATE_KEYS = ("id", "state", "block", "unblock", "comment", "pr_url", "pr_title")
_ID = re.compile(r"^[A-Za-z]+\d+$")


@dataclass
class Source:
    kind: str
    ref: str
    note: str = ""


@dataclass
class Draft:
    type: str
    title: str
    context: str
    done_criteria: list[str]
    service: str
    source: Source
    owner: str | None = None
    parent: str | None = None
    iteration: str = "current"
    estimate: float | None = None
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Draft":
        d = dict(d)
        d["source"] = Source(**d["source"])
        return cls(**d)


@dataclass
class Change:
    state: str | None = None
    block_reason: str | None = None
    unblock: bool = False
    comment: str | None = None
    pr_url: str | None = None
    pr_title: str | None = None

    def is_empty(self) -> bool:
        return not (self.state or self.block_reason or self.unblock or self.comment or self.pr_url)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Change":
        return cls(**d)


@dataclass
class PlanInput:
    creates: list[Draft]
    updates: list[tuple[str, Change]]


@dataclass
class User:
    ref: str
    username: str
    display_name: str = ""
    email: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class WorkItem:
    id: str
    type: str
    title: str
    state: str = ""
    blocked: bool = False
    blocked_reason: str = ""
    owner: str = ""
    iteration: str = ""
    url: str = ""
    ref: str = ""
    tags: list[str] = field(default_factory=list)
    estimate: float | None = None
    parent: str = ""
    description: str = ""
    children: list[dict] = field(default_factory=list)
    discussion: list[dict] = field(default_factory=list)
    updated: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Iteration:
    ref: str
    name: str
    start: str
    end: str
    items: list[WorkItem] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"ref": self.ref, "name": self.name, "start": self.start, "end": self.end,
                "items": [i.to_dict() for i in self.items]}


# --------------------------------------------------------------------------- validation helpers


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _str_list(value: Any, path: str, errors: list[str]) -> list[str] | None:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        errors.append(f"{path}: must be a list of strings")
        return None
    return [x.strip() for x in value if x.strip()]


def _check_id(value: Any, path: str, profile, errors: list[str]) -> str | None:
    if not isinstance(value, str) or not _ID.match(value.strip()):
        errors.append(f"{path}: must be a Rally ID like US1234")
        return None
    item_id = value.strip().upper()
    try:
        profile.type_for_id(item_id)
    except ValidationError as e:
        errors.append(f"{path}: {e.message}")
        return None
    return item_id


def _parse_draft(d: Any, path: str, profile) -> tuple[Draft | None, list[str]]:
    errors: list[str] = []
    if not isinstance(d, dict):
        return None, [f"{path}: must be an object"]
    for k in d:
        if k not in DRAFT_KEYS:
            errors.append(f"{path}.{k}: unknown field (allowed: {', '.join(DRAFT_KEYS)})")
    required = set(profile.required_fields)

    item_type = d.get("type")
    if not isinstance(item_type, str) or item_type.strip().lower() not in ITEM_TYPES:
        errors.append(f"{path}.type: must be one of {', '.join(ITEM_TYPES)}")
        item_type = None
    else:
        item_type = item_type.strip().lower()

    title = d.get("title")
    if not isinstance(title, str) or not title.strip():
        errors.append(f"{path}.title: required text")
        title = ""
    elif len(title.strip()) > MAX_TITLE:
        errors.append(f"{path}.title: {len(title.strip())} characters, at most {MAX_TITLE}")
    title = title.strip() if isinstance(title, str) else ""

    context = d.get("context", "")
    if not isinstance(context, str):
        errors.append(f"{path}.context: must be text")
        context = ""
    elif "context" in required and not context.strip():
        errors.append(f"{path}.context: required — why the item exists")

    done = _str_list(d.get("done_criteria", []), f"{path}.done_criteria", errors)
    if done is not None and not done and item_type in ("story", "defect") and "done_criteria" in required:
        errors.append(f"{path}.done_criteria: at least one checkable condition is required for a {item_type}")

    service = d.get("service", "")
    if not isinstance(service, str):
        errors.append(f"{path}.service: must be text")
        service = ""
    elif service.strip() and service.strip() not in profile.services:
        errors.append(f"{path}.service: '{service}' is not a profile service "
                      f"(allowed: {', '.join(profile.services)})")
    elif not service.strip() and "service" in required:
        errors.append(f"{path}.service: required (allowed: {', '.join(profile.services)})")

    # owner is optional: a missing owner defaults to the key owner, which satisfies "owner" in
    # required_fields (docs/mvp-spec.md, work item model).
    owner = d.get("owner")
    if owner is not None and (not isinstance(owner, str) or not owner.strip()):
        errors.append(f"{path}.owner: must be a Rally username or email")
        owner = None
    owner = owner.strip() if isinstance(owner, str) and owner.strip() else None

    parent = None
    if d.get("parent") is not None:
        before = len(errors)
        parent = _check_id(d["parent"], f"{path}.parent", profile, errors)
        parent_invalid = len(errors) > before
    else:
        parent_invalid = False
    if item_type == "task" and parent is None and not parent_invalid:
        errors.append(f"{path}.parent: a task needs the story or defect it belongs to")

    iteration = d.get("iteration", "current")
    if not isinstance(iteration, str) or iteration.strip().lower() not in ITERATIONS:
        errors.append(f"{path}.iteration: must be one of {', '.join(ITERATIONS)}")
        iteration = "current"
    else:
        iteration = iteration.strip().lower()

    estimate = d.get("estimate")
    if estimate is not None and (not _is_number(estimate) or estimate < 0):
        errors.append(f"{path}.estimate: must be a number ≥ 0")
        estimate = None

    tags = _str_list(d.get("tags", []), f"{path}.tags", errors) or []
    for t in tags:
        if t not in profile.tags:
            errors.append(f"{path}.tags: '{t}' is not a profile tag (allowed: {', '.join(profile.tags)})")
    tags = list(dict.fromkeys(tags))

    src = d.get("source")
    source = None
    if not isinstance(src, dict):
        errors.append(f"{path}.source: required object {{kind, ref, note}}")
    else:
        for k in src:
            if k not in SOURCE_KEYS:
                errors.append(f"{path}.source.{k}: unknown field (allowed: {', '.join(SOURCE_KEYS)})")
        kind = src.get("kind")
        if not isinstance(kind, str) or kind not in SOURCE_KINDS:
            errors.append(f"{path}.source.kind: must be one of {', '.join(SOURCE_KINDS)}")
        ref = src.get("ref")
        if not isinstance(ref, str) or not ref.strip():
            errors.append(f"{path}.source.ref: required (incident number, thread title, PR URL, …)")
        note = src.get("note", "")
        if not isinstance(note, str):
            errors.append(f"{path}.source.note: must be text")
            note = ""
        if not errors or all(not e.startswith(f"{path}.source") for e in errors):
            source = Source(kind=str(kind), ref=str(ref).strip(), note=note.strip())

    if errors:
        return None, errors
    assert source is not None and item_type is not None and done is not None
    return Draft(type=item_type, title=title, context=context.strip(), done_criteria=done,
                 service=service.strip(), source=source, owner=owner, parent=parent, iteration=iteration,
                 estimate=float(estimate) if estimate is not None else None, tags=tags), []


def normalize_state(value: str, item_type: str, profile) -> str:
    if item_type not in profile.states:
        raise ValidationError(f"state changes are not supported for {item_type} items")
    allowed = profile.states[item_type].values
    wanted = " ".join(str(value).split())
    for v in allowed:
        if v.lower() == wanted.lower():
            return v
    alias = profile.aliases.get(wanted.lower())
    if alias:
        for v in allowed:
            if v.lower() == alias.lower():
                return v
    raise ValidationError(f"'{value}' is not a {item_type} state",
                          details=[f"allowed: {', '.join(allowed)}"])


def parse_change(item_id: Any, fields: dict, profile) -> Change:
    errors: list[str] = []
    checked = _check_id(item_id, "id", profile, errors)
    if errors:
        raise ValidationError("invalid update", details=errors)
    assert checked is not None
    item_type = profile.item_type_for(profile.type_for_id(checked))
    change = Change()
    if fields.get("state") is not None:
        state = fields["state"]
        if not isinstance(state, str):
            errors.append("state: must be text")
        else:
            try:
                change.state = normalize_state(state, item_type, profile)
            except ValidationError as e:
                errors.append(f"state: {e.message}" + (f" ({e.details[0]})" if e.details else ""))
    block = fields.get("block")
    if block is not None:
        if not isinstance(block, str) or not block.strip():
            errors.append("block: a blocker needs a reason")
        else:
            change.block_reason = block.strip()
    unblock = fields.get("unblock", False)
    if not isinstance(unblock, bool):
        errors.append("unblock: must be true or false")
    else:
        change.unblock = unblock
    if change.block_reason and change.unblock:
        errors.append("block and unblock cannot be combined")
    comment = fields.get("comment")
    if comment is not None:
        if not isinstance(comment, str) or not comment.strip():
            errors.append("comment: must be non-empty text")
        else:
            change.comment = comment.strip()
    pr_url = fields.get("pr_url")
    if pr_url is not None:
        if not isinstance(pr_url, str) or not re.match(r"^https?://\S+$", pr_url.strip()):
            errors.append("pr_url: must be an http(s) link to the pull request")
        else:
            change.pr_url = pr_url.strip()
    pr_title = fields.get("pr_title")
    if pr_title is not None:
        if not isinstance(pr_title, str):
            errors.append("pr_title: must be text")
        else:
            change.pr_title = pr_title.strip() or None
    if errors:
        raise ValidationError(f"invalid update for {checked}", details=errors)
    if change.is_empty():
        raise ValidationError(f"nothing to change for {checked}",
                              hint="Give a state, a blocker, a comment or a PR link.")
    return change


def parse_plan_input(data: Any, profile) -> PlanInput:
    if not isinstance(data, dict):
        raise ValidationError("plan input must be a JSON object with `create` and/or `update` lists")
    errors: list[str] = []
    for k in data:
        if k not in ("create", "items", "update"):
            errors.append(f"{k}: unknown key (allowed: create, items, update)")
    if "create" in data and "items" in data:
        errors.append("use either `create` or `items`, not both")
    raw_creates = data.get("create", data.get("items", []))
    raw_updates = data.get("update", [])
    if not isinstance(raw_creates, list):
        errors.append("create: must be a list")
        raw_creates = []
    if not isinstance(raw_updates, list):
        errors.append("update: must be a list")
        raw_updates = []

    creates: list[Draft] = []
    for i, item in enumerate(raw_creates):
        draft, errs = _parse_draft(item, f"create[{i}]", profile)
        errors += errs
        if draft:
            creates.append(draft)
    updates: list[tuple[str, Change]] = []
    for i, u in enumerate(raw_updates):
        if not isinstance(u, dict):
            errors.append(f"update[{i}]: must be an object")
            continue
        unknown = [k for k in u if k not in UPDATE_KEYS]
        if unknown:
            errors += [f"update[{i}].{k}: unknown field (allowed: {', '.join(UPDATE_KEYS)})" for k in unknown]
            continue
        try:
            change = parse_change(u.get("id"), u, profile)
            updates.append((str(u["id"]).strip().upper(), change))
        except ValidationError as e:
            errors += [f"update[{i}]: {e.message}"] + [f"update[{i}].{d}" for d in e.details]

    total = len(raw_creates) + len(raw_updates)
    if total == 0 and not errors:
        errors.append("nothing to plan: give at least one item in `create` or `update`")
    limit = profile.limits.max_items_per_plan
    if total > limit:
        errors.append(f"{total} operations; one plan holds at most {limit} — split the list")
    if errors:
        raise ValidationError("the drafts have problems", details=errors)
    return PlanInput(creates=creates, updates=updates)


# --------------------------------------------------------------------------- naming

_TRANSLIT = str.maketrans({"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D", "ß": "ss"})


def slugify(title: str, max_len: int = 40) -> str:
    ascii_text = unicodedata.normalize("NFKD", title.translate(_TRANSLIT)).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    if len(slug) <= max_len:
        return slug
    cut = slug[: max_len + 1]
    if "-" in cut:
        cut = cut[: cut.rindex("-")]
    return cut[:max_len].strip("-")


def branch_name(item_id: str, title: str, convention: str = "{id}-{slug}") -> str:
    return convention.format(id=item_id, slug=slugify(title), title=title)
