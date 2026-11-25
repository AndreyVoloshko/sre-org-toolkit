import json
import os
import stat
import subprocess
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone

from tests.helpers import TEST_PROFILE, TempHome

KEY = bytes(range(32))
T0 = datetime(2026, 11, 25, 10, 0, 0, tzinfo=timezone.utc)
ME = {"username": "andrii@example.com", "ref": "/user/1", "display_name": "Andrii"}


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


def create_op(title="Alert on PNR sync queue lag above 5 min", **item):
    base = {"type": "story", "title": title, "context": "Lag spikes went unnoticed.",
            "done_criteria": ["Alert with runbook link", "Verified in staging"], "service": "PNR Sync",
            "tags": ["incident-followup"], "source": {"kind": "incident", "ref": "INC0123456", "note": ""},
            "owner": None, "parent": None, "iteration": "current", "estimate": None}
    base.update(item)
    return {"op": "create", "item": base,
            "resolved": {"parent": "TF102", "parent_name": "Incident follow-ups", "parent_source": "profile",
                         "owner_name": "you", "iteration_name": "Sprint 48"}}


def update_op():
    return {"op": "update", "target": "US1234", "title": "Fix PNR sync retry", "owner_name": "you",
            "not_mine": False, "before": {"state": "In-Progress", "blocked": False},
            "change": {"state": "Completed", "block_reason": None, "unblock": False, "comment": None,
                       "pr_url": "https://github.com/sabre/pnr-sync/pull/87", "pr_title": None}}


def store(home, clock=None):
    from sre_work.config import Paths
    from sre_work.plans import PlanStore

    paths = Paths(home.path)
    paths.ensure()
    return PlanStore(paths, key_provider=lambda: KEY, clock=clock or Clock(), ttl_minutes=15)


def redactor():
    from sre_work.config import load_profile
    from sre_work.redact import make_redactor

    return make_redactor(load_profile(TEST_PROFILE))


class PlanStoreTests(unittest.TestCase):
    def make(self, home, clock=None, ops=None):
        s = store(home, clock)
        plan = s.create(author=ME, tracker="rally", scope={"workspace": "W", "project": "P"},
                        operations=ops or [create_op(), update_op()],
                        duplicates=[{"op": 1, "id": "US1190", "title": "PNR sync lag alert", "state": "Defined",
                                     "score": 0.67}],
                        redactions={"pnr": 2, "email": 1})
        return s, plan

    @unittest.skipIf(sys.platform == "win32", "POSIX permissions")
    def test_create_and_load_roundtrip_mode_600(self):
        with TempHome() as home:
            s, plan = self.make(home)
            self.assertRegex(plan.id, r"^p-[0-9a-f]{6}$")
            self.assertEqual(plan.expires_at, "2026-11-25T10:15:00Z")
            loaded = s.load(plan.id)
            self.assertEqual(loaded.operations, plan.operations)
            self.assertEqual(loaded.mac, plan.mac)
            self.assertEqual(stat.S_IMODE(s.path(plan.id).stat().st_mode), 0o600)
            s.verify(loaded, user_ref="/user/1", redactor=redactor(), max_ops=10)

    def test_bad_or_unknown_id_rejected(self):
        from sre_work.errors import PlanError

        with TempHome() as home:
            s = store(home)
            for bad in ("../../etc/passwd", "p-zzzzzz", "p-123456"):
                with self.subTest(bad=bad):
                    with self.assertRaises(PlanError):
                        s.load(bad)

    def test_expired_plan_rejected(self):
        from sre_work.errors import PlanError

        with TempHome() as home:
            clock = Clock()
            s, plan = self.make(home, clock)
            clock.t = T0 + timedelta(minutes=16)
            with self.assertRaises(PlanError) as cm:
                s.verify(s.load(plan.id), user_ref="/user/1", redactor=redactor(), max_ops=10)
            self.assertIn("expired", cm.exception.message)
            self.assertEqual(cm.exception.exit_code, 5)

    def test_tampered_operations_rejected_even_with_rehash(self):
        import hashlib

        from sre_work.errors import PlanError
        from sre_work.plans import canonical

        with TempHome() as home:
            s, plan = self.make(home)
            path = s.path(plan.id)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["operations"][0]["item"]["title"] = "Something the person never saw"
            data["ops_sha256"] = hashlib.sha256(canonical(data["operations"])).hexdigest()
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(PlanError) as cm:
                s.verify(s.load(plan.id), user_ref="/user/1", redactor=redactor(), max_ops=10)
            self.assertIn("changed after the preview", cm.exception.message)

    def test_wrong_user_rejected(self):
        from sre_work.errors import AuthError

        with TempHome() as home:
            s, plan = self.make(home)
            with self.assertRaises(AuthError):
                s.verify(s.load(plan.id), user_ref="/user/2", redactor=redactor(), max_ops=10)

    def test_second_pass_redaction_finds_pii_rejected(self):
        from sre_work.errors import PlanError

        with TempHome() as home:
            s, plan = self.make(home, ops=[create_op(context="mail john@x.com")])
            with self.assertRaises(PlanError) as cm:
                s.verify(s.load(plan.id), user_ref="/user/1", redactor=redactor(), max_ops=10)
            self.assertIn("email", cm.exception.message)

    def test_too_many_ops_rejected(self):
        from sre_work.errors import ValidationError

        with TempHome() as home:
            s, plan = self.make(home)
            with self.assertRaises(ValidationError):
                s.verify(s.load(plan.id), user_ref="/user/1", redactor=redactor(), max_ops=1)

    def test_lock_blocks_second_apply(self):
        from sre_work.errors import PlanError

        with TempHome() as home:
            s, plan = self.make(home)
            with s.lock(plan.id):
                with self.assertRaises(PlanError):
                    with s.lock(plan.id):
                        pass
            with s.lock(plan.id):  # released after the first block
                pass

    def test_applied_or_partial_plan_cannot_be_verified_again(self):
        from sre_work.errors import PlanError

        with TempHome() as home:
            for status in ("applied", "partial", "applying"):
                with self.subTest(status=status):
                    s, plan = self.make(home)
                    s.mark(plan, status, [{"ok": True}])
                    reloaded = s.load(plan.id)
                    self.assertEqual(reloaded.status, status)
                    with self.assertRaises(PlanError):
                        s.verify(reloaded, user_ref="/user/1", redactor=redactor(), max_ops=10)

    def test_cleanup_removes_old_plans(self):
        with TempHome() as home:
            s, old = self.make(home)
            _, new = self.make(home)
            past = time.time() - 15 * 86400
            os.utime(s.path(old.id), (past, past))
            self.assertEqual(s.cleanup(retention_days=14), 1)
            self.assertFalse(s.path(old.id).exists())
            self.assertTrue(s.path(new.id).exists())


class PreviewTests(unittest.TestCase):
    def test_preview_content(self):
        from sre_work.plans import render_preview

        with TempHome() as home:
            s = store(home)
            plan = s.create(author=ME, tracker="rally", scope={}, operations=[create_op(), update_op()],
                            duplicates=[{"op": 1, "id": "US1190", "title": "PNR sync lag alert", "state": "Defined",
                                         "score": 0.67}], redactions={"pnr": 2, "email": 1})
            text = render_preview(plan, T0)
            lines = text.splitlines()
            self.assertEqual(lines[0], f"Plan {plan.id} · 2 operations · expires in 15 min · redactions: PNR×2, email×1")
            self.assertRegex(lines[1], r"^#\s+OP\s+TARGET\s+TITLE / CHANGE\s+SERVICE\s+TAGS$")
            self.assertRegex(lines[2], r"^1\s+create\s+story\s+Alert on PNR sync queue lag above 5 min\s+PNR Sync\s+incident-followup$")
            self.assertRegex(lines[3], r"^2\s+update\s+US1234\s+state: In-Progress → Completed; PR #87$")
            self.assertIn("parent: TF102 Incident follow-ups (profile default)", text)
            self.assertIn("  - Verified in staging", text)
            self.assertIn('Duplicates: #1 looks like US1190 "PNR sync lag alert" (Defined) — check before apply', text)
            self.assertEqual(lines[-1], f"Apply: sre apply {plan.id}")

    def test_preview_handles_long_and_unicode_titles(self):
        from sre_work.plans import render_preview

        title = ("Zażółć gęślą jaźń " * 10)[:120]
        with TempHome() as home:
            plan = store(home).create(author=ME, tracker="rally", scope={}, operations=[create_op(title=title)])
            text = render_preview(plan, T0)
            table_lines = text.splitlines()[1:3]
            for line in table_lines:
                self.assertLessEqual(len(line), 120, line)
            self.assertIn(title, text)


class FakeRunner:
    def __init__(self, code=0, out=""):
        self.code, self.out, self.calls = code, out, []

    def __call__(self, argv, **kw):
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, self.code, self.out, "")


class ConfirmTests(unittest.TestCase):
    def plan(self, home, title="Alert on lag"):
        return store(home).create(author=ME, tracker="rally", scope={}, operations=[create_op(title=title)])

    def test_disabled_is_noop(self):
        from sre_work.confirm import confirm_apply

        with TempHome() as home:
            runner = FakeRunner()
            confirm_apply(self.plan(home), enabled=False, runner=runner, platform="darwin")
            self.assertEqual(runner.calls, [])

    def test_non_macos_refuses_instead_of_skipping(self):
        from sre_work.confirm import confirm_apply
        from sre_work.errors import CancelledError, SreError

        with TempHome() as home:
            with self.assertRaises(SreError) as cm:
                confirm_apply(self.plan(home), enabled=True, runner=FakeRunner(), platform="linux")
            self.assertNotIsInstance(cm.exception, CancelledError)
            self.assertIn("apply_dialog", cm.exception.hint)

    def test_macos_cancel_raises(self):
        from sre_work.confirm import confirm_apply
        from sre_work.errors import CancelledError

        with TempHome() as home:
            with self.assertRaises(CancelledError) as cm:
                confirm_apply(self.plan(home), enabled=True, runner=FakeRunner(code=1), platform="darwin")
            self.assertEqual(cm.exception.exit_code, 6)

    def test_macos_gave_up_raises(self):
        from sre_work.confirm import confirm_apply
        from sre_work.errors import CancelledError

        with TempHome() as home:
            with self.assertRaises(CancelledError):
                confirm_apply(self.plan(home), enabled=True, platform="darwin",
                              runner=FakeRunner(out="button returned:, gave up:true"))

    def test_macos_apply_passes(self):
        from sre_work.confirm import confirm_apply

        with TempHome() as home:
            runner = FakeRunner(out="button returned:Apply, gave up:false\n")
            confirm_apply(self.plan(home), enabled=True, runner=runner, platform="darwin")
            self.assertEqual(runner.calls[0][0], "osascript")

    def test_plan_text_passed_as_argv_not_script(self):
        from sre_work.confirm import confirm_apply

        evil = 'x" & (do shell script "touch /tmp/pwned") & "'
        with TempHome() as home:
            runner = FakeRunner(out="button returned:Apply, gave up:false")
            confirm_apply(self.plan(home, title=evil), enabled=True, runner=runner, platform="darwin")
            argv = runner.calls[0]
            scripts = [argv[i + 1] for i, a in enumerate(argv) if a == "-e"]
            self.assertFalse(any("touch" in s for s in scripts))
            self.assertIn(evil, argv[-1])


if __name__ == "__main__":
    unittest.main()
