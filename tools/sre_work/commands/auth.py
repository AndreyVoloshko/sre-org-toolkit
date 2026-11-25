"""`sre auth`: the single place to provide credentials. Run it in your own terminal only."""

from __future__ import annotations

import argparse
import getpass

from .. import audit
from ..credentials import ENV_VARS, KNOWN_KEYS, describe_backend
from ..errors import SreError, ValidationError
from ..output import table

SECRET_KEYS = {"rally.ro", "rally.rw", "snow.password", "snow.apikey"}


def register(sub, common) -> None:
    p = sub.add_parser("auth", parents=[common], help="store credentials securely (run in your own terminal)")
    p.add_argument("--no-check", action="store_true", help="do not validate keys against Rally")
    p.set_defaults(func=cmd_wizard)
    asub = p.add_subparsers(dest="auth_command", metavar="<action>")

    s = asub.add_parser("set", parents=[common], help="set one credential, or all when KEY is omitted")
    s.add_argument("key", nargs="?", choices=[k for k in KNOWN_KEYS if k != "toolkit.plan_key"])
    s.add_argument("--stdin", action="store_true", help="read the secret from stdin (pipe from a password manager)")
    s.add_argument("--no-check", action="store_true", help="do not validate keys against Rally")
    s.set_defaults(func=cmd_set)

    st = asub.add_parser("status", parents=[common], help="which credentials are set and where (never values)")
    st.add_argument("--check", action="store_true", help="validate Rally keys against Rally")
    st.set_defaults(func=cmd_status)

    d = asub.add_parser("delete", parents=[common], help="remove one credential")
    d.add_argument("key", choices=list(KNOWN_KEYS))
    d.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    d.set_defaults(func=cmd_delete)


def _who(ctx) -> str:
    return getattr(ctx, "_auth_user", None) or "local"


def _wizard_keys(ctx) -> list[str]:
    keys = ["rally.ro", "rally.rw"]
    try:
        snow = ctx.profile.servicenow
    except SreError:
        return keys
    if snow.enabled:
        keys += ["snow.apikey"] if snow.auth == "apikey" else ["snow.user", "snow.password"]
    return keys


def _require_tty(ctx, what: str) -> None:
    if not ctx.stdin.isatty():
        raise ValidationError(
            f"`sre auth {what}` must run in your own terminal",
            hint="Agents must never handle keys. Open a terminal and run the same command there, "
                 "or pipe the secret with --stdin.",
        )


def _check(ctx, key: str, value: str, enabled: bool) -> str | None:
    """Validate a Rally key; returns a short 'who' description, or None when not checked."""
    if not enabled or not key.startswith("rally."):
        return None
    from ..adapters.rally import validate_key  # imported lazily: needs the profile and network

    user = validate_key(ctx.profile, value, ctx.http)
    return f"{user.display_name or user.username} ({user.username})"


def _store(ctx, key: str, value: str, check: bool) -> None:
    who = _check(ctx, key, value, check)
    ctx.creds.set(key, value)
    audit.record(ctx.paths, event="auth.set", user=_who(ctx), fields=[key])
    note = f" — valid for {who}" if who else ""
    ctx.out.info(f"✓ {KNOWN_KEYS[key]} saved to {describe_backend(ctx.creds.backend)}{note}")
    env = ENV_VARS.get(key)
    if env and ctx.creds.environ.get(env):
        ctx.out.info(f"  note: {env} is set in your environment and takes precedence")


def cmd_wizard(ctx, args: argparse.Namespace) -> int:
    if getattr(args, "auth_command", None):
        return args.func(ctx, args)
    _require_tty(ctx, "")
    ctx.out.info(f"Credentials are stored in {describe_backend(ctx.creds.backend)}.")
    ctx.out.info("Press Enter to keep a value that is already set. Input is hidden.")
    for key in _wizard_keys(ctx):
        _prompt_one(ctx, key, check=not args.no_check)
    ctx.out.info("Done. Next: sre doctor")
    return 0


def _prompt_one(ctx, key: str, check: bool) -> None:
    state = "set" if ctx.creds.source(key) else "not set"
    prompt = f"{KNOWN_KEYS[key]} [{state}]: "
    value = getpass.getpass(prompt) if key in SECRET_KEYS else input(prompt)
    if value.strip():
        _store(ctx, key, value, check)


def cmd_set(ctx, args: argparse.Namespace) -> int:
    check = not args.no_check
    if args.stdin:
        if not args.key:
            raise ValidationError("--stdin needs a KEY", hint="e.g. sre auth set rally.ro --stdin")
        raw = ctx.stdin.read()
        value = raw[:-1] if raw.endswith("\n") else raw
        value = value[:-1] if value.endswith("\r") else value
        if "\n" in value.strip():
            raise ValidationError("--stdin expects exactly one secret (one line)")
        _store(ctx, args.key, value, check)
        return 0
    _require_tty(ctx, "set")
    for key in [args.key] if args.key else _wizard_keys(ctx):
        _prompt_one(ctx, key, check)
    return 0


def cmd_status(ctx, args: argparse.Namespace) -> int:
    rows = []
    for key, label in KNOWN_KEYS.items():
        source = ctx.creds.source(key)
        row = {"key": key, "description": label, "set": bool(source), "source": source, "valid_for": None}
        if args.check and source and key.startswith("rally."):
            try:
                row["valid_for"] = _check(ctx, key, ctx.creds.get(key) or "", True)
            except SreError as e:
                row["valid_for"] = f"invalid: {e.message}"
        rows.append(row)
    data = {"backend": ctx.creds.backend.name, "location": describe_backend(ctx.creds.backend), "credentials": rows}
    text = f"Store: {data['location']}\n" + table(
        ["KEY", "SET", "SOURCE", "DESCRIPTION"] + (["CHECK"] if args.check else []),
        [[r["key"], "yes" if r["set"] else "no", r["source"] or "-", r["description"]]
         + ([r["valid_for"] or "-"] if args.check else []) for r in rows],
    )
    ctx.out.emit(data, text)
    return 0


def cmd_delete(ctx, args: argparse.Namespace) -> int:
    if not args.yes:
        _require_tty(ctx, "delete")
        answer = input(f"Delete {args.key} from {describe_backend(ctx.creds.backend)}? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            ctx.out.info("Nothing deleted.")
            return 0
    existed = ctx.creds.delete(args.key)
    audit.record(ctx.paths, event="auth.delete", user=_who(ctx), fields=[args.key],
                 result="ok" if existed else "absent")
    ctx.out.info(f"{'Deleted' if existed else 'Not set'}: {args.key}")
    return 0
