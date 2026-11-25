import os
import stat
import sys
import unittest
from pathlib import Path

from tests.helpers import SHIPPED_PROFILE, TEST_PROFILE, TempHome


class ProfileTests(unittest.TestCase):
    def test_load_profile_reads_states_and_types(self):
        from sre_work.config import load_profile

        p = load_profile(TEST_PROFILE)
        self.assertEqual(p.states["story"].field, "ScheduleState")
        self.assertEqual(p.states["task"].values, ["Defined", "In-Progress", "Completed"])
        self.assertEqual(p.states["task"].done, ["Completed"])
        self.assertEqual(p.rally.types["FEA"], "PortfolioItem/Feature")
        self.assertEqual(p.limits.plan_ttl_minutes, 15)
        self.assertEqual(p.limits.max_items_per_plan, 10)
        self.assertEqual(p.aliases["done"], "Completed")
        self.assertEqual([x.id for x in p.parents], ["TF101", "TF102"])
        self.assertEqual(p.rally.defaults["defect"], {"Severity": "Minor Problem"})
        self.assertEqual(p.placeholders(), [])

    def test_require_configured_lists_placeholders(self):
        from sre_work.config import load_profile
        from sre_work.errors import ValidationError

        p = load_profile(SHIPPED_PROFILE)
        with self.assertRaises(ValidationError) as cm:
            p.require_configured(["rally.workspace", "services"])
        details = " ".join(cm.exception.details)
        self.assertIn("rally.workspace", details)
        self.assertIn("services", details)
        self.assertEqual(cm.exception.exit_code, 2)
        # Keys that are filled in do not raise.
        p.require_configured(["rally.base_url", "tags"])

    def test_profile_resolution_order(self):
        from sre_work.config import Paths, load_profile, write_user_config
        from sre_work.errors import ValidationError

        with TempHome(profile=None) as home:
            paths = Paths(home.path)
            paths.ensure()
            write_user_config(paths, {"profile": str(SHIPPED_PROFILE)})
            self.assertEqual(load_profile().path, SHIPPED_PROFILE)
            os.environ["SRE_PROFILE"] = str(TEST_PROFILE)
            self.assertEqual(load_profile().path, TEST_PROFILE)
            os.environ["SRE_PROFILE"] = str(home.tmp / "missing.toml")
            with self.assertRaises(ValidationError):
                load_profile()

    def test_invalid_toml_is_validation_error(self):
        from sre_work.config import load_profile
        from sre_work.errors import ValidationError

        with TempHome() as home:
            bad = home.tmp / "bad.toml"
            bad.write_text("team = \n", encoding="utf-8")
            with self.assertRaises(ValidationError):
                load_profile(bad)

    def test_type_for_id(self):
        from sre_work.config import load_profile
        from sre_work.errors import ValidationError

        p = load_profile(TEST_PROFILE)
        self.assertEqual(p.type_for_id("US1234"), "HierarchicalRequirement")
        self.assertEqual(p.type_for_id("tf12"), "PortfolioItem/TeamFeature")
        self.assertEqual(p.item_type_for("HierarchicalRequirement"), "story")
        self.assertEqual(p.item_type_for("Task"), "task")
        with self.assertRaises(ValidationError) as cm:
            p.type_for_id("XX1")
        self.assertIn("sre discover", cm.exception.hint or "")

    def test_allowed_hosts(self):
        from sre_work.config import load_profile

        p = load_profile(TEST_PROFILE)
        self.assertEqual(p.allowed_hosts(), {"rally1.rallydev.com", "example.service-now.com"})
        p.servicenow.enabled = False
        self.assertEqual(p.allowed_hosts(), {"rally1.rallydev.com"})

    def test_id_prefixes_include_profile_and_defaults(self):
        from sre_work.config import load_profile

        prefixes = load_profile(TEST_PROFILE).id_prefixes()
        for prefix in ("US", "DE", "TA", "FEA", "TF", "DS", "TC", "TS", "F", "I", "T"):
            self.assertIn(prefix, prefixes)


class PathsAndUserConfigTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "POSIX permissions")
    def test_paths_ensure_mode_700(self):
        from sre_work.config import Paths

        with TempHome() as home:
            paths = Paths(home.path)
            paths.ensure()
            for d in (paths.home, paths.plans, paths.worklog):
                self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700, d)

    def test_user_config_roundtrip(self):
        from sre_work.config import Paths, load_user_config, write_user_config

        with TempHome() as home:
            paths = Paths(home.path)
            paths.ensure()
            write_user_config(paths, {
                "profile": "/x/profiles/a b.toml",
                "python": "C:\\Python312\\python.exe",
                "credentials_backend": "file",
                "activity_repos": ["~/Work/pnr-sync", "/abs/repo \"q\""],
                "ca_bundle": "/etc/ssl/corp.pem",
                "apply_dialog": True,
            })
            cfg = load_user_config(paths)
            self.assertEqual(cfg.profile, "/x/profiles/a b.toml")
            self.assertEqual(cfg.python, "C:\\Python312\\python.exe")
            self.assertEqual(cfg.credentials_backend, "file")
            self.assertEqual(cfg.activity_repos, ["~/Work/pnr-sync", "/abs/repo \"q\""])
            self.assertEqual(cfg.ca_bundle, "/etc/ssl/corp.pem")
            self.assertIs(cfg.apply_dialog, True)

    def test_missing_user_config_gives_defaults(self):
        from sre_work.config import Paths, load_user_config

        with TempHome() as home:
            cfg = load_user_config(Paths(home.path))
            self.assertIsNone(cfg.profile)
            self.assertEqual(cfg.credentials_backend, "auto")
            self.assertEqual(cfg.activity_repos, [])
            self.assertIsNone(cfg.apply_dialog)


if __name__ == "__main__":
    unittest.main()
