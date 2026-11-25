import json
import unittest

from tests.helpers import TempHome, run_cli


class CliBasicsTests(unittest.TestCase):
    def test_version_prints_python_and_home(self):
        with TempHome() as home:
            code, out, _ = run_cli(["version", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertIn("version", data)
            self.assertEqual(data["home"], str(home.path))

    def test_profile_json_lists_services_tags_states(self):
        with TempHome():
            code, out, _ = run_cli(["profile", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(data["services"], ["PNR Sync", "PNR Search", "Ticketing"])
            self.assertIn("incident-followup", data["tags"])
            self.assertEqual(data["states"]["story"]["values"][-1], "Accepted")
            self.assertEqual(data["parents"][0]["id"], "TF101")
            self.assertEqual(data["placeholders"], [])

    def test_error_json_shape(self):
        with TempHome() as home:
            code, out, _ = run_cli(["profile", "--json", "--profile", str(home.tmp / "nope.toml")])
            self.assertEqual(code, 2)
            err = json.loads(out)["error"]
            self.assertEqual(err["code"], "validation")
            self.assertIn("nope.toml", err["message"])

    def test_text_error_goes_to_stderr(self):
        with TempHome() as home:
            code, out, err = run_cli(["profile", "--profile", str(home.tmp / "nope.toml")])
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertTrue(err.startswith("error: "))


if __name__ == "__main__":
    unittest.main()
