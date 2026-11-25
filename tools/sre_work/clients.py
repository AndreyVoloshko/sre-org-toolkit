"""install.py / uninstall.py: put skills, the agent, hooks and approval rules into Copilot and Claude Code.

Existing client settings are merged, never replaced; every file that changes is backed up first.
VS Code settings with comments (JSONC) are left untouched and the snippet is printed instead.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, TextIO

from . import __version__
from .config import Paths, load_profile, sre_home, toolkit_root, write_user_config
from .errors import SreError

MARKER = ".sre-toolkit"
INSTALLED_MARK = "<!-- installed by sre-toolkit install.py; rerun it to update -->"
COPILOT_AGENT_TOOLS = '["execute", "read", "search"]'
CLAUDE_AGENT_TOOLS = "Bash, Read, Grep, Glob"
READ_COMMANDS = ("version", "profile", "doctor", "whoami", "search", "get", "mine", "iteration", "discover", "plan",
                 "activity", "worklog", "carryover", "snow", "redact", "handoff")
GENERIC_DENY = ["Read(~/.sre-toolkit/credentials.toml)", "Edit(~/.sre-toolkit/**)",
                "Bash(security find-generic-password *)", "Bash(security dump-keychain *)"]
VSCODE_KEY = "chat.tools.terminal.autoApprove"
VSCODE_RULES = {
    r"/sre\.py['\"]?\s+apply\b/": False,
    r"/sre\.py['\"]?\s+auth\b/": False,
    r"/sre\.py['\"]?\s+(?:" + "|".join(READ_COMMANDS) + r")\b/": True,
}
CLAUDE_HOOK_TAG = "worklog add --source claude-code"


# --------------------------------------------------------------------------- locations and commands


def interpreter() -> str:
    """The Python running this install; a venv's base interpreter so deleting the venv does not break skills."""
    exe = sys.executable
    base = getattr(sys, "_base_executable", None)
    if sys.prefix != sys.base_prefix and base and os.path.exists(base):
        exe = base
    return exe


def sre_commands(python: str, sre_py: Path, windows: bool | None = None) -> tuple[str, str]:
    """(command for skills/bash, command for PowerShell)."""
    windows = sys.platform == "win32" if windows is None else windows
    ps = f"& '{python.replace(chr(39), chr(39) * 2)}' '{str(sre_py).replace(chr(39), chr(39) * 2)}'"
    if windows:
        fwd = [p.replace("\\", "/") for p in (python, str(sre_py))]
        posix = " ".join(f'"{p}"' if " " in p else p for p in fwd)
    else:
        posix = f"{shlex.quote(python)} {shlex.quote(str(sre_py))}"
    return posix, ps


def copilot_home() -> Path:
    return Path(os.environ["COPILOT_HOME"]).expanduser() if os.environ.get("COPILOT_HOME") else Path.home() / ".copilot"


def claude_home() -> Path:
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env).expanduser() if env else Path.home() / ".claude"


def vscode_settings_paths() -> list[Path]:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return [base / variant / "User" / "settings.json" for variant in ("Code", "Code - Insiders")
            if (base / variant / "User").is_dir()]


def render(text: str, sre: str, sre_ps: str, skills_dir: Path | None = None) -> str:
    out = text.replace("{{SRE_PS}}", sre_ps).replace("{{SRE}}", sre)
    out = out.replace("{{TOOLKIT_ROOT}}", str(toolkit_root()))
    if skills_dir is not None:
        out = out.replace("{{SKILLS_DIR}}", str(skills_dir))
    return out


def _render_json(node: Any, sre: str, sre_ps: str) -> Any:
    if isinstance(node, dict):
        return {k: _render_json(v, sre, sre_ps) for k, v in node.items()}
    if isinstance(node, list):
        return [_render_json(v, sre, sre_ps) for v in node]
    return render(node, sre, sre_ps) if isinstance(node, str) else node


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _dump(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


# --------------------------------------------------------------------------- what install.py writes
# The installer and `sre doctor` both use these, so "would install.py change anything?" has one answer.

CLIENT_LABEL = {"copilot": "Copilot", "claude": "Claude Code"}


def skill_sources(root: Path) -> list[Path]:
    return [d for d in sorted((root / "skills").iterdir()) if d.is_dir() and not d.name.startswith(("_", "."))]


def _rendered(path: Path, sre: str, sre_ps: str) -> bytes:
    if path.suffix == ".md":
        return render(path.read_text(encoding="utf-8"), sre, sre_ps).encode("utf-8")
    return path.read_bytes()


def _files_under(folder: Path) -> dict[str, Path]:
    """Relative path → file. Dot files (the ownership marker, .DS_Store) are not part of a skill."""
    if not folder.is_dir():
        return {}
    files = {}
    for f in sorted(folder.rglob("*")):
        rel = f.relative_to(folder)
        if f.is_file() and not any(part.startswith(".") for part in rel.parts):
            files[rel.as_posix()] = f
    return files


def skill_files(src: Path, shared: Path, sre: str, sre_ps: str) -> dict[str, bytes]:
    """Relative path → content of one installed skill folder; `skills/_shared/*.md` goes into its references/."""
    files = {rel: _rendered(f, sre, sre_ps) for rel, f in _files_under(src).items()}
    for f in sorted(shared.glob("*.md")):
        files[f"references/{f.name}"] = _rendered(f, sre, sre_ps)
    return files


def client_files(root: Path, client: str, base: Path, sre: str, sre_ps: str) -> dict[Path, bytes]:
    """The agent, and for Copilot the session-end hook, that install.py writes into one client's home."""
    agent_src = (root / "agents" / "work-tracker.md").read_text(encoding="utf-8")
    if client == "copilot":
        hook = _render_json(json.loads((root / "hooks" / "copilot-cli.json").read_text(encoding="utf-8")), sre, sre_ps)
        return {base / "agents" / "work-tracker.agent.md":
                _agent_text(agent_src, COPILOT_AGENT_TOOLS, sre, sre_ps, base / "skills").encode("utf-8"),
                base / "hooks" / "sre-worklog.json": _dump(hook).encode("utf-8")}
    return {base / "agents" / "work-tracker.md":
            _agent_text(agent_src, CLAUDE_AGENT_TOOLS, sre, sre_ps, base / "skills").encode("utf-8")}


def _kind(path: Path) -> str:
    return "hook" if path.parent.name == "hooks" else "agent"


def _plain_json(path: Path) -> dict | None:
    """A settings file as a dict: {} when it is missing, None when it is not plain JSON and cannot be checked."""
    if not path.exists():
        return {}
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw) if raw.strip() else {}
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def install_drift(manifest: dict, root: Path | None = None) -> list[str]:
    """What rerunning install.py would change; empty when the installed copies match this toolkit."""
    root = root or toolkit_root()
    targets = manifest.get("targets")
    if not isinstance(targets, list):
        return ["installed by an older install.py"]
    sre, sre_ps = sre_commands(manifest.get("python") or interpreter(), root / "tools" / "sre.py")
    shared = root / "skills" / "_shared"
    sources = skill_sources(root)
    names = {s.name for s in sources}
    stale: list[str] = []
    for target in targets:
        client, base = str(target.get("client")), Path(str(target.get("base")))
        if client not in CLIENT_LABEL:
            continue
        label = CLIENT_LABEL[client]
        for s in sources:
            installed = {rel: f.read_bytes() for rel, f in _files_under(base / "skills" / s.name).items()}
            if installed != skill_files(s, shared, sre, sre_ps):
                stale.append(f"{label} skill {s.name}")
        for marker in sorted((base / "skills").glob(f"*/{MARKER}")):
            if marker.parent.name not in names:
                stale.append(f"{label} skill {marker.parent.name} (no longer in the toolkit)")
        for path, content in client_files(root, client, base, sre, sre_ps).items():
            if not path.is_file() or path.read_bytes() != content:
                stale.append(f"{label} {_kind(path)}")
    for entry in manifest.get("settings") or []:
        data = _plain_json(Path(str(entry.get("path"))))
        if data is None:
            continue  # has comments: install.py prints the rules to paste instead of merging
        if entry.get("kind") == "claude-settings" and merge_claude(data, sre) != data:
            stale.append("Claude Code settings")
        elif entry.get("kind") == "vscode-settings" and merge_vscode(data) != data:
            stale.append("VS Code settings")
    return stale


# --------------------------------------------------------------------------- settings merges


def claude_rules(sre: str) -> dict[str, list[str]]:
    allow = []
    for c in READ_COMMANDS:
        allow += [f"Bash({sre} {c})", f"Bash({sre} {c} *)"]
    return {"ask": [f"Bash({sre} apply *)"], "allow": allow,
            "deny": [f"Bash({sre} auth)", f"Bash({sre} auth *)", *GENERIC_DENY]}


def _is_sre_rule(rule: str) -> bool:
    return "tools/sre.py" in rule or "tools\\sre.py" in rule


def merge_claude(data: dict, sre: str) -> dict:
    new = deepcopy(data)
    perms = new.setdefault("permissions", {})
    wanted = claude_rules(sre)
    for kind in ("allow", "ask", "deny"):
        current = perms.get(kind, [])
        kept = [r for r in current if not (_is_sre_rule(r) and r not in wanted[kind])]  # stale paths
        for r in wanted[kind]:
            if r not in kept:
                kept.append(r)
        perms[kind] = kept
    hook_cmd = f"{sre} {CLAUDE_HOOK_TAG}"
    entries = new.setdefault("hooks", {}).setdefault("SessionEnd", [])
    cleaned = []
    present = False
    for entry in entries:
        hooks = [h for h in entry.get("hooks", []) if not (CLAUDE_HOOK_TAG in h.get("command", "")
                                                           and h.get("command") != hook_cmd)]
        present = present or any(h.get("command") == hook_cmd for h in hooks)
        if hooks or not entry.get("hooks"):
            cleaned.append({**entry, "hooks": hooks})
    if not present:
        cleaned.append({"hooks": [{"type": "command", "command": hook_cmd, "timeout": 15}]})
    new["hooks"]["SessionEnd"] = cleaned
    return new


def unmerge_claude(data: dict, added_generic: list[str]) -> dict:
    new = deepcopy(data)
    perms = new.get("permissions", {})
    for kind in ("allow", "ask", "deny"):
        if kind in perms:
            perms[kind] = [r for r in perms[kind] if not _is_sre_rule(r) and r not in added_generic]
            if not perms[kind]:
                del perms[kind]
    if "permissions" in new and not new["permissions"]:
        del new["permissions"]
    session_end = new.get("hooks", {}).get("SessionEnd")
    if session_end is not None:
        kept = []
        for entry in session_end:
            hooks = [h for h in entry.get("hooks", []) if CLAUDE_HOOK_TAG not in h.get("command", "")]
            if hooks:
                kept.append({**entry, "hooks": hooks})
        if kept:
            new["hooks"]["SessionEnd"] = kept
        else:
            del new["hooks"]["SessionEnd"]
        if not new["hooks"]:
            del new["hooks"]
    return new


def merge_vscode(data: dict) -> dict:
    new = deepcopy(data)
    rules = dict(new.get(VSCODE_KEY) or {})
    rules.update(VSCODE_RULES)
    new[VSCODE_KEY] = rules
    return new


def unmerge_vscode(data: dict) -> dict:
    new = deepcopy(data)
    rules = new.get(VSCODE_KEY)
    if isinstance(rules, dict):
        for k in list(rules):
            if k in VSCODE_RULES or "sre\\.py" in k:
                del rules[k]
        if not rules:
            del new[VSCODE_KEY]
    return new


def vscode_snippet() -> str:
    return f'"{VSCODE_KEY}": ' + json.dumps(VSCODE_RULES, indent=2)


# --------------------------------------------------------------------------- the installer


class Installer:
    def __init__(self, out: TextIO, dry_run: bool):
        self.out = out
        self.dry_run = dry_run
        self.files: list[dict] = []
        self.settings: list[dict] = []

    def log(self, msg: str) -> None:
        self.out.write(msg.rstrip("\n") + "\n")

    def do(self, description: str, action: Callable[[], None]) -> None:
        if self.dry_run:
            self.log(f"would {description}")
        else:
            action()
            self.log(f"✓ {description}")

    def write_file(self, path: Path, content: bytes, kind: str) -> None:
        def act() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.read_bytes() != content and not self._ours(path):
                shutil.copy2(path, path.with_name(f"{path.name}.sre-backup-{_stamp()}"))
            path.write_bytes(content)

        self.do(f"write {path}", act)
        self.files.append({"kind": kind, "path": str(path)})

    @staticmethod
    def _ours(path: Path) -> bool:
        try:
            text = path.read_text(encoding="utf-8")
            return INSTALLED_MARK in text or "worklog add --source" in text
        except OSError:
            return False

    def skill(self, src: Path, dest: Path, files: dict[str, bytes]) -> None:
        def act() -> None:
            if dest.exists():
                if (dest / MARKER).exists():
                    shutil.rmtree(dest)
                else:
                    backup = dest.with_name(f"{dest.name}.bak-{_stamp()}")
                    dest.rename(backup)
                    self.log(f"  moved your existing {dest.name} to {backup}")
            for rel, content in files.items():
                target = dest / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            (dest / MARKER).write_text(json.dumps({"source": str(src), "version": __version__}) + "\n")

        self.do(f"install skill {dest}", act)
        self.files.append({"kind": "skill", "path": str(dest / "SKILL.md")})

    def remove_old_skills(self, skills_dir: Path, keep: set[str]) -> None:
        """Skills an earlier install.py put here that this toolkit no longer ships. Only folders with our marker."""
        for marker in sorted(skills_dir.glob(f"*/{MARKER}")):
            old = marker.parent
            if old.name not in keep:
                self.do(f"remove old skill {old}", lambda d=old: shutil.rmtree(d))

    def json_settings(self, path: Path, merge: Callable[[dict], dict], kind: str, snippet: str) -> bool:
        raw = path.read_text(encoding="utf-8") if path.exists() else ""
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError:
            data = None
        if not isinstance(data, dict):
            self.log(f"! {path} is not plain JSON (comments?), so it was not changed. Add this yourself:\n{snippet}")
            self.settings.append({"kind": kind, "path": str(path), "applied": False})
            return False
        new = merge(data)
        if new == data:
            self.log(f"✓ {path} already up to date")
        else:
            def act() -> None:
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    shutil.copy2(path, path.with_name(f"{path.name}.sre-backup-{_stamp()}"))
                path.write_text(_dump(new), encoding="utf-8")

            self.do(f"update {path}", act)
        self.settings.append({"kind": kind, "path": str(path), "applied": True})
        return True


def _agent_text(source: str, tools: str, sre: str, sre_ps: str, skills_dir: Path) -> str:
    _, front, body = source.split("---", 2)
    lines = [ln for ln in front.strip().splitlines() if ln.split(":", 1)[0].strip() in ("name", "description")]
    header = "---\n" + "\n".join(lines) + f"\ntools: {tools}\n---\n{INSTALLED_MARK}\n\n"
    return header + render(body.lstrip("\n"), sre, sre_ps, skills_dir)


def install_main(argv: list[str] | None = None, stdout: TextIO | None = None) -> int:
    out = stdout or sys.stdout
    root = toolkit_root()
    ap = argparse.ArgumentParser(prog="install.py", description="Install the SRE toolkit for Copilot and Claude Code.")
    ap.add_argument("--profile", help="team profile (default: the only file in profiles/)")
    ap.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    ap.add_argument("--no-copilot", action="store_true")
    ap.add_argument("--no-claude", action="store_true")
    ap.add_argument("--no-vscode", action="store_true")
    ap.add_argument("--no-doctor", action="store_true", help="skip the offline doctor run at the end")
    args = ap.parse_args(argv)

    profiles = sorted((root / "profiles").glob("*.toml"))
    profile_path = Path(args.profile).expanduser().resolve() if args.profile else (profiles[0] if len(profiles) == 1 else None)
    if profile_path is None:
        out.write("install.py: choose a profile with --profile profiles/<team>.toml\n")
        return 2
    try:
        load_profile(profile_path)
    except SreError as e:
        out.write(f"install.py: {e.message}\n" + "".join(f"  - {d}\n" for d in e.details))
        return 2

    py = interpreter()
    sre, sre_ps = sre_commands(py, root / "tools" / "sre.py")
    inst = Installer(out, args.dry_run)
    paths = Paths(sre_home())
    out.write(f"SRE toolkit {__version__} — Python {sys.version.split()[0]} at {py}\n")
    for tool in ("git", "gh"):
        if not shutil.which(tool):
            out.write(f"! {tool} is not installed: {'activity and standups miss commits' if tool == 'git' else 'PRs are left out'}\n")

    def config() -> None:
        paths.ensure()
        write_user_config(paths, {"profile": str(profile_path), "python": py, "toolkit_root": str(root)})

    inst.do(f"write {paths.config}", config)
    sources = skill_sources(root)
    shared = root / "skills" / "_shared"
    clients: list[str] = []
    added_generic: list[str] = []
    targets: list[tuple[str, Path]] = []
    if not args.no_copilot:
        targets.append(("copilot", copilot_home()))
    if not args.no_claude:
        targets.append(("claude", claude_home()))

    for client, base in targets:
        clients.append(CLIENT_LABEL[client])
        for s in sources:
            inst.skill(s, base / "skills" / s.name, skill_files(s, shared, sre, sre_ps))
        inst.remove_old_skills(base / "skills", {s.name for s in sources})
        for path, content in client_files(root, client, base, sre, sre_ps).items():
            inst.write_file(path, content, _kind(path))
        if client != "claude":
            continue
        settings_path = base / "settings.json"
        before = {}
        try:
            before = json.loads(settings_path.read_text()) if settings_path.exists() else {}
        except ValueError:
            pass
        existing = set((before.get("permissions") or {}).get("deny", [])) if isinstance(before, dict) else set()
        added_generic = [r for r in GENERIC_DENY if r not in existing]
        inst.json_settings(settings_path, lambda d: merge_claude(d, sre), "claude-settings",
                           json.dumps(claude_rules(sre), indent=2))

    if not args.no_vscode:
        for path in vscode_settings_paths():
            clients.append("VS Code") if "VS Code" not in clients else None
            inst.json_settings(path, merge_vscode, "vscode-settings", vscode_snippet())

    if not args.dry_run:
        previous = {}
        if paths.manifest.exists():
            try:
                previous = json.loads(paths.manifest.read_text())
            except ValueError:
                previous = {}
        manifest = {
            "version": __version__, "installed_at": datetime.now().isoformat(timespec="seconds"),
            "toolkit_root": str(root), "python": py, "profile": str(profile_path), "clients": clients,
            "targets": [{"client": client, "base": str(base)} for client, base in targets],
            "files": inst.files, "settings": inst.settings,
            "added_generic_rules": sorted(set(previous.get("added_generic_rules", [])) | set(added_generic)),
        }
        paths.manifest.write_text(_dump(manifest), encoding="utf-8")

    out.write("\nNext steps\n"
              f"  1. Store your Rally keys — in your own terminal, never through an agent:\n       {sre} auth\n"
              f"  2. Once the Rally project, workflow and FEAs/TFs exist:\n       {sre} discover\n"
              f"     then fill in {profile_path}\n"
              f"  3. Check everything:\n       {sre} doctor\n"
              "  4. Restart VS Code, Copilot CLI and Claude Code so they load the skills.\n")
    if not args.dry_run and not args.no_doctor:
        from .cli import main as cli_main

        out.write("\n")
        cli_main(["doctor", "--offline"], stdout=out, stderr=out)
    return 0


def uninstall_main(argv: list[str] | None = None, stdout: TextIO | None = None) -> int:
    out = stdout or sys.stdout
    ap = argparse.ArgumentParser(prog="uninstall.py", description="Remove the SRE toolkit from Copilot and Claude Code.")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--purge", action="store_true",
                    help="also delete ~/.sre-toolkit (plans, worklog, audit, config) and the stored credentials")
    args = ap.parse_args(argv)
    paths = Paths(sre_home())
    inst = Installer(out, args.dry_run)
    manifest: dict = {}
    if paths.manifest.exists():
        try:
            manifest = json.loads(paths.manifest.read_text())
        except ValueError:
            manifest = {}
    files = manifest.get("files") or []
    if not files:  # no manifest: look in the usual places
        for base in (copilot_home(), claude_home()):
            for marker in (base / "skills").glob(f"*/{MARKER}"):
                files.append({"kind": "skill", "path": str(marker.parent / "SKILL.md")})
        files += [{"kind": "agent", "path": str(copilot_home() / "agents" / "work-tracker.agent.md")},
                  {"kind": "agent", "path": str(claude_home() / "agents" / "work-tracker.md")},
                  {"kind": "hook", "path": str(copilot_home() / "hooks" / "sre-worklog.json")}]
    for f in files:
        path = Path(f["path"])
        if f["kind"] == "skill":
            skill_dir = path.parent
            if (skill_dir / MARKER).exists():
                inst.do(f"remove {skill_dir}", lambda d=skill_dir: shutil.rmtree(d))
        elif path.exists():
            inst.do(f"remove {path}", lambda p=path: p.unlink())
    added = manifest.get("added_generic_rules", GENERIC_DENY)
    settings = manifest.get("settings") or [{"kind": "claude-settings", "path": str(claude_home() / "settings.json")}] + \
        [{"kind": "vscode-settings", "path": str(p)} for p in vscode_settings_paths()]
    for s in settings:
        path = Path(s["path"])
        if not path.exists():
            continue
        merge = (lambda d: unmerge_claude(d, added)) if s["kind"] == "claude-settings" else unmerge_vscode
        inst.json_settings(path, merge, s["kind"], "(remove the sre.py rules by hand)")
    if args.purge:
        from .credentials import KNOWN_KEYS, CredentialStore, make_backend
        from .config import load_user_config

        def purge() -> None:
            store = CredentialStore(make_backend(load_user_config(paths).credentials_backend, paths))
            for key in KNOWN_KEYS:
                try:
                    store.delete(key)
                except SreError as e:
                    out.write(f"! could not delete {key}: {e.message}\n")
            shutil.rmtree(paths.home, ignore_errors=True)

        inst.do(f"delete stored credentials and {paths.home}", purge)
    elif paths.manifest.exists():
        inst.do(f"remove {paths.manifest}", lambda: paths.manifest.unlink())
        out.write(f"Kept {paths.home} (config, plans, audit) and your stored credentials; --purge removes them.\n")
    return 0
