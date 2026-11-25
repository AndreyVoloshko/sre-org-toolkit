"""Contracts between the markdown (skills, agent, hooks) and the code they drive."""

import json
import re
import unittest
from pathlib import Path

from tests import ROOT
from tests.helpers import TEST_PROFILE, TempHome, run_cli

SKILLS = ROOT / "skills"
TEMPLATES = sorted([*SKILLS.glob("*/SKILL.md"), *SKILLS.glob("*/references/*.md"), *SKILLS.glob("_shared/*.md"),
                    *(ROOT / "agents").glob("*.md"), *(ROOT / "hooks").glob("*.json"), ROOT / "handoff" / "m365-copilot.md"])
SRE_CALL = re.compile(r"\{\{SRE(?:_PS)?\}\}\s+([a-z][a-z-]*)(?:\s+([a-z][a-z-]*))?")


def frontmatter(text: str) -> dict:
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, "missing frontmatter"
    out = {}
    for line in m.group(1).splitlines():
        key, _, value = line.partition(":")
        out[key.strip()] = value.strip()
    return out


def subcommands(parser, with_required=False):
    import argparse

    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return (action.choices, bool(action.required)) if with_required else action.choices
    return ({}, False) if with_required else {}


class SkillContractTests(unittest.TestCase):
    def test_expected_skills_exist(self):
        names = sorted(p.parent.name for p in SKILLS.glob("*/SKILL.md"))
        self.assertEqual(names, ["sre-capture-work", "sre-daily-sweep", "sre-log-progress", "sre-my-work"])

    def test_skill_frontmatter(self):
        for path in SKILLS.glob("*/SKILL.md"):
            with self.subTest(skill=path.parent.name):
                fm = frontmatter(path.read_text(encoding="utf-8"))
                self.assertEqual(fm["name"], path.parent.name)
                self.assertTrue(fm["description"].startswith("Use when"), fm["description"])
                self.assertLessEqual(len(fm["description"]), 500)

    def test_agent_frontmatter(self):
        fm = frontmatter((ROOT / "agents" / "work-tracker.md").read_text(encoding="utf-8"))
        self.assertEqual(fm["name"], "work-tracker")
        self.assertTrue(fm["description"])

    def test_every_sre_command_in_templates_exists(self):
        from sre_work.cli import build_parser

        top = subcommands(build_parser())
        seen = 0
        for path in TEMPLATES:
            for m in SRE_CALL.finditer(path.read_text(encoding="utf-8")):
                seen += 1
                cmd, sub = m.group(1), m.group(2)
                with self.subTest(file=path.name, command=m.group(0)):
                    self.assertIn(cmd, top)
                    nested, required = subcommands(top[cmd], with_required=True)
                    if nested and (required or sub in nested):
                        self.assertIn(sub, nested)
        self.assertGreater(seen, 20)

    def test_references_mentioned_in_skills_exist(self):
        for path in SKILLS.glob("*/SKILL.md"):
            text = path.read_text(encoding="utf-8")
            for ref in re.findall(r"references/([\w.-]+\.md)", text):
                with self.subTest(skill=path.parent.name, ref=ref):
                    own = path.parent / "references" / ref
                    shared = SKILLS / "_shared" / ref
                    self.assertTrue(own.exists() or shared.exists())

    def test_templates_never_hardcode_paths_or_secrets(self):
        for path in TEMPLATES:
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=str(path.relative_to(ROOT))):
                for bad in ("/Users/", "C:\\", "python3 tools/sre.py", "ZSESSIONID", "find-generic-password -w"):
                    self.assertNotIn(bad, text)

    def test_doc_examples_are_valid_plan_input(self):
        from sre_work.config import load_profile
        from sre_work.model import parse_plan_input

        profile = load_profile(TEST_PROFILE)
        files = [SKILLS / "sre-capture-work" / "references" / "examples.md", SKILLS / "_shared" / "plan-input.md"]
        found = 0
        for path in files:
            for block in re.findall(r"```json\n(.*?)\n```", path.read_text(encoding="utf-8"), re.S):
                data = json.loads(block)
                if isinstance(data, dict) and {"create", "items", "update"} & set(data):
                    found += 1
                    with self.subTest(file=path.name, block=block[:60]):
                        parse_plan_input(data, profile)
        self.assertGreaterEqual(found, 3)

    def test_hook_templates_are_valid_json_with_worklog_command(self):
        copilot = json.loads((ROOT / "hooks" / "copilot-cli.json").read_text())
        entry = copilot["hooks"]["sessionEnd"][0]
        self.assertEqual(copilot["version"], 1)
        self.assertIn("worklog add --source copilot-cli", entry["bash"])
        self.assertIn("worklog add --source copilot-cli", entry["powershell"])
        claude = json.loads((ROOT / "hooks" / "claude-code.json").read_text())
        cmd = claude["hooks"]["SessionEnd"][0]["hooks"][0]["command"]
        self.assertIn("worklog add --source claude-code", cmd)


class HandoffTests(unittest.TestCase):
    def test_handoff_renders_profile_services(self):
        with TempHome():
            code, out, err = run_cli(["handoff"])
            self.assertEqual(code, 0, err)
            self.assertIn("sre-items:", out)
            self.assertIn("PNR Sync, PNR Search, Ticketing", out)
            self.assertNotIn("{{", out)


if __name__ == "__main__":
    unittest.main()
