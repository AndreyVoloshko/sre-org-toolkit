"""Paths, the team profile (TOML, committed) and the per-user config (~/.sre-toolkit/config.toml)."""

from __future__ import annotations

import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

from .errors import ValidationError

PLACEHOLDER = re.compile(r"^<.*>$", re.S)

# Rally's default FormattedID prefixes. Used for the redaction allowlist and as a fallback
# when the profile does not map a prefix.
DEFAULT_PREFIXES = {
    "US": "HierarchicalRequirement",
    "DE": "Defect",
    "TA": "Task",
    "DS": "DefectSuite",
    "TC": "TestCase",
    "TS": "TestSet",
    "F": "PortfolioItem/Feature",
    "I": "PortfolioItem/Initiative",
    "T": "PortfolioItem/Theme",
}

ITEM_TYPE_BY_PATH = {"hierarchicalrequirement": "story", "defect": "defect", "task": "task"}

DEFAULT_PR_FIELDS = {
    "artifact": "Artifact",
    "url": "Url",
    "name": "Name",
    "external_id": "ExternalId",
    "external_formatted_id": "ExternalFormattedId",
}

_ID = re.compile(r"^([A-Za-z]+)(\d+)$")


def sre_home() -> Path:
    env = os.environ.get("SRE_HOME")
    return Path(env).expanduser() if env else Path.home() / ".sre-toolkit"


def toolkit_root() -> Path:
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Paths:
    home: Path

    @property
    def config(self) -> Path:
        return self.home / "config.toml"

    @property
    def credentials(self) -> Path:
        return self.home / "credentials.toml"

    @property
    def plans(self) -> Path:
        return self.home / "plans"

    @property
    def worklog(self) -> Path:
        return self.home / "worklog"

    @property
    def audit(self) -> Path:
        return self.home / "audit.jsonl"

    @property
    def state(self) -> Path:
        return self.home / "state.json"

    @property
    def cache(self) -> Path:
        return self.home / "cache.json"

    @property
    def manifest(self) -> Path:
        return self.home / "install-manifest.json"

    def ensure(self) -> None:
        for d in (self.home, self.plans, self.worklog):
            d.mkdir(parents=True, exist_ok=True)
            if sys.platform != "win32":
                os.chmod(d, 0o700)


# --------------------------------------------------------------------------- profile


@dataclass
class StateConfig:
    field: str
    values: list[str]
    done: list[str]


@dataclass
class Parent:
    id: str
    title: str = ""
    use_for: list[str] = field(default_factory=list)


@dataclass
class RallySettings:
    base_url: str
    workspace: str
    project: str
    project_scope_down: bool = False
    types: dict[str, str] = field(default_factory=dict)
    service_mode: str = "tag"
    service_field: str = ""
    service_tag_prefix: str = ""
    done_criteria_field: str = ""
    pr_mode: str = "connection"
    pr_fields: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_PR_FIELDS))
    defaults: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def host(self) -> str:
        return urlparse(self.base_url).hostname or ""

    @property
    def ui_base(self) -> str:
        u = urlparse(self.base_url)
        return f"{u.scheme}://{u.netloc}"


@dataclass
class Limits:
    max_items_per_plan: int = 10
    plan_ttl_minutes: int = 15
    retention_days: int = 14


@dataclass
class GithubSettings:
    host: str = "github.com"
    org: str = ""


@dataclass
class SnowSettings:
    enabled: bool = False
    instance: str = ""
    assignment_group: str = ""
    auth: str = "basic"

    @property
    def host(self) -> str:
        return urlparse(self.instance).hostname or ""


@dataclass
class RedactionSettings:
    redact_reads: bool = True
    allow: list[str] = field(default_factory=list)
    extra: list[list[str]] = field(default_factory=list)


@dataclass
class SafetySettings:
    apply_dialog: bool = False


@dataclass
class Profile:
    path: Path
    raw: dict
    team: str
    tracker: str
    language: str
    services: list[str]
    tags: list[str]
    required_fields: list[str]
    rally: RallySettings
    states: dict[str, StateConfig]
    aliases: dict[str, str]
    parents: list[Parent]
    conventions: dict[str, str]
    limits: Limits
    github: GithubSettings
    servicenow: SnowSettings
    redaction: RedactionSettings
    safety: SafetySettings

    # -- placeholders ---------------------------------------------------------------
    def placeholders(self) -> list[str]:
        found: list[str] = []
        _walk_placeholders(self.raw, "", found)
        return found

    def require_configured(self, keys: Iterable[str]) -> None:
        keys = list(keys)
        missing = []
        for path in self.placeholders():
            if any(path == k or path.startswith(k + ".") or path.startswith(k + "[") for k in keys):
                missing.append(path)
        if missing:
            raise ValidationError(
                "The team profile is not filled in yet",
                details=[f"{m} still has a placeholder value" for m in missing],
                hint=f"Edit {self.path}; `sre discover` lists the real names from Rally.",
            )

    # -- hosts and IDs --------------------------------------------------------------
    def allowed_hosts(self) -> set[str]:
        hosts = {self.rally.host}
        if self.servicenow.enabled and self.servicenow.host:
            hosts.add(self.servicenow.host)
        return {h for h in hosts if h}

    def id_prefixes(self) -> list[str]:
        prefixes = set(DEFAULT_PREFIXES) | {p.upper() for p in self.rally.types}
        return sorted(prefixes, key=lambda p: (-len(p), p))

    def type_for_id(self, item_id: str) -> str:
        m = _ID.match(item_id.strip())
        if not m:
            raise ValidationError(f"'{item_id}' is not a Rally ID like US1234")
        prefix = m.group(1).upper()
        types = {k.upper(): v for k, v in self.rally.types.items()}
        if prefix in types:
            return types[prefix]
        if prefix in DEFAULT_PREFIXES:
            return DEFAULT_PREFIXES[prefix]
        raise ValidationError(
            f"Unknown ID prefix '{prefix}' in {item_id}",
            hint="Add it to [rally.types] in the profile; `sre discover` lists your workspace's prefixes.",
        )

    def item_type_for(self, type_path: str) -> str:
        low = type_path.lower()
        if low.startswith("portfolioitem"):
            return "portfolio"
        return ITEM_TYPE_BY_PATH.get(low, low)

    def type_path_for(self, item_type: str) -> str:
        return {"story": "HierarchicalRequirement", "defect": "Defect", "task": "Task"}[item_type]

    def real_parents(self) -> list[Parent]:
        return [p for p in self.parents if not PLACEHOLDER.match(p.id)]


def _walk_placeholders(node: Any, prefix: str, found: list[str]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            _walk_placeholders(v, f"{prefix}.{k}" if prefix else str(k), found)
    elif isinstance(node, list):
        if any(isinstance(x, str) and PLACEHOLDER.match(x) for x in node):
            found.append(prefix)
        for i, x in enumerate(node):
            if isinstance(x, (dict, list)):
                _walk_placeholders(x, f"{prefix}[{i}]", found)
    elif isinstance(node, str) and PLACEHOLDER.match(node):
        found.append(prefix)


class _Reader:
    """Typed access to a TOML table with dotted paths in error messages."""

    def __init__(self, data: dict, path: str, errors: list[str]):
        self.data = data if isinstance(data, dict) else {}
        self.path = path
        self.errors = errors
        if not isinstance(data, dict):
            errors.append(f"{path} must be a table")

    def _name(self, key: str) -> str:
        return f"{self.path}.{key}" if self.path else key

    def get(self, key: str, kind: type, default: Any) -> Any:
        if key not in self.data:
            return default
        value = self.data[key]
        if kind is float and isinstance(value, int) and not isinstance(value, bool):
            return float(value)
        if kind is int and isinstance(value, bool):
            self.errors.append(f"{self._name(key)} must be a number")
            return default
        if not isinstance(value, kind):
            self.errors.append(f"{self._name(key)} must be {kind.__name__}")
            return default
        return value

    def str_list(self, key: str, default: list[str] | None = None) -> list[str]:
        value = self.data.get(key, default if default is not None else [])
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            self.errors.append(f"{self._name(key)} must be a list of strings")
            return list(default or [])
        return list(value)

    def table(self, key: str) -> "_Reader":
        return _Reader(self.data.get(key, {}), self._name(key), self.errors)


def _parse_profile(path: Path, raw: dict) -> Profile:
    errors: list[str] = []
    r = _Reader(raw, "", errors)
    rr = r.table("rally")
    service = rr.table("service")
    fields_t = rr.table("fields")
    pr = rr.table("pull_request")
    types = rr.data.get("types", {})
    if not isinstance(types, dict) or not all(isinstance(v, str) for v in types.values()):
        errors.append("rally.types must map ID prefixes to WSAPI type paths")
        types = {}
    defaults = rr.data.get("defaults", {})
    if not isinstance(defaults, dict) or not all(isinstance(v, dict) for v in defaults.values()):
        errors.append("rally.defaults must contain one table per item type")
        defaults = {}
    pr_fields = dict(DEFAULT_PR_FIELDS)
    for k in DEFAULT_PR_FIELDS:
        pr_fields[k] = pr.get(k, str, pr_fields[k])
    rally = RallySettings(
        base_url=rr.get("base_url", str, "https://rally1.rallydev.com/slm/webservice/v2.0").rstrip("/"),
        workspace=rr.get("workspace", str, ""),
        project=rr.get("project", str, ""),
        project_scope_down=rr.get("project_scope_down", bool, False),
        types={k.upper(): v for k, v in types.items()},
        service_mode=service.get("mode", str, "tag"),
        service_field=service.get("field", str, ""),
        service_tag_prefix=service.get("tag_prefix", str, ""),
        done_criteria_field=fields_t.get("done_criteria", str, ""),
        pr_mode=pr.get("mode", str, "connection"),
        pr_fields=pr_fields,
        defaults={k.lower(): dict(v) for k, v in defaults.items()},
    )
    if rally.service_mode not in ("tag", "field", "none"):
        errors.append("rally.service.mode must be tag, field or none")
    if rally.service_mode == "field" and not rally.service_field:
        errors.append("rally.service.field is required when rally.service.mode = \"field\"")
    if rally.pr_mode not in ("connection", "discussion"):
        errors.append("rally.pull_request.mode must be connection or discussion")
    if not rally.base_url.startswith("https://"):
        errors.append("rally.base_url must start with https://")

    states: dict[str, StateConfig] = {}
    st = r.table("states")
    for item_type in ("story", "defect", "task"):
        t = st.table(item_type)
        default_field = "State" if item_type == "task" else "ScheduleState"
        values = t.str_list("values")
        if not values:
            errors.append(f"states.{item_type}.values must list the workflow states")
        done = t.str_list("done")
        for d in done:
            if d not in values:
                errors.append(f"states.{item_type}.done: '{d}' is not in values")
        states[item_type] = StateConfig(field=t.get("field", str, default_field), values=values, done=done)

    aliases_raw = raw.get("state_aliases", {})
    aliases = {}
    if isinstance(aliases_raw, dict):
        aliases = {str(k).lower(): str(v) for k, v in aliases_raw.items()}
    else:
        errors.append("state_aliases must be a table")

    parents: list[Parent] = []
    for i, p in enumerate(raw.get("parents", []) or []):
        pt = _Reader(p, f"parents[{i}]", errors)
        pid = pt.get("id", str, "")
        if not pid:
            errors.append(f"parents[{i}].id is required")
            continue
        parents.append(Parent(id=pid.upper() if not PLACEHOLDER.match(pid) else pid,
                              title=pt.get("title", str, ""), use_for=pt.str_list("use_for")))

    lim = r.table("limits")
    limits = Limits(
        max_items_per_plan=lim.get("max_items_per_plan", int, 10),
        plan_ttl_minutes=lim.get("plan_ttl_minutes", int, 15),
        retention_days=lim.get("retention_days", int, 14),
    )
    gh = r.table("github")
    sn = r.table("servicenow")
    red = r.table("redaction")
    extra = red.data.get("extra", [])
    if not isinstance(extra, list) or not all(
        isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x) for x in extra
    ):
        errors.append("redaction.extra must be a list of [kind, regex] pairs")
        extra = []
    saf = r.table("safety")
    conv = r.table("conventions")

    profile = Profile(
        path=path,
        raw=raw,
        team=r.get("team", str, ""),
        tracker=r.get("tracker", str, "rally"),
        language=r.get("language", str, "en"),
        services=r.str_list("services"),
        tags=r.str_list("tags"),
        required_fields=r.str_list("required_fields", ["title", "type", "service", "context", "source"]),
        rally=rally,
        states=states,
        aliases=aliases,
        parents=parents,
        conventions={"branch": conv.get("branch", str, "{id}-{slug}"),
                     "pr_title": conv.get("pr_title", str, "{id}: {title}")},
        limits=limits,
        github=GithubSettings(host=gh.get("host", str, "github.com"), org=gh.get("org", str, "")),
        servicenow=SnowSettings(
            enabled=sn.get("enabled", bool, False),
            instance=sn.get("instance", str, "").rstrip("/"),
            assignment_group=sn.get("assignment_group", str, ""),
            auth=sn.get("auth", str, "basic"),
        ),
        redaction=RedactionSettings(
            redact_reads=red.get("redact_reads", bool, True),
            allow=red.str_list("allow"),
            extra=[list(x) for x in extra],
        ),
        safety=SafetySettings(apply_dialog=saf.get("apply_dialog", bool, False)),
    )
    if profile.tracker != "rally":
        errors.append(f"tracker '{profile.tracker}' is not supported yet (only rally)")
    if profile.servicenow.auth not in ("basic", "apikey"):
        errors.append("servicenow.auth must be basic or apikey")
    if errors:
        raise ValidationError(f"Profile {path} has errors", details=errors)
    return profile


def load_profile(path: Path | None = None, user: "UserConfig | None" = None) -> Profile:
    chosen = _resolve_profile_path(path, user)
    if not chosen.is_file():
        raise ValidationError(
            f"Profile not found: {chosen}",
            hint="Set SRE_PROFILE, pass --profile, or rerun install.py.",
        )
    try:
        raw = tomllib.loads(chosen.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ValidationError(f"Profile {chosen} is not valid TOML: {e}") from e
    return _parse_profile(chosen, raw)


def _resolve_profile_path(path: Path | None, user: "UserConfig | None") -> Path:
    if path is not None:
        return Path(path).expanduser()
    env = os.environ.get("SRE_PROFILE")
    if env:
        return Path(env).expanduser()
    if user is None:
        user = load_user_config(Paths(sre_home()))
    if user.profile:
        return Path(user.profile).expanduser()
    found = sorted((toolkit_root() / "profiles").glob("*.toml"))
    if len(found) == 1:
        return found[0]
    raise ValidationError(
        "No team profile selected",
        hint="Set SRE_PROFILE or rerun install.py --profile <file>.",
    )


# --------------------------------------------------------------------------- user config


@dataclass
class UserConfig:
    profile: str | None = None
    python: str | None = None
    toolkit_root: str | None = None
    credentials_backend: str = "auto"
    activity_repos: list[str] = field(default_factory=list)
    ca_bundle: str | None = None
    apply_dialog: bool | None = None


def load_user_config(paths: Paths) -> UserConfig:
    if not paths.config.is_file():
        return UserConfig()
    try:
        raw = tomllib.loads(paths.config.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ValidationError(f"{paths.config} is not valid TOML: {e}") from e
    creds = raw.get("credentials", {}) if isinstance(raw.get("credentials"), dict) else {}
    act = raw.get("activity", {}) if isinstance(raw.get("activity"), dict) else {}
    net = raw.get("network", {}) if isinstance(raw.get("network"), dict) else {}
    saf = raw.get("safety", {}) if isinstance(raw.get("safety"), dict) else {}
    repos = act.get("repos", [])
    return UserConfig(
        profile=raw.get("profile") or None,
        python=raw.get("python") or None,
        toolkit_root=raw.get("toolkit_root") or None,
        credentials_backend=creds.get("backend", "auto") or "auto",
        activity_repos=[r for r in repos if isinstance(r, str)] if isinstance(repos, list) else [],
        ca_bundle=net.get("ca_bundle") or None,
        apply_dialog=saf.get("apply_dialog") if isinstance(saf.get("apply_dialog"), bool) else None,
    )


def write_user_config(paths: Paths, values: dict[str, Any]) -> None:
    """Merge `values` (UserConfig field names) into config.toml and rewrite it."""
    current = load_user_config(paths)
    merged = {**current.__dict__, **values}
    lines = [
        "# SRE toolkit — your personal settings. Written by install.py; you may edit the values.",
        "# Secrets never go here: use `sre auth`.",
        "",
    ]
    for key in ("profile", "python", "toolkit_root"):
        if merged.get(key):
            lines.append(f"{key} = {toml_value(merged[key])}")
    lines += ["", "[credentials]", "# auto | keychain | wincred | secret-service | file",
              f"backend = {toml_value(merged.get('credentials_backend') or 'auto')}"]
    lines += ["", "[activity]", "# Local clones `sre activity` scans for your commits.",
              f"repos = {toml_value(list(merged.get('activity_repos') or []))}"]
    lines += ["", "[network]", "# Path to a PEM bundle if your network re-signs TLS (corporate proxy).",
              f"ca_bundle = {toml_value(merged.get('ca_bundle') or '')}"]
    if merged.get("apply_dialog") is not None:
        lines += ["", "[safety]", f"apply_dialog = {toml_value(bool(merged['apply_dialog']))}"]
    paths.home.mkdir(parents=True, exist_ok=True)
    paths.config.write_text("\n".join(lines) + "\n", encoding="utf-8")


_TOML_ESCAPES = {"\\": "\\\\", '"': '\\"', "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}


def toml_value(value: Any) -> str:
    """Render a str, bool, int or list of those as TOML."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, str):
        out = []
        for ch in value:
            if ch in _TOML_ESCAPES:
                out.append(_TOML_ESCAPES[ch])
            elif ord(ch) < 0x20 or ord(ch) == 0x7F:
                out.append(f"\\u{ord(ch):04x}")
            else:
                out.append(ch)
        return '"' + "".join(out) + '"'
    raise TypeError(f"cannot render {type(value).__name__} as TOML")
