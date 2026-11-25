import io
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests import ROOT
from tests.helpers import TEST_PROFILE, TempHome

SKILLS = ["sre-capture-work", "sre-daily-sweep", "sre-log-progress", "sre-my-work"]


def vscode_settings(user_home: Path) -> Path:
    if sys.platform == "darwin":
        return user_home / "Library" / "Application Support" / "Code" / "User" / "settings.json"
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "Code" / "User" / "settings.json"
    return user_home / ".config" / "Code" / "User" / "settings.json"


class InstallTestCase(unittest.TestCase):
    def setUp(self):
        self.home_cm = TempHome()
        self.home = self.home_cm.__enter__()
        self.user = self.home.tmp / "user"
        self.user.mkdir()
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.user), "USERPROFILE": str(self.user),
                                                "APPDATA": str(self.user / "AppData")})
        self.env.start()
        self.vscode = vscode_settings(self.user)
        self.vscode.parent.mkdir(parents=True)

    def tearDown(self):
        self.env.stop()
        self.home_cm.__exit__(None, None, None)

    def install(self, *args):
        from sre_work.clients import install_main

        out = io.StringIO()
        code = install_main(["--profile", str(TEST_PROFILE), "--no-doctor", *args], stdout=out)
        return code, out.getvalue()

    def uninstall(self, *args):
        from sre_work.clients import uninstall_main

        out = io.StringIO()
        return uninstall_main(list(args), stdout=out), out.getvalue()

    @property
    def claude_settings(self) -> Path:
        return self.user / ".claude" / "settings.json"


class InstallTests(InstallTestCase):
    def test_install_creates_skills_agents_hooks_and_manifest(self):
        from sre_work.clients import interpreter

        code, out = self.install()
        self.assertEqual(code, 0, out)
        py = interpreter()
        for base in (self.user / ".copilot" / "skills", self.user / ".claude" / "skills"):
            for name in SKILLS:
                skill = base / name
                text = (skill / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn(str(ROOT / "tools" / "sre.py"), text)
                self.assertIn(py, text)
                self.assertNotIn("{{", text)
                self.assertTrue((skill / "references" / "rules.md").exists())
                self.assertTrue((skill / "references" / "plan-input.md").exists())
                self.assertTrue((skill / ".sre-toolkit").exists())
        self.assertTrue((self.user / ".claude" / "skills" / "sre-capture-work" / "references" / "examples.md").exists())
        copilot_agent = (self.user / ".copilot" / "agents" / "work-tracker.agent.md").read_text()
        self.assertIn('tools: ["execute", "read", "search"]', copilot_agent)
        self.assertIn(str(self.user / ".copilot" / "skills" / "sre-capture-work" / "SKILL.md"), copilot_agent)
        claude_agent = (self.user / ".claude" / "agents" / "work-tracker.md").read_text()
        self.assertIn("tools: Bash, Read, Grep, Glob", claude_agent)
        hook = json.loads((self.user / ".copilot" / "hooks" / "sre-worklog.json").read_text())
        self.assertIn("worklog add --source copilot-cli", hook["hooks"]["sessionEnd"][0]["bash"])
        settings = json.loads(self.claude_settings.read_text())
        sre = f"{py} {ROOT / 'tools' / 'sre.py'}"
        self.assertIn(f"Bash({sre} apply *)", settings["permissions"]["ask"])
        self.assertIn(f"Bash({sre} search *)", settings["permissions"]["allow"])
        self.assertIn("Read(~/.sre-toolkit/credentials.toml)", settings["permissions"]["deny"])
        self.assertIn(f"Bash({sre} auth *)", settings["permissions"]["deny"])
        commands = [h["command"] for e in settings["hooks"]["SessionEnd"] for h in e["hooks"]]
        self.assertEqual(commands, [f"{sre} worklog add --source claude-code"])
        manifest = json.loads((self.home.path / "install-manifest.json").read_text())
        self.assertEqual(manifest["toolkit_root"], str(ROOT))
        self.assertTrue(all(Path(f["path"]).exists() for f in manifest["files"]))
        config = (self.home.path / "config.toml").read_text()
        self.assertIn(str(TEST_PROFILE), config)
        self.assertIn(py, config)

    def test_rendered_command_actually_runs(self):
        self.install()
        text = (self.user / ".claude" / "skills" / "sre-capture-work" / "SKILL.md").read_text()
        m = re.search(r"`([^`]*tools/sre\.py) profile --json`", text)
        self.assertIsNotNone(m, text)
        proc = subprocess.run(f"{m.group(1)} profile --json", shell=True, capture_output=True, text=True,
                              env=dict(os.environ))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["team"], "pnr-sre")

    def test_install_preserves_existing_claude_settings_and_backs_up(self):
        self.claude_settings.parent.mkdir(parents=True)
        original = {"model": "opus", "permissions": {"allow": ["Bash(ls *)"]},
                    "hooks": {"SessionEnd": [{"hooks": [{"type": "command", "command": "echo bye"}]}]}}
        self.claude_settings.write_text(json.dumps(original))
        self.install()
        settings = json.loads(self.claude_settings.read_text())
        self.assertEqual(settings["model"], "opus")
        self.assertIn("Bash(ls *)", settings["permissions"]["allow"])
        commands = [h["command"] for e in settings["hooks"]["SessionEnd"] for h in e["hooks"]]
        self.assertIn("echo bye", commands)
        backups = list(self.claude_settings.parent.glob("settings.json.sre-backup-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text()), original)

    def test_install_is_idempotent(self):
        self.install()
        first = self.claude_settings.read_text()
        first_vscode = self.vscode.read_text()
        self.install()
        self.assertEqual(self.claude_settings.read_text(), first)
        self.assertEqual(self.vscode.read_text(), first_vscode)
        self.assertEqual(list(self.claude_settings.parent.glob("settings.json.sre-backup-*")), [])

    def test_vscode_strict_json_is_merged(self):
        self.vscode.write_text(json.dumps({"editor.fontSize": 13,
                                           "chat.tools.terminal.autoApprove": {"/^ls\\b/": True}}))
        self.install()
        data = json.loads(self.vscode.read_text())
        self.assertEqual(data["editor.fontSize"], 13)
        rules = data["chat.tools.terminal.autoApprove"]
        self.assertIs(rules["/^ls\\b/"], True)
        apply_rules = [k for k, v in rules.items() if "apply" in k]
        self.assertEqual(len(apply_rules), 1)
        self.assertIs(rules[apply_rules[0]], False)
        self.assertRegex(f'"{ROOT}/tools/sre.py" apply p-123', apply_rules[0].strip("/"))

    def test_vscode_jsonc_is_not_rewritten(self):
        jsonc = '{\n  // my settings\n  "editor.fontSize": 13,\n}\n'
        self.vscode.write_text(jsonc)
        code, out = self.install()
        self.assertEqual(self.vscode.read_text(), jsonc)
        self.assertIn("chat.tools.terminal.autoApprove", out)

    def test_existing_foreign_skill_dir_is_backed_up(self):
        foreign = self.user / ".claude" / "skills" / "sre-my-work"
        foreign.mkdir(parents=True)
        (foreign / "SKILL.md").write_text("my own skill")
        self.install()
        backups = list(foreign.parent.glob("sre-my-work.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "SKILL.md").read_text(), "my own skill")
        self.assertIn("sre-my-work", (foreign / "SKILL.md").read_text())

    def test_dry_run_writes_nothing(self):
        code, out = self.install("--dry-run")
        self.assertEqual(code, 0)
        self.assertFalse((self.user / ".copilot").exists())
        self.assertFalse((self.user / ".claude").exists())
        self.assertFalse((self.home.path / "install-manifest.json").exists())
        self.assertIn("would", out.lower())

    def test_uninstall_removes_only_ours(self):
        other = self.user / ".claude" / "skills" / "my-other-skill"
        other.mkdir(parents=True)
        (other / "SKILL.md").write_text("keep me")
        self.claude_settings.write_text(json.dumps({"model": "opus", "permissions": {"allow": ["Bash(ls *)"]}}))
        self.vscode.write_text(json.dumps({"editor.fontSize": 13}))
        self.install()
        code, out = self.uninstall()
        self.assertEqual(code, 0, out)
        for base in (self.user / ".copilot" / "skills", self.user / ".claude" / "skills"):
            for name in SKILLS:
                self.assertFalse((base / name).exists(), base / name)
        self.assertTrue((other / "SKILL.md").exists())
        self.assertFalse((self.user / ".copilot" / "agents" / "work-tracker.agent.md").exists())
        self.assertFalse((self.user / ".copilot" / "hooks" / "sre-worklog.json").exists())
        settings = json.loads(self.claude_settings.read_text())
        self.assertEqual(settings["model"], "opus")
        self.assertEqual(settings["permissions"]["allow"], ["Bash(ls *)"])
        self.assertNotIn("sre.py", self.claude_settings.read_text())
        self.assertNotIn("sre\\\\.py", self.vscode.read_text())
        self.assertEqual(json.loads(self.vscode.read_text())["editor.fontSize"], 13)
        self.assertTrue((self.home.path / "config.toml").exists(), "data stays without --purge")


class InstallDriftTests(InstallTestCase):
    """`sre doctor` must notice when the installed copies no longer match this toolkit (e.g. after `git pull`)."""

    def manifest(self) -> dict:
        return json.loads((self.home.path / "install-manifest.json").read_text())

    def drift(self) -> list[str]:
        from sre_work.clients import install_drift

        return install_drift(self.manifest(), ROOT)

    def doctor_clients(self) -> dict:
        from tests.helpers import run_cli

        code, out, err = run_cli(["doctor", "--offline", "--json"])
        return {c["name"]: c for c in json.loads(out)["checks"]}["clients"]

    def test_fresh_install_matches_the_toolkit(self):
        self.vscode.write_text("{}")
        self.install()
        self.assertEqual(self.drift(), [])
        check = self.doctor_clients()
        self.assertEqual(check["status"], "ok", check)
        self.assertIn("matches this toolkit", check["detail"])

    def test_changed_skill_agent_and_hook_are_reported(self):
        self.install()
        (self.user / ".copilot" / "skills" / "sre-my-work" / "SKILL.md").write_text("an older version")
        (self.user / ".claude" / "agents" / "work-tracker.md").write_text("an older agent")
        (self.user / ".copilot" / "hooks" / "sre-worklog.json").write_text("{}")
        drift = self.drift()
        self.assertIn("Copilot skill sre-my-work", drift)
        self.assertIn("Claude Code agent", drift)
        self.assertIn("Copilot hook", drift)
        self.assertNotIn("Claude Code skill sre-my-work", drift)
        check = self.doctor_clients()
        self.assertEqual(check["status"], "warn")
        self.assertIn("out of date", check["detail"])
        self.assertIn("install.py", check["hint"])
        self.install()
        self.assertEqual(self.drift(), [], "rerunning install.py brings everything back in line")

    def test_extra_file_in_an_installed_skill_is_reported(self):
        self.install()
        (self.user / ".claude" / "skills" / "sre-daily-sweep" / "old-notes.md").write_text("from an older version")
        self.assertIn("Claude Code skill sre-daily-sweep", self.drift())

    def test_removed_safety_rules_are_reported(self):
        self.vscode.write_text("{}")
        self.install()
        settings = json.loads(self.claude_settings.read_text())
        settings["permissions"]["ask"] = []
        self.claude_settings.write_text(json.dumps(settings))
        self.vscode.write_text(json.dumps({"editor.fontSize": 13}))
        drift = self.drift()
        self.assertIn("Claude Code settings", drift)
        self.assertIn("VS Code settings", drift)

    def test_vscode_settings_with_comments_are_not_reported(self):
        self.vscode.write_text('{\n  // mine\n  "editor.fontSize": 13,\n}\n')
        self.install()
        self.assertEqual(self.drift(), [])

    def test_skill_dropped_from_the_toolkit_is_reported_then_removed(self):
        self.install()
        old = self.user / ".claude" / "skills" / "sre-old-skill"
        old.mkdir()
        (old / "SKILL.md").write_text("a skill a newer toolkit no longer ships")
        (old / ".sre-toolkit").write_text("{}")
        foreign = self.user / ".claude" / "skills" / "my-other-skill"
        foreign.mkdir()
        (foreign / "SKILL.md").write_text("keep me")
        self.assertIn("Claude Code skill sre-old-skill (no longer in the toolkit)", self.drift())
        code, out = self.install()
        self.assertEqual(code, 0, out)
        self.assertFalse(old.exists())
        self.assertTrue((foreign / "SKILL.md").exists())
        self.assertEqual(self.drift(), [])

    def test_manifest_from_an_older_installer_asks_for_a_rerun(self):
        self.install()
        manifest = self.manifest()
        del manifest["targets"]
        (self.home.path / "install-manifest.json").write_text(json.dumps(manifest))
        self.assertEqual(self.drift(), ["installed by an older install.py"])


class InstallScriptTests(unittest.TestCase):
    def test_install_script_dry_run(self):
        with TempHome() as home:
            user = home.tmp / "user"
            user.mkdir()
            env = {**os.environ, "HOME": str(user)}
            proc = subprocess.run([sys.executable, str(ROOT / "install.py"), "--dry-run", "--profile",
                                   str(TEST_PROFILE)], capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse((user / ".claude").exists())


if __name__ == "__main__":
    unittest.main()
