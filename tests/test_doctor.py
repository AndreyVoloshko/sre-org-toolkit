import json
import os
import sys
import unittest
from urllib.parse import urlparse

from tests.fake_rally import FakeRally
from tests.helpers import SHIPPED_PROFILE, TEST_PROFILE, TempHome, run_cli
from tests.test_servicenow import FakeSnow


class Router:
    """Send Rally requests to FakeRally and ServiceNow requests to FakeSnow."""

    def __init__(self, rally=None, snow=None):
        self.rally = rally or FakeRally()
        self.snow = snow or FakeSnow()

    def __call__(self, req):
        return self.rally(req) if urlparse(req.url).hostname == "rally1.rallydev.com" else self.snow(req)


def doctor(argv=(), router=None, profile_text=None, home=None, upstream=("skip", "not checked in tests", "")):
    from sre_work import http

    if profile_text is not None:
        path = home.tmp / "profile.toml"
        path.write_text(profile_text, encoding="utf-8")
        argv = [*argv, "--profile", str(path)]
    import shutil
    from unittest import mock

    real_which = shutil.which
    http.set_default_transport(router or Router())
    try:  # keep the suite hermetic: no real `gh auth status` or `git fetch` over the network
        with mock.patch("sre_work.doctor.shutil.which", side_effect=lambda n: None if n == "gh" else real_which(n)), \
                mock.patch("sre_work.doctor.upstream_status", return_value=upstream) as fake_upstream:
            code, out, err = run_cli(["doctor", "--json", *argv])
    finally:
        http.set_default_transport(None)
    doctor.upstream_calls = fake_upstream.call_args_list
    data = json.loads(out)
    return code, {c["name"]: c for c in data["checks"]}


def by_status(checks, status):
    return sorted(n for n, c in checks.items() if c["status"] == status)


class DoctorTests(unittest.TestCase):
    def test_all_ok_with_fake_rally(self):
        with TempHome():
            code, checks = doctor()
            self.assertEqual(by_status(checks, "fail"), [], checks)
            self.assertEqual(code, 0)
            for name in ("rally.ro", "rally.rw", "workspace", "types", "states", "tags", "parents", "iteration",
                         "servicenow", "pull_request"):
                self.assertEqual(checks[name]["status"], "ok", (name, checks[name]))
            self.assertIn("Andrii K", checks["rally.ro"]["detail"])

    def test_placeholders_offline(self):
        with TempHome(profile=SHIPPED_PROFILE):
            code, checks = doctor(["--offline"])
            self.assertEqual(checks["profile"]["status"], "fail")
            self.assertIn("rally.workspace", checks["profile"]["detail"])
            self.assertEqual(checks["workspace"]["status"], "skip")
            self.assertEqual(code, 2)

    def test_state_mismatch_warns(self):
        text = TEST_PROFILE.read_text().replace('values = ["Defined", "In-Progress", "Completed"]\ndone = ["Completed"]',
                                                'values = ["Defined", "In-Progress", "Completed", "Accepted"]\n'
                                                'done = ["Completed", "Accepted"]')
        with TempHome() as home:
            code, checks = doctor(profile_text=text, home=home)
            self.assertEqual(checks["states"]["status"], "warn")
            self.assertIn("Accepted", checks["states"]["detail"])
            self.assertIn("Task.State", checks["states"]["detail"])

    def test_missing_tag_fails(self):
        router = Router()
        del router.rally.objects["/tag/300"]  # toil
        with TempHome():
            code, checks = doctor(router=router)
            self.assertEqual(checks["tags"]["status"], "fail")
            self.assertIn("toil", checks["tags"]["detail"])
            self.assertIn("create", checks["tags"]["hint"].lower())
            self.assertEqual(code, 2)

    def test_rw_key_of_other_user_warns(self):
        router = Router()
        other = "_rw2222222222222222222222222222222222222222"
        router.rally.keys[other] = (2, True)
        with TempHome(env={"SRE_RALLY_KEY_RW": other}):
            code, checks = doctor(router=router)
            self.assertEqual(checks["rally.rw"]["status"], "warn")
            self.assertIn("Jane Doe", checks["rally.rw"]["detail"])

    @unittest.skipIf(sys.platform == "win32", "POSIX permissions")
    def test_credentials_file_mode_warns(self):
        with TempHome(credentials=False) as home:
            home.path.mkdir(parents=True)
            cred = home.path / "credentials.toml"
            cred.write_text('[credentials]\n"rally.ro" = "_ro0000000000000000000000000000000000000000"\n')
            os.chmod(cred, 0o644)
            code, checks = doctor(["--offline"])
            self.assertEqual(checks["credentials"]["status"], "warn")
            self.assertIn("644", checks["credentials"]["detail"])

    def test_invalid_ro_key_exit_3(self):
        with TempHome(env={"SRE_RALLY_KEY_RO": "_bad"}):
            code, checks = doctor()
            self.assertEqual(checks["rally.ro"]["status"], "fail")
            self.assertEqual(code, 3)

    def test_required_field_not_covered_warns(self):
        text = TEST_PROFILE.read_text().replace('[rally.defaults.defect]\nSeverity = "Minor Problem"\n', "")
        with TempHome() as home:
            code, checks = doctor(profile_text=text, home=home)
            self.assertEqual(checks["required_fields"]["status"], "warn")
            self.assertIn("Defect.Severity", checks["required_fields"]["detail"])

    def test_pr_field_mismatch_warns(self):
        text = TEST_PROFILE.read_text().replace('[rally.pull_request]\nmode = "connection"\n',
                                                '[rally.pull_request]\nmode = "connection"\nurl = "Link"\n')
        with TempHome() as home:
            code, checks = doctor(profile_text=text, home=home)
            self.assertEqual(checks["pull_request"]["status"], "warn")
            self.assertIn("Link", checks["pull_request"]["detail"])

    def test_updates_check_reports_new_commits_upstream(self):
        from tests import ROOT

        found = ("warn", "2 new commits on origin/main", "Update: cd … && git pull && … install.py")
        with TempHome():
            code, checks = doctor(upstream=found)
            self.assertEqual(checks["updates"]["status"], "warn")
            self.assertIn("2 new commits", checks["updates"]["detail"])
            self.assertIn("git pull", checks["updates"]["hint"])
            self.assertEqual(doctor.upstream_calls[0].args[0], ROOT, "checks the clone the CLI runs from")
            self.assertEqual(code, 0, "an available update is a warning, not a failure")

    def test_updates_check_is_skipped_offline(self):
        with TempHome():
            code, checks = doctor(["--offline"], upstream=("ok", "must not be called", ""))
            self.assertEqual(checks["updates"]["status"], "skip")
            self.assertEqual(doctor.upstream_calls, [])

    def test_text_output_has_marks_and_hints(self):
        from sre_work import http

        with TempHome(profile=SHIPPED_PROFILE):
            code, out, err = run_cli(["doctor", "--offline"])
            self.assertEqual(code, 2)
            self.assertIn("✗ profile", out)
            self.assertIn("hint:", out)


if __name__ == "__main__":
    unittest.main()
