import json
import os
import subprocess
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests.helpers import TEST_PROFILE, TempHome, TtyStringIO, run_cli

GIT = ["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-c", "init.defaultBranch=main"]


def make_repo(root: Path, name: str = "pnr-sync") -> Path:
    repo = root / name
    repo.mkdir(parents=True)
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}

    def git(*args, author="Andrii K <andrii@example.com>"):
        subprocess.run([*GIT, *args], cwd=repo, check=True, capture_output=True, env={
            **env, "GIT_AUTHOR_NAME": author.split(" <")[0], "GIT_AUTHOR_EMAIL": author.split("<")[1].rstrip(">"),
            "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@example.com"})

    git("init", "-q")
    git("config", "user.email", "andrii@example.com")
    git("config", "user.name", "Andrii K")
    (repo / "a.txt").write_text("1")
    git("add", ".")
    git("commit", "-q", "-m", "Initial import")
    git("checkout", "-q", "-b", "US1234-retry")
    (repo / "a.txt").write_text("2")
    git("commit", "-qam", "US1234: retry with backoff, call +48 600 000 000")
    (repo / "b.txt").write_text("3")
    git("add", ".")
    git("commit", "-qm", "Someone else's change", author="Jane Doe <jane@example.com>")
    (repo / "a.txt").write_text("dirty working tree\n")
    return repo


class FakeGh:
    def __init__(self, code=0, out="[]", err=""):
        self.calls = []
        self.code, self.out, self.err = code, out, err

    def __call__(self, argv, **kw):
        self.calls.append({"argv": argv, "env": kw.get("env")})
        return subprocess.CompletedProcess(argv, self.code, self.out, self.err)


SINCE = datetime.now(timezone.utc) - timedelta(days=1)


class GitAndGhTests(unittest.TestCase):
    def test_git_commits_only_mine_with_ids(self):
        from sre_work.activity import git_commits

        with TempHome() as home:
            repo = make_repo(home.tmp)
            commits, warnings = git_commits(repo, SINCE, ["US", "DE", "TA", "TF"])
            subjects = [c["subject"] for c in commits]
            self.assertIn("US1234: retry with backoff, call +48 600 000 000", subjects)
            self.assertNotIn("Someone else's change", subjects)
            mine = next(c for c in commits if c["subject"].startswith("US1234"))
            self.assertEqual(mine["ids"], ["US1234"])
            self.assertEqual(mine["repo"], "pnr-sync")
            self.assertEqual(warnings, [])

    def test_gh_missing_is_warning_not_error(self):
        from sre_work.activity import gh_prs
        from sre_work.config import GithubSettings

        with mock.patch("shutil.which", return_value=None):
            prs, warning = gh_prs(SINCE, GithubSettings(), ["US"], runner=FakeGh())
        self.assertEqual(prs, [])
        self.assertIn("gh", warning)

    def test_gh_prs_parsed_and_scoped(self):
        from sre_work.activity import gh_prs
        from sre_work.config import GithubSettings

        out = json.dumps([{"number": 87, "title": "US1234: retry with backoff", "url": "https://ghe.example/s/p/pull/87",
                           "state": "open", "repository": {"name": "pnr-sync", "nameWithOwner": "sabre/pnr-sync"},
                           "updatedAt": "2026-11-24T12:00:00Z", "isDraft": False}])
        fake = FakeGh(out=out)
        with mock.patch("shutil.which", return_value="/usr/local/bin/gh"):
            prs, warning = gh_prs(datetime(2026, 11, 24, tzinfo=timezone.utc),
                                  GithubSettings(host="ghe.example", org="sabre"), ["US"], runner=fake)
        self.assertIsNone(warning)
        argv = fake.calls[0]["argv"]
        self.assertEqual(argv[:5], ["gh", "search", "prs", "--author", "@me"])
        self.assertIn(">=2026-11-24", argv)
        self.assertEqual(argv[argv.index("--owner") + 1], "sabre")
        self.assertEqual(fake.calls[0]["env"]["GH_HOST"], "ghe.example")
        self.assertEqual(prs[0]["repo"], "sabre/pnr-sync")
        self.assertEqual(prs[0]["ids"], ["US1234"])

    def test_gh_failure_is_warning(self):
        from sre_work.activity import gh_prs
        from sre_work.config import GithubSettings

        with mock.patch("shutil.which", return_value="/usr/local/bin/gh"):
            prs, warning = gh_prs(SINCE, GithubSettings(), ["US"], runner=FakeGh(code=1, err="HTTP 401: Bad credentials"))
        self.assertEqual(prs, [])
        self.assertIn("401", warning)


class WorklogTests(unittest.TestCase):
    def test_claude_payload_records_metadata_only(self):
        from sre_work import worklog
        from sre_work.config import Paths

        with TempHome() as home:
            repo = make_repo(home.tmp)
            payload = {"session_id": "s1", "transcript_path": "/secret/transcript.jsonl", "cwd": str(repo),
                       "hook_event_name": "SessionEnd", "reason": "exit"}
            entry = worklog.add_entry(Paths(home.path), payload, "claude-code")
            self.assertEqual(entry["session"], "s1")
            self.assertEqual(entry["repo"], "pnr-sync")
            self.assertEqual(entry["branch"], "US1234-retry")
            self.assertEqual(entry["ids"], ["US1234"])
            self.assertIn("1 file changed", entry["diff_stat"])
            stored = "".join(p.read_text() for p in (home.path / "worklog").glob("*.jsonl"))
            self.assertNotIn("transcript", stored)
            self.assertEqual(len(worklog.read_entries(Paths(home.path), SINCE)), 1)

    def test_copilot_payload(self):
        from sre_work import worklog
        from sre_work.config import Paths

        with TempHome() as home:
            repo = make_repo(home.tmp)
            entry = worklog.add_entry(Paths(home.path), {"sessionId": "s2", "timestamp": 1764000000000,
                                                          "cwd": str(repo), "reason": "complete"}, "copilot-cli")
            self.assertEqual((entry["session"], entry["source"], entry["reason"]), ("s2", "copilot-cli", "complete"))

    def test_outside_git_repo_ok(self):
        from sre_work import worklog
        from sre_work.config import Paths

        with TempHome() as home:
            entry = worklog.add_entry(Paths(home.path), {"cwd": str(home.tmp)}, "claude-code")
            self.assertEqual(entry["repo"], "")
            self.assertEqual(entry["branch"], "")

    def test_cleanup_by_retention(self):
        from sre_work import worklog
        from sre_work.config import Paths

        with TempHome() as home:
            paths = Paths(home.path)
            paths.ensure()
            (paths.worklog / "2026-10-01.jsonl").write_text("{}\n")
            (paths.worklog / "2026-11-24.jsonl").write_text("{}\n")
            removed = worklog.cleanup(paths, 14, now=datetime(2026, 11, 25, tzinfo=timezone.utc))
            self.assertEqual(removed, 1)
            self.assertEqual(sorted(p.name for p in paths.worklog.glob("*.jsonl")), ["2026-11-24.jsonl"])


class CliActivityTests(unittest.TestCase):
    def test_worklog_add_never_fails(self):
        with TempHome():
            code, out, err = run_cli(["worklog", "add", "--source", "claude-code"], stdin="{not json")
            self.assertEqual(code, 0)
            self.assertIn("worklog", err)

    def test_worklog_add_from_tty_does_not_read_stdin(self):
        with TempHome() as home:
            code, _, _ = run_cli(["worklog", "add"], stdin=TtyStringIO(""))
            self.assertEqual(code, 0)
            self.assertEqual(len(list((home.path / "worklog").glob("*.jsonl"))), 1)

    def test_carryover_save_show_and_last_sweep(self):
        with TempHome() as home:
            items = [{"summary": "Investigate flaky search test; mail ops@example.com", "source": {"kind": "session"}}]
            code, _, err = run_cli(["carryover", "save", "--file", "-"], stdin=json.dumps(items))
            self.assertEqual(code, 0, err)
            code, out, _ = run_cli(["carryover", "show", "--json"])
            data = json.loads(out)
            self.assertEqual(data["items"][0]["summary"], "Investigate flaky search test; mail [REDACTED:email]")
            self.assertIsNotNone(data["last_sweep"])
            with mock.patch("shutil.which", return_value=None):
                code, out, err = run_cli(["activity", "--since", "last-sweep", "--json"])
            self.assertEqual(code, 0, err)
            act = json.loads(out)
            self.assertEqual(act["since"], data["last_sweep"])
            self.assertEqual(len(act["carryover"]), 1)

    def test_carryover_rejects_bad_shape(self):
        with TempHome():
            code, _, _ = run_cli(["carryover", "save", "--file", "-"], stdin=json.dumps([{"note": "x"}]))
            self.assertEqual(code, 2)

    def test_activity_lists_commits_redacted(self):
        from sre_work.config import Paths, write_user_config

        with TempHome() as home:
            repo = make_repo(home.tmp)
            write_user_config(Paths(home.path), {"activity_repos": [str(repo)]})
            with mock.patch("shutil.which", return_value=None):
                code, out, err = run_cli(["activity", "--since", "1d"])
            self.assertEqual(code, 0, err)
            self.assertIn("US1234: retry with backoff", out)
            self.assertIn("[REDACTED:phone]", out)
            self.assertNotIn("600 000 000", out)
            self.assertIn("gh", out)  # the warning is shown

    def test_redact_stdin(self):
        with TempHome():
            code, out, err = run_cli(["redact"], stdin="PNR ABC12D for SMITH/JOHN MR\n")
            self.assertEqual(code, 0)
            self.assertEqual(out, "PNR [REDACTED:pnr] for [REDACTED:name]\n")
            self.assertIn("PNR×1, name×1", err)


if __name__ == "__main__":
    unittest.main()
