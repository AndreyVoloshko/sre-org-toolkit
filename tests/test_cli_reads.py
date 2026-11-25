import json
import unittest

from tests.fake_rally import FakeRally
from tests.helpers import RO_KEY, SHIPPED_PROFILE, TempHome, run_cli


class CliReadTests(unittest.TestCase):
    def test_whoami_json(self):
        with TempHome(), FakeRally().install():
            code, out, err = run_cli(["whoami", "--json"])
            self.assertEqual(code, 0, err)
            data = json.loads(out)
            self.assertEqual(data["user"]["username"], "andrii@example.com")
            self.assertEqual(data["project"]["ref"], "/project/200")

    def test_mine_json(self):
        with TempHome(), FakeRally().install():
            code, out, err = run_cli(["mine", "--iteration", "current", "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(sorted(i["id"] for i in json.loads(out)["items"]), ["DE456", "TA55", "US1234"])

    def test_get_text_is_redacted(self):
        with TempHome(), FakeRally().install():
            code, out, err = run_cli(["get", "US1234"])
            self.assertEqual(code, 0, err)
            self.assertIn("US1234", out)
            self.assertIn("PNR [REDACTED:pnr]", out)
            self.assertIn("[REDACTED:email]", out)
            self.assertNotIn("ABC12D", out)
            self.assertNotIn("j.doe@example.com", out)

    def test_search_text_table(self):
        with TempHome(), FakeRally().install():
            code, out, err = run_cli(["search", "--text", "lag alert"])
            self.assertEqual(code, 0, err)
            self.assertIn("US1190", out)

    def test_iteration_text(self):
        with TempHome(), FakeRally().install():
            code, out, err = run_cli(["iteration"])
            self.assertEqual(code, 0, err)
            self.assertIn("Sprint 48", out)
            self.assertIn("blocked: waiting on networking", out)

    def test_discover_json(self):
        with TempHome(), FakeRally().install():
            code, out, err = run_cli(["discover", "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["project"]["name"], "PNR SRE")

    def test_read_refuses_placeholder_profile(self):
        with TempHome(profile=SHIPPED_PROFILE), FakeRally().install() as fake:
            code, out, err = run_cli(["mine", "--json"])
            self.assertEqual(code, 2)
            self.assertIn("rally.workspace", out)
            self.assertEqual(fake.requests, [])

    def test_missing_ro_key_is_auth_error(self):
        with TempHome(credentials=False), FakeRally().install() as fake:
            code, out, err = run_cli(["mine"])
            self.assertEqual(code, 3)
            self.assertIn("sre auth", err)
            self.assertEqual(fake.requests, [])


class AuthValidationTests(unittest.TestCase):
    def test_auth_set_validates_rally_key(self):
        with TempHome(credentials=False), FakeRally().install():
            code, out, err = run_cli(["auth", "set", "rally.ro", "--stdin"], stdin=RO_KEY + "\n")
            self.assertEqual(code, 0, err)
            self.assertIn("valid for Andrii K", err)
            self.assertNotIn(RO_KEY, out + err)

    def test_auth_set_rejects_invalid_key_and_stores_nothing(self):
        with TempHome(credentials=False) as home, FakeRally().install():
            code, out, err = run_cli(["auth", "set", "rally.ro", "--stdin"], stdin="_wrongkey\n")
            self.assertEqual(code, 3)
            self.assertFalse((home.path / "credentials.toml").exists())


if __name__ == "__main__":
    unittest.main()
