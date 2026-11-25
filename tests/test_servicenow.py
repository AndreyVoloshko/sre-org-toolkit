import base64
import json
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from tests.helpers import TEST_PROFILE, TempHome, run_cli

INSTANCE = "https://example.service-now.com"
INCIDENT = {
    "number": "INC0123456", "short_description": "PNR sync queue lag", "priority": "2 - High",
    "description": "Queue lagged; PNR ABC12D locked. Caller +48 600 000 000.", "state": "Resolved",
    "cmdb_ci": "pnr-sync", "assignment_group": "PNR SRE", "assigned_to": "Andrii K",
    "opened_at": "2026-11-24 08:10:00", "resolved_at": "2026-11-24 10:00:00",
    "close_notes": "Restarted consumer", "sys_id": "abc123", "sys_updated_on": "2026-11-24 10:05:00",
}


class FakeSnow:
    def __init__(self, results=None, status=200):
        self.requests = []
        self.results = [INCIDENT] if results is None else results
        self.status = status

    def __call__(self, req):
        from sre_work.http import Response

        self.requests.append(req)
        if self.status != 200:
            return Response(self.status, {}, json.dumps({"error": {"message": "User Not Authenticated",
                                                                   "detail": "Required to provide Auth information"},
                                                         "status": "failure"}).encode())
        return Response(200, {}, json.dumps({"result": self.results}).encode())

    def params(self, i=-1):
        return {k: v[0] for k, v in parse_qs(urlparse(self.requests[i].url).query).items()}


def snow(fake, **profile_overrides):
    from sre_work.adapters.servicenow import ServiceNow
    from sre_work.config import load_profile
    from sre_work.credentials import CredentialStore, FileBackend
    from sre_work.http import HttpClient

    p = load_profile(TEST_PROFILE)
    for k, v in profile_overrides.items():
        setattr(p.servicenow, k, v)
    creds = CredentialStore(FileBackend("/nonexistent/credentials.toml"))
    return ServiceNow(p, creds, HttpClient(p.allowed_hosts(), transport=fake))


class ServiceNowTests(unittest.TestCase):
    def test_get_builds_query_and_basic_auth(self):
        with TempHome():
            fake = FakeSnow()
            inc = snow(fake).get("inc0123456")
            req = fake.requests[0]
            self.assertEqual(urlparse(req.url).path, "/api/now/table/incident")
            q = fake.params()
            self.assertEqual(q["sysparm_query"], "number=INC0123456")
            self.assertEqual(q["sysparm_limit"], "1")
            self.assertEqual(q["sysparm_display_value"], "true")
            self.assertEqual(q["sysparm_exclude_reference_link"], "true")
            self.assertIn("short_description", q["sysparm_fields"].split(","))
            expected = "Basic " + base64.b64encode(b"jdoe:pw-not-real").decode()
            self.assertEqual(req.headers["Authorization"], expected)
            self.assertEqual(inc["number"], "INC0123456")
            self.assertEqual(inc["url"], f"{INSTANCE}/incident.do?sys_id=abc123")
            self.assertEqual(inc["ci"], "pnr-sync")

    def test_problem_and_change_tables(self):
        with TempHome():
            fake = FakeSnow(results=[dict(INCIDENT, number="PRB0042424")])
            snow(fake).get("PRB0042424")
            self.assertEqual(urlparse(fake.requests[0].url).path, "/api/now/table/problem")

    def test_apikey_mode_header(self):
        with TempHome(env={"SRE_SNOW_API_KEY": "snow-key-1"}):
            fake = FakeSnow()
            snow(fake, auth="apikey").get("INC0123456")
            self.assertEqual(fake.requests[0].headers["x-sn-apikey"], "snow-key-1")
            self.assertNotIn("Authorization", fake.requests[0].headers)

    def test_mine_filters_group_and_date(self):
        with TempHome():
            fake = FakeSnow()
            rows = snow(fake).mine(datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc))
            self.assertEqual(fake.params()["sysparm_query"],
                             "assignment_group.name=PNR SRE^sys_updated_on>=2026-11-24 00:00:00^ORDERBYDESCsys_updated_on")
            self.assertEqual(rows[0]["number"], "INC0123456")

    def test_unknown_prefix_and_not_found(self):
        from sre_work.errors import ValidationError

        with TempHome():
            with self.assertRaises(ValidationError):
                snow(FakeSnow()).get("RITM0001234")
            with self.assertRaises(ValidationError):
                snow(FakeSnow(results=[])).get("INC0000001")
            with self.assertRaises(ValidationError):
                snow(FakeSnow()).get("INC0123456^ORnumber=INC1")

    def test_missing_credentials_is_auth_error(self):
        from sre_work.errors import AuthError

        with TempHome(credentials=False):
            fake = FakeSnow()
            with self.assertRaises(AuthError):
                snow(fake).get("INC0123456")
            self.assertEqual(fake.requests, [])


class SnowCliTests(unittest.TestCase):
    def test_snow_get_output_redacted(self):
        from sre_work import http

        fake = FakeSnow()
        with TempHome():
            http.set_default_transport(fake)
            try:
                code, out, err = run_cli(["snow", "get", "INC0123456"])
            finally:
                http.set_default_transport(None)
            self.assertEqual(code, 0, err)
            self.assertIn("PNR sync queue lag", out)
            self.assertIn("PNR [REDACTED:pnr]", out)
            self.assertIn("[REDACTED:phone]", out)
            self.assertNotIn("600 000 000", out)

    def test_snow_disabled_points_to_pasting(self):
        import tempfile
        from pathlib import Path

        text = TEST_PROFILE.read_text(encoding="utf-8").replace("enabled = true", "enabled = false")
        with TempHome() as home:
            path = home.tmp / "p.toml"
            path.write_text(text, encoding="utf-8")
            code, out, err = run_cli(["snow", "get", "INC0123456", "--profile", str(path)])
            self.assertEqual(code, 2)
            self.assertIn("paste", err.lower())

    def test_snow_mine_since_last_sweep_uses_stored_sweep_time(self):
        from datetime import datetime, timezone

        from sre_work import http, state
        from sre_work.config import Paths

        fake = FakeSnow()
        with TempHome() as home:
            state.save_carryover(Paths(home.path), [], now=datetime(2026, 11, 24, 17, 30, tzinfo=timezone.utc))
            http.set_default_transport(fake)
            try:
                code, _, err = run_cli(["snow", "mine", "--since", "last-sweep"])
            finally:
                http.set_default_transport(None)
            self.assertEqual(code, 0, err)
            self.assertIn("sys_updated_on>=2026-11-24 17:30:00", fake.params()["sysparm_query"])

    def test_snow_401_exit_3(self):
        from sre_work import http

        with TempHome():
            http.set_default_transport(FakeSnow(status=401))
            try:
                code, _, _ = run_cli(["snow", "mine", "--since", "1d"])
            finally:
                http.set_default_transport(None)
            self.assertEqual(code, 3)


class ParseSinceTests(unittest.TestCase):
    def test_previous_working_day_and_forms(self):
        from sre_work.activity import parse_since
        from sre_work.errors import ValidationError

        utc = timezone.utc
        monday = datetime(2026, 11, 23, 9, 30, tzinfo=utc)
        self.assertEqual(parse_since("yesterday", monday, tz=utc), datetime(2026, 11, 20, tzinfo=utc))
        wednesday = datetime(2026, 11, 25, 9, 30, tzinfo=utc)
        self.assertEqual(parse_since("yesterday", wednesday, tz=utc), datetime(2026, 11, 24, tzinfo=utc))
        self.assertEqual(parse_since("today", wednesday, tz=utc), datetime(2026, 11, 25, tzinfo=utc))
        self.assertEqual(parse_since("2d", wednesday, tz=utc), datetime(2026, 11, 23, 9, 30, tzinfo=utc))
        self.assertEqual(parse_since("6h", wednesday, tz=utc), datetime(2026, 11, 25, 3, 30, tzinfo=utc))
        self.assertEqual(parse_since("2026-11-01", wednesday, tz=utc), datetime(2026, 11, 1, tzinfo=utc))
        last = datetime(2026, 11, 24, 17, 0, tzinfo=utc)
        self.assertEqual(parse_since("last-sweep", wednesday, last_sweep=last, tz=utc), last)
        self.assertEqual(parse_since("last-sweep", wednesday, tz=utc), datetime(2026, 11, 24, tzinfo=utc))
        for bad in ("soon", "-1d", "2026-13-01"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    parse_since(bad, wednesday, tz=utc)


if __name__ == "__main__":
    unittest.main()
