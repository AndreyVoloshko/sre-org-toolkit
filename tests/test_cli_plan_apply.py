import json
import re
import sys
import unittest
from datetime import timedelta
from unittest import mock

from tests.fake_rally import FakeRally
from tests.helpers import RO_KEY, SHIPPED_PROFILE, TempHome, run_cli

THREAD_DRAFTS = {
    "items": [
        {
            "type": "story",
            "title": "Alert on PNR sync queue lag above 5 min",
            "context": "During the outage PNR ABC12D stayed locked and nobody noticed the lag.",
            "done_criteria": ["Alert with runbook link", "Verified in staging"],
            "service": "PNR Sync",
            "tags": ["incident-followup"],
            "source": {"kind": "thread", "ref": "teams: sync lag 24 Nov"},
        }
    ]
}


def plan_id(text: str) -> str:
    m = re.search(r"\bPlan (p-[0-9a-f]{6})\b", text)
    assert m, text
    return m.group(1)


class PlanApplyTests(unittest.TestCase):
    def test_s1_thread_to_preview_to_apply(self):
        with TempHome() as home, FakeRally().install() as fake:
            code, out, err = run_cli(["plan", "create", "--file", "-"], stdin=json.dumps(THREAD_DRAFTS))
            self.assertEqual(code, 0, err)
            self.assertIn("redactions: PNR×1", out)
            self.assertRegex(out, r"1\s+create\s+story\s+Alert on PNR sync queue lag above 5 min")
            self.assertIn('Duplicates: #1 looks like US1190 "PNR sync lag alert"', out)
            self.assertEqual(fake.posts(), [], "plan must not write")
            pid = plan_id(out)

            code, out, err = run_cli(["apply", pid])
            self.assertEqual(code, 0, err)
            self.assertIn("US1401", out)
            self.assertIn("branch: US1401-alert-on-pnr-sync-queue-lag-above-5-min", out)
            body = json.loads(fake.posts()[0].body)
            self.assertIn("[REDACTED:pnr]", body["HierarchicalRequirement"]["Description"])
            self.assertNotIn("ABC12D", fake.posts()[0].body.decode())
            audit = [json.loads(x) for x in (home.path / "audit.jsonl").read_text().splitlines()]
            self.assertEqual([a["event"] for a in audit], ["apply.create"])
            self.assertEqual(audit[0]["item_id"], "US1401")
            self.assertNotIn("Alert on PNR", (home.path / "audit.jsonl").read_text())

    def test_plan_create_from_file_and_json_output(self):
        with TempHome() as home, FakeRally().install():
            path = home.tmp / "items.json"
            path.write_text(json.dumps(THREAD_DRAFTS), encoding="utf-8")
            code, out, err = run_cli(["plan", "create", "--file", str(path), "--json"])
            self.assertEqual(code, 0, err)
            data = json.loads(out)
            self.assertRegex(data["plan_id"], r"^p-[0-9a-f]{6}$")
            self.assertEqual(data["redactions"], {"pnr": 1})
            self.assertIn("preview", data)

    def test_plan_create_invalid_json_exit_2(self):
        with TempHome(), FakeRally().install() as fake:
            code, out, err = run_cli(["plan", "create", "--file", "-"], stdin="{not json")
            self.assertEqual(code, 2)
            self.assertIn("JSON", err)
            self.assertEqual(fake.requests, [])

    def test_plan_create_refuses_placeholder_profile(self):
        with TempHome(profile=SHIPPED_PROFILE), FakeRally().install() as fake:
            code, out, err = run_cli(["plan", "create", "--file", "-"], stdin=json.dumps(THREAD_DRAFTS))
            self.assertEqual(code, 2)
            self.assertIn("services", err)
            self.assertEqual(fake.requests, [])

    def test_apply_twice_exit_5(self):
        with TempHome(), FakeRally().install() as fake:
            _, out, _ = run_cli(["plan", "create", "--file", "-"], stdin=json.dumps(THREAD_DRAFTS))
            pid = plan_id(out)
            self.assertEqual(run_cli(["apply", pid])[0], 0)
            code, _, err = run_cli(["apply", pid])
            self.assertEqual(code, 5)
            self.assertIn("already applied", err)
            self.assertEqual(len(fake.posts()), 1)

    def test_apply_expired_exit_5(self):
        from sre_work import clock

        with TempHome(), FakeRally().install() as fake:
            _, out, _ = run_cli(["plan", "create", "--file", "-"], stdin=json.dumps(THREAD_DRAFTS))
            later = clock.now() + timedelta(minutes=16)
            with mock.patch("sre_work.clock.now", return_value=later):
                code, _, err = run_cli(["apply", plan_id(out)])
            self.assertEqual(code, 5)
            self.assertIn("expired", err)
            self.assertEqual(fake.posts(), [])

    def test_apply_tampered_exit_5(self):
        with TempHome() as home, FakeRally().install() as fake:
            _, out, _ = run_cli(["plan", "create", "--file", "-"], stdin=json.dumps(THREAD_DRAFTS))
            pid = plan_id(out)
            path = home.path / "plans" / f"{pid}.json"
            data = json.loads(path.read_text())
            data["operations"][0]["item"]["title"] = "Something else"
            path.write_text(json.dumps(data))
            code, _, err = run_cli(["apply", pid])
            self.assertEqual(code, 5)
            self.assertIn("changed after the preview", err)
            self.assertEqual(fake.posts(), [])

    def test_apply_with_read_only_key_fails_exit_3(self):
        with TempHome(env={"SRE_RALLY_KEY_RW": RO_KEY}) as home, FakeRally().install():
            _, out, _ = run_cli(["plan", "create", "--file", "-"], stdin=json.dumps(THREAD_DRAFTS))
            pid = plan_id(out)
            code, out, err = run_cli(["apply", pid])
            self.assertEqual(code, 3)
            plan = json.loads((home.path / "plans" / f"{pid}.json").read_text())
            self.assertEqual(plan["status"], "failed")

    def test_s3_update_state_and_pr(self):
        with TempHome(), FakeRally().install() as fake:
            code, out, err = run_cli(["plan", "update", "US1234", "--state", "done",
                                      "--link-pr", "https://github.com/sabre/pnr-sync/pull/87"])
            self.assertEqual(code, 0, err)
            self.assertRegex(out, r"update\s+US1234\s+state: In-Progress → Completed; PR #87")
            code, out, err = run_cli(["apply", plan_id(out)])
            self.assertEqual(code, 0, err)
            urls = [p.url.split("?")[0].rsplit("/", 2)[-2:] for p in fake.posts()]
            self.assertEqual(urls, [["hierarchicalrequirement", "700"], ["pullrequest", "create"]])

    def test_block_without_reason_exit_2(self):
        with TempHome(), FakeRally().install() as fake:
            code, _, err = run_cli(["plan", "update", "DE456", "--block", " "])
            self.assertEqual(code, 2)
            self.assertIn("reason", err)

    def test_invalid_state_exit_2_lists_allowed(self):
        with TempHome(), FakeRally().install():
            code, _, err = run_cli(["plan", "update", "TA55", "--state", "Accepted"])
            self.assertEqual(code, 2)
            self.assertIn("Defined, In-Progress, Completed", err)

    def test_s5_mixed_plan_one_approval(self):
        mixed = {"create": THREAD_DRAFTS["items"],
                 "update": [{"id": "US1234", "comment": "Retry fix merged"}, {"id": "DE456", "unblock": True}]}
        with TempHome(), FakeRally().install() as fake:
            code, out, err = run_cli(["plan", "create", "--file", "-"], stdin=json.dumps(mixed))
            self.assertEqual(code, 0, err)
            self.assertIn("3 operations", out)
            code, out, err = run_cli(["apply", plan_id(out)])
            self.assertEqual(code, 0, err)
            self.assertEqual(len(fake.posts()), 3)

    def test_partial_apply_marks_plan_and_lists_not_run(self):
        two = {"create": [THREAD_DRAFTS["items"][0], dict(THREAD_DRAFTS["items"][0], title="Second alert"),
                          dict(THREAD_DRAFTS["items"][0], title="Third alert")]}
        with TempHome() as home, FakeRally().install() as fake:
            _, out, _ = run_cli(["plan", "create", "--file", "-"], stdin=json.dumps(two))
            pid = plan_id(out)
            fake.fail_on_post = {2: "Concurrency conflict"}
            code, out, err = run_cli(["apply", pid, "--json"])
            self.assertEqual(code, 4)
            data = json.loads(out)
            self.assertEqual(data["status"], "partial")
            self.assertEqual(data["not_run"], [3])
            self.assertEqual(json.loads((home.path / "plans" / f"{pid}.json").read_text())["status"], "partial")
            code, out, _ = run_cli(["plan", "show", pid])
            self.assertEqual(code, 0)
            self.assertIn("status: partial", out)

    def test_apply_unexpected_error_is_recorded_not_stuck(self):
        with TempHome() as home, FakeRally().install():
            _, out, _ = run_cli(["plan", "create", "--file", "-"], stdin=json.dumps(THREAD_DRAFTS))
            pid = plan_id(out)
            with mock.patch("sre_work.adapters.rally.RallyTracker.create", side_effect=KeyError("Object")):
                code, out, err = run_cli(["apply", pid])
            self.assertEqual(code, 1)
            plan = json.loads((home.path / "plans" / f"{pid}.json").read_text())
            self.assertEqual(plan["status"], "failed")
            self.assertIn("KeyError", plan["results"][0]["error"]["message"])

    def test_apply_dialog_cancel_exit_6(self):
        import subprocess

        from sre_work.config import Paths, write_user_config

        with TempHome() as home, FakeRally().install() as fake:
            write_user_config(Paths(home.path), {"apply_dialog": True})
            _, out, _ = run_cli(["plan", "create", "--file", "-"], stdin=json.dumps(THREAD_DRAFTS))
            cancelled = subprocess.CompletedProcess(["osascript"], 1, "", "User canceled. (-128)")
            with mock.patch("sre_work.confirm.subprocess.run", return_value=cancelled), \
                 mock.patch.object(sys, "platform", "darwin"):
                code, _, err = run_cli(["apply", plan_id(out)])
            self.assertEqual(code, 6)
            self.assertEqual(fake.posts(), [])


if __name__ == "__main__":
    unittest.main()
