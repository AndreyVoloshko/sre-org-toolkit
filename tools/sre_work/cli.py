"""`sre` command line: argument parsing, dispatch and exit codes."""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from typing import TextIO

from . import __version__
from .config import sre_home, toolkit_root
from .context import Context
from .errors import SreError, ValidationError
from .output import Printer


class _Parser(argparse.ArgumentParser):
    """Raise instead of exiting so usage errors use the same output and exit code (2)."""

    def error(self, message: str):  # type: ignore[override]
        raise ValidationError(message, hint=f"run: {self.prog} --help")


def _common() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output")
    common.add_argument("--profile", help="team profile file (TOML)")
    return common


def build_parser() -> argparse.ArgumentParser:
    common = _common()
    parser = _Parser(prog="sre", description="SRE work tracking over Rally. Only `apply` writes.")
    sub = parser.add_subparsers(dest="command", metavar="<command>", parser_class=_Parser)
    sub.required = True

    p = sub.add_parser("version", parents=[common], help="toolkit and Python version")
    p.set_defaults(func=cmd_version)
    p = sub.add_parser("profile", parents=[common], help="show the team profile: services, tags, states")
    p.set_defaults(func=cmd_profile)

    for register in _registrars():
        register(sub, common)
    return parser


def _registrars():
    """Command modules register their own subcommands."""
    from .commands import REGISTRARS

    return REGISTRARS


def cmd_version(ctx: Context, args: argparse.Namespace) -> int:
    data = {
        "version": __version__,
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "home": str(ctx.paths.home),
        "toolkit_root": str(toolkit_root()),
    }
    try:
        data["profile"] = str(ctx.profile.path)
    except SreError:
        data["profile"] = None
    text = "\n".join(f"{k}: {v}" for k, v in data.items())
    ctx.out.emit(data, text)
    return 0


def cmd_profile(ctx: Context, args: argparse.Namespace) -> int:
    p = ctx.profile
    data = {
        "path": str(p.path),
        "team": p.team,
        "tracker": p.tracker,
        "language": p.language,
        "services": p.services,
        "tags": p.tags,
        "required_fields": p.required_fields,
        "states": {t: {"field": s.field, "values": s.values, "done": s.done} for t, s in p.states.items()},
        "aliases": p.aliases,
        "parents": [{"id": x.id, "title": x.title, "use_for": x.use_for} for x in p.parents],
        "service_marking": {"mode": p.rally.service_mode, "field": p.rally.service_field,
                            "tag_prefix": p.rally.service_tag_prefix},
        "conventions": p.conventions,
        "limits": p.limits.__dict__,
        "servicenow_enabled": p.servicenow.enabled,
        "placeholders": p.placeholders(),
    }
    lines = [
        f"Profile {p.path}",
        f"team: {p.team} · tracker: {p.tracker} · item language: {p.language}",
        f"services: {', '.join(p.services)}",
        f"tags: {', '.join(p.tags)}",
    ]
    for t, s in p.states.items():
        lines.append(f"{t} states ({s.field}): {' → '.join(s.values)}; done: {', '.join(s.done)}")
    for x in p.parents:
        lines.append(f"parent {x.id}: {x.title} (for: {', '.join(x.use_for) or 'manual'})")
    if data["placeholders"]:
        lines.append("not filled in yet: " + ", ".join(data["placeholders"]))
    ctx.out.emit(data, "\n".join(lines))
    return 0


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None,
         stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    stderr = stderr if stderr is not None else sys.stderr
    argv = list(sys.argv[1:] if argv is None else argv)
    printer = Printer(stdout, stderr, json_mode="--json" in argv)
    try:
        args = build_parser().parse_args(argv)
    except SreError as e:
        printer.error(e)
        return e.exit_code
    except SystemExit as e:  # --help
        return int(e.code or 0)

    ctx = Context(args, stdin, stdout, stderr)
    try:
        return int(args.func(ctx, args) or 0)
    except SreError as e:
        ctx.out.error(e)
        return e.exit_code
    except KeyboardInterrupt:
        stderr.write("interrupted\n")
        return 130
    except Exception as e:  # noqa: BLE001 — last-resort guard: no tracebacks for users by default
        ctx.out.error(SreError(f"unexpected error: {type(e).__name__}: {e}",
                               hint="Set SRE_DEBUG=1 to see the traceback."))
        if os.environ.get("SRE_DEBUG"):
            traceback.print_exc(file=stderr)
        return 1
