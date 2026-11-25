"""Optional out-of-band confirmation for `sre apply`: a native macOS dialog listing the operations.

Off by default. When on, it holds even if a client is set to auto-approve terminal commands:
the agent cannot click the dialog. Plan text goes in as an AppleScript argument, never as code.
"""

from __future__ import annotations

import subprocess
import sys

from .errors import CancelledError, SreError
from .plans import Plan, describe_change
from .redact import format_summary

_SCRIPT = [
    "on run argv",
    'display dialog (item 1 of argv) with title "SRE toolkit — apply plan" buttons {"Cancel", "Apply"} '
    'default button "Cancel" cancel button "Cancel" with icon caution giving up after 120',
    "end run",
]


def dialog_text(plan: Plan, limit: int = 1500) -> str:
    lines = [f"Apply plan {plan.id} to {plan.tracker.capitalize()}?", ""]
    for i, op in enumerate(plan.operations, 1):
        if op["op"] == "create":
            lines.append(f"{i}. create {op['item']['type']}: {op['item']['title']}")
        else:
            lines.append(f"{i}. update {op['target']}: {describe_change(op)}")
    lines += ["", f"Redactions: {format_summary(plan.redactions)}"]
    text = "\n".join(lines)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def confirm_apply(plan: Plan, *, enabled: bool, runner=None, platform: str | None = None) -> None:
    if not enabled:
        return
    runner = runner or subprocess.run
    platform = platform or sys.platform
    if platform != "darwin":
        raise SreError("apply_dialog is on, but the confirmation dialog is only available on macOS",
                       hint="Set [safety] apply_dialog = false in the profile or ~/.sre-toolkit/config.toml.")
    argv = ["osascript"]
    for line in _SCRIPT:
        argv += ["-e", line]
    argv.append(dialog_text(plan))
    try:
        proc = runner(argv, capture_output=True, text=True, timeout=150)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CancelledError(f"plan {plan.id} was not approved: the dialog did not open ({e})") from e
    out = proc.stdout or ""
    if proc.returncode != 0 or "button returned:Apply" not in out or "gave up:true" in out:
        raise CancelledError(f"plan {plan.id} was not approved in the confirmation dialog; nothing was written")
