"""Is this clone of the toolkit behind its upstream branch? Used by `sre doctor`.

`git fetch` only updates the clone's remote-tracking refs; nothing is pulled or written to the working tree.
Git never prompts: no terminal is attached and GIT_TERMINAL_PROMPT=0, so a missing sign-in fails fast.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

FETCH_TIMEOUT = 20


def _git(root: Path, *args: str, timeout: int = 10) -> subprocess.CompletedProcess:
    argv = ["git", "-C", str(root), *args]
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
                              start_new_session=sys.platform != "win32")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, "", f"timed out after {timeout} s")
    except OSError as e:
        return subprocess.CompletedProcess(argv, 127, "", str(e))


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def upstream_status(root: Path, python: str, fetch: bool = True) -> tuple[str, str, str]:
    """(status, detail, hint) for the doctor's `updates` check; status is ok, warn or skip, never fail."""
    if not shutil.which("git"):
        return "skip", "git is not installed: cannot check for updates", ""
    top = _git(root, "rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != Path(root).resolve():
        return "skip", f"{root} is not a git clone: get updates from whoever shared the toolkit", ""
    branch = _git(root, "symbolic-ref", "-q", "--short", "HEAD")
    if branch.returncode != 0:
        return "skip", "not on a branch (a release tag?): cannot tell whether a newer version exists", ""
    up = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if up.returncode != 0:
        return "skip", f"branch {branch.stdout.strip()} has no upstream: there is nothing to pull from", ""
    upstream = up.stdout.strip()
    if fetch:
        res = _git(root, "fetch", "--quiet", timeout=FETCH_TIMEOUT)
        if res.returncode != 0:
            why = (res.stderr.strip().splitlines() or ["git fetch failed"])[-1]
            return "warn", f"could not check {upstream}: {why}", \
                "Check your network or VPN (and git sign-in), then run `sre doctor` again."
    counts = _git(root, "rev-list", "--left-right", "--count", "HEAD...@{u}")
    try:
        ahead, behind = (int(x) for x in counts.stdout.split())
    except ValueError:
        return "warn", f"could not compare with {upstream}: {counts.stderr.strip() or 'git rev-list failed'}", ""
    local = f"; {_plural(ahead, 'local commit')} not on {upstream}" if ahead else ""
    if behind:
        cmd = f"cd {shlex.quote(str(root))} && git pull && {shlex.quote(python)} install.py"
        return "warn", f"{_plural(behind, 'new commit')} on {upstream}{local}", \
            f"Update: {cmd} — then restart your clients."
    return "ok", f"up to date with {upstream}{local}", ""
