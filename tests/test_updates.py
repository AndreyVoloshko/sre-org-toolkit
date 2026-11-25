"""`sre doctor`'s updates check: is the toolkit clone behind its upstream branch? Real git, local remotes only."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

GIT = ["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-c", "init.defaultBranch=main"]
GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "x",
           "GIT_AUTHOR_EMAIL": "x@example.com", "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@example.com"}
PYTHON = "/opt/python3.13"


@unittest.skipUnless(shutil.which("git"), "needs git")
class UpstreamStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, GIT_ENV)
        env.start()
        self.addCleanup(env.stop)
        self.remote = self.tmp / "remote.git"
        self.git("init", "-q", "--bare", "-b", "main", str(self.remote))
        self.seed = self.tmp / "seed"
        self.git("init", "-q", "-b", "main", str(self.seed))
        self.commit(self.seed, "first")
        self.git("-C", str(self.seed), "remote", "add", "origin", str(self.remote))
        self.git("-C", str(self.seed), "push", "-q", "-u", "origin", "main")
        self.clone = self.tmp / "sre-toolkit"
        self.git("clone", "-q", str(self.remote), str(self.clone))

    def git(self, *args: str) -> None:
        subprocess.run([*GIT, *args], check=True, capture_output=True)

    def commit(self, repo: Path, name: str) -> None:
        (repo / f"{name}.txt").write_text(name)
        self.git("-C", str(repo), "add", ".")
        self.git("-C", str(repo), "commit", "-q", "-m", name)

    def publish(self, name: str) -> None:
        self.commit(self.seed, name)
        self.git("-C", str(self.seed), "push", "-q")

    def status(self, root: Path) -> tuple[str, str, str]:
        from sre_work.updates import upstream_status

        return upstream_status(root, PYTHON)

    def test_up_to_date(self):
        status, detail, hint = self.status(self.clone)
        self.assertEqual(status, "ok", detail)
        self.assertIn("up to date with origin/main", detail)

    def test_new_commits_upstream_warn_with_the_update_commands(self):
        self.publish("second")
        self.publish("third")
        status, detail, hint = self.status(self.clone)
        self.assertEqual(status, "warn")
        self.assertIn("2 new commits on origin/main", detail)
        self.assertIn("git pull", hint)
        self.assertIn(f"{PYTHON} install.py", hint)
        self.assertIn(str(self.clone), hint)

    def test_one_new_commit_is_singular(self):
        self.publish("second")
        self.assertIn("1 new commit on origin/main", self.status(self.clone)[1])

    def test_local_commits_are_mentioned_without_a_warning(self):
        self.commit(self.clone, "local")
        status, detail, _ = self.status(self.clone)
        self.assertEqual(status, "ok")
        self.assertIn("1 local commit not on origin/main", detail)

    def test_a_folder_that_is_not_a_clone_is_skipped(self):
        plain = self.tmp / "copied-toolkit"
        plain.mkdir()
        status, detail, _ = self.status(plain)
        self.assertEqual(status, "skip")
        self.assertIn("not a git clone", detail)

    def test_a_toolkit_folder_inside_another_repository_is_skipped(self):
        nested = self.clone / "vendor" / "sre-toolkit"
        nested.mkdir(parents=True)
        status, detail, _ = self.status(nested)
        self.assertEqual(status, "skip")
        self.assertIn("not a git clone", detail)

    def test_a_branch_without_upstream_is_skipped(self):
        local = self.tmp / "local-only"
        self.git("init", "-q", "-b", "main", str(local))
        self.commit(local, "only")
        status, detail, _ = self.status(local)
        self.assertEqual(status, "skip")
        self.assertIn("no upstream", detail)

    def test_detached_head_is_skipped(self):
        self.git("-C", str(self.clone), "checkout", "-q", "--detach")
        status, detail, _ = self.status(self.clone)
        self.assertEqual(status, "skip")
        self.assertIn("not on a branch", detail)

    def test_unreachable_upstream_warns(self):
        self.git("-C", str(self.clone), "remote", "set-url", "origin", str(self.tmp / "gone.git"))
        status, detail, hint = self.status(self.clone)
        self.assertEqual(status, "warn")
        self.assertIn("could not check origin/main", detail)
        self.assertIn("network", hint.lower())


if __name__ == "__main__":
    unittest.main()
