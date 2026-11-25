"""What I did: commits (git), pull requests (gh), agent sessions (worklog) and carried-over items."""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Callable

from . import clock
from .errors import ValidationError

_REL = re.compile(r"^(\d+)([dh])$")
Runner = Callable[..., subprocess.CompletedProcess]


def _midnight(dt: datetime) -> datetime:
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def previous_working_day(now: datetime) -> datetime:
    day = _midnight(now) - timedelta(days=1)
    while day.weekday() >= 5:  # Saturday, Sunday
        day -= timedelta(days=1)
    return day


def parse_since(value: str, now: datetime, last_sweep: datetime | None = None, tz: tzinfo | None = None) -> datetime:
    """today | yesterday (previous working day) | Nd | Nh | last-sweep | YYYY-MM-DD → an aware datetime."""
    local = now.astimezone(tz) if tz else now.astimezone()
    v = (value or "").strip().lower()
    if v == "today":
        return _midnight(local)
    if v == "yesterday":
        return previous_working_day(local)
    if v == "last-sweep":
        return last_sweep if last_sweep else previous_working_day(local)
    m = _REL.match(v)
    if m:
        amount = int(m.group(1))
        return local - (timedelta(days=amount) if m.group(2) == "d" else timedelta(hours=amount))
    try:
        day = datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        raise ValidationError(f"cannot read --since '{value}'",
                              hint="Use today, yesterday, last-sweep, 2d, 6h or a date like 2026-11-24.") from None
    return day.replace(tzinfo=local.tzinfo)


def extract_ids(text: str, prefixes) -> list[str]:
    if not text:
        return []
    alternatives = "|".join(sorted((re.escape(p) for p in prefixes), key=len, reverse=True))
    found = re.findall(rf"(?<![A-Za-z0-9])((?:{alternatives})\d+)(?![A-Za-z0-9])", text, flags=re.I)
    return list(dict.fromkeys(f.upper() for f in found))


def _run(runner: Runner | None, argv: list[str], cwd: str | Path | None = None, env: dict | None = None,
         timeout: int = 15) -> subprocess.CompletedProcess | None:
    try:
        return (runner or subprocess.run)(argv, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                                          timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None


def git_out(args: list[str], cwd: str | Path, runner: Runner | None = None) -> str:
    proc = _run(runner, ["git", "-C", str(cwd), *args])
    return proc.stdout.strip() if proc is not None and proc.returncode == 0 else ""


def repo_root(path: str | Path, runner: Runner | None = None) -> Path | None:
    top = git_out(["rev-parse", "--show-toplevel"], path, runner) if Path(path).is_dir() else ""
    return Path(top) if top else None


def find_repos(patterns: list[str], runner: Runner | None = None) -> list[Path]:
    repos: list[Path] = []
    for pattern in patterns:
        for match in sorted(glob.glob(os.path.expanduser(pattern))) or [os.path.expanduser(pattern)]:
            root = repo_root(match, runner)
            if root and root not in repos:
                repos.append(root)
    return repos


def git_commits(repo: Path, since: datetime, prefixes, runner: Runner | None = None) -> tuple[list[dict], list[str]]:
    email = git_out(["config", "user.email"], repo, runner)
    if not email:
        return [], [f"{repo.name}: git user.email is not set, commits skipped"]
    proc = _run(runner, ["git", "-C", str(repo), "log", "--all", "--no-merges", "-F", f"--author={email}",
                         f"--since={since.isoformat()}", "--format=%h%x1f%aI%x1f%s%x1f%D"])
    if proc is None or proc.returncode != 0:
        return [], []  # an empty repository or no git: nothing to report
    commits = []
    for line in proc.stdout.splitlines():
        parts = line.split("\x1f")
        if len(parts) < 4:
            continue
        sha, date, subject, refs = parts[:4]
        commits.append({"repo": repo.name, "sha": sha, "date": date, "subject": subject, "refs": refs,
                        "ids": extract_ids(f"{subject} {refs}", prefixes)})
    return commits, []


def gh_prs(since: datetime, github, prefixes, runner: Runner | None = None) -> tuple[list[dict], str | None]:
    if shutil.which("gh") is None:
        return [], "gh is not installed: pull requests are skipped (install the GitHub CLI and run `gh auth login`)"
    argv = ["gh", "search", "prs", "--author", "@me", "--updated", f">={since:%Y-%m-%d}",
            "--json", "number,title,url,state,repository,updatedAt,isDraft", "--limit", "50"]
    if github.org:
        argv += ["--owner", github.org]
    env = dict(os.environ)
    if github.host and github.host != "github.com":
        env["GH_HOST"] = github.host
    proc = _run(runner, argv, env=env, timeout=30)
    if proc is None or proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()[:1] if proc is not None else ["did not run"]
        return [], f"gh search failed: {detail[0] if detail else 'unknown error'}"
    try:
        rows = json.loads(proc.stdout or "[]")
    except ValueError:
        return [], "gh returned something that is not JSON"
    prs = []
    for r in rows:
        repo = r.get("repository") or {}
        prs.append({"repo": repo.get("nameWithOwner") or repo.get("name", ""), "number": r.get("number"),
                    "title": r.get("title", ""), "url": r.get("url", ""), "state": r.get("state", ""),
                    "updated": r.get("updatedAt", ""), "draft": bool(r.get("isDraft")),
                    "ids": extract_ids(r.get("title", ""), prefixes)})
    return prs, None


def collect(paths, profile, user_cfg, since: datetime, *, runner: Runner | None = None,
            cwd: str | Path | None = None, extra_repos: list[str] | None = None) -> dict:
    from . import state, worklog

    prefixes = profile.id_prefixes()
    sessions = worklog.read_entries(paths, since)
    repos = find_repos(list(user_cfg.activity_repos) + list(extra_repos or []), runner)
    for e in sessions:
        root = e.get("repo_path")
        if root and Path(root).is_dir() and Path(root) not in repos:
            repos.append(Path(root))
    here = repo_root(cwd or os.getcwd(), runner)
    if here and here not in repos:
        repos.append(here)
    commits, warnings = [], []
    for repo in repos:
        found, warn = git_commits(repo, since, prefixes, runner)
        commits += found
        warnings += warn
    commits.sort(key=lambda c: c["date"], reverse=True)
    prs, warn = gh_prs(since, profile.github, prefixes)
    if warn:
        warnings.append(warn)
    return {"since": clock.iso(since), "repos": [str(r) for r in repos], "commits": commits, "prs": prs,
            "sessions": sessions, "carryover": state.carryover(paths), "warnings": warnings}
