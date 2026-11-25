import unittest
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import parse_qs, urlparse

from tests.fake_rally import BASE, FakeRally
from tests.helpers import RO_KEY, TEST_PROFILE, TempHome

NOW = datetime(2026, 11, 25, 10, 0, 0, tzinfo=timezone.utc)


def tracker(fake, home, profile=None):
    from sre_work.adapters.rally import RallyTracker
    from sre_work.cache import Cache
    from sre_work.config import Paths, load_profile
    from sre_work.credentials import CredentialStore, FileBackend
    from sre_work.http import HttpClient

    p = profile or load_profile(TEST_PROFILE)
    paths = Paths(home.path)
    paths.ensure()
    creds = CredentialStore(FileBackend(paths.credentials))  # keys come from env (TempHome)
    http = HttpClient(p.allowed_hosts(), transport=fake, sleep=lambda s: None)
    return RallyTracker(p, creds, http, cache=Cache(paths.cache, clock=lambda: NOW), clock=lambda: NOW)


def params_of(req):
    return {k: v[0] for k, v in parse_qs(urlparse(req.url).query).items()}


class QueryBuilderTests(unittest.TestCase):
    def test_q_and_nests_binary(self):
        from sre_work.adapters.rally import q_and, q_or

        self.assertEqual(q_and("(A = 1)", "(B = 2)", "(C = 3)"), "(((A = 1) AND (B = 2)) AND (C = 3))")
        self.assertEqual(q_or("(A = 1)", "(B = 2)"), "((A = 1) OR (B = 2))")
        self.assertEqual(q_and("(A = 1)"), "(A = 1)")
        self.assertIsNone(q_and())

    def test_values_are_quoted_and_sanitised(self):
        from sre_work.adapters.rally import q_contains, q_eq

        self.assertEqual(q_eq("Name", 'say "hi" \\ now'), '(Name = "say hi  now")')
        self.assertEqual(q_contains("Name", "lag"), '(Name contains "lag")')
        self.assertEqual(q_eq("Owner", "/user/1", quote=False), "(Owner = /user/1)")


class RallyReadTests(unittest.TestCase):
    def test_whoami_uses_ro_key_and_integration_headers(self):
        with TempHome() as home:
            fake = FakeRally()
            me = tracker(fake, home).whoami()
            self.assertEqual(me.username, "andrii@example.com")
            self.assertEqual(me.ref, "/user/1")
            req = fake.requests[0]
            self.assertEqual(req.headers["ZSESSIONID"], RO_KEY)
            self.assertEqual(req.headers["X-RallyIntegrationName"], "sre-toolkit")

    def test_workspace_and_project_resolved_then_cached(self):
        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            self.assertEqual(t.workspace_ref(), "/workspace/100")
            self.assertEqual(t.project_ref(), "/project/200")
            n = len(fake.requests)
            t2 = tracker(fake, home)
            self.assertEqual((t2.workspace_ref(), t2.project_ref()), ("/workspace/100", "/project/200"))
            self.assertEqual(len(fake.requests), n, "second tracker must use the cache")

    def test_unknown_project_is_validation_error(self):
        from sre_work.config import load_profile
        from sre_work.errors import ValidationError

        with TempHome() as home:
            p = load_profile(TEST_PROFILE)
            p.rally.project = "Nope"
            with self.assertRaises(ValidationError):
                tracker(FakeRally(), home, p).project_ref()

    def test_search_builds_query_and_scopes_project(self):
        from sre_work.adapters.base import SearchQuery

        with TempHome() as home:
            fake = FakeRally()
            items = tracker(fake, home).search(SearchQuery(text="pnr sync", service="PNR Sync"))
            q = [params_of(r) for r in fake.requests if "/hierarchicalrequirement" in r.url][0]
            self.assertIn('(Name contains "pnr")', q["query"])
            self.assertIn('(Name contains "sync")', q["query"])
            self.assertIn('(Tags.Name = "PNR Sync")', q["query"])
            self.assertIn('(ScheduleState != "Completed")', q["query"])
            self.assertIn('(ScheduleState != "Accepted")', q["query"])
            self.assertEqual(q["project"], "/project/200")
            self.assertEqual(q["projectScopeDown"], "false")
            self.assertIn("FormattedID", q["fetch"].split(","))
            self.assertEqual([i.id for i in items], ["US1190"])

    def test_search_by_id(self):
        from sre_work.adapters.base import SearchQuery

        with TempHome() as home:
            items = tracker(FakeRally(), home).search(SearchQuery(text="us1234"))
            self.assertEqual([i.id for i in items], ["US1234"])

    def test_get_returns_children_latest_comments_and_text(self):
        with TempHome() as home:
            item = tracker(FakeRally(), home).get("US1234")
            self.assertEqual(item.title, "Fix PNR sync retry")
            self.assertEqual(item.state, "In-Progress")
            self.assertEqual(item.owner, "Andrii K")
            self.assertEqual(item.iteration, "Sprint 48")
            self.assertEqual(item.parent, "TF102")
            self.assertEqual(item.tags, ["incident-followup"])
            self.assertEqual(item.url, "https://rally1.rallydev.com/#/detail/userstory/700")
            self.assertEqual(item.description, "Retries pile up when PNR ABC12D is locked.\n\n- see runbook")
            self.assertEqual([c["id"] for c in item.children], ["TA55"])
            self.assertEqual([d["text"] for d in item.discussion], ["Reviewed.", "PR is up.",
                                                                     "Mail j.doe@example.com for access."])
            self.assertEqual(item.discussion[0]["author"], "Jane Doe")

    def test_get_unknown_id(self):
        from sre_work.errors import ValidationError

        with TempHome() as home:
            with self.assertRaises(ValidationError):
                tracker(FakeRally(), home).get("US9999")

    def test_my_items_filters_owner_and_iteration(self):
        with TempHome() as home:
            fake = FakeRally()
            items = tracker(fake, home).my_items(iteration="current")
            self.assertEqual(sorted(i.id for i in items), ["DE456", "TA55", "US1234"])
            q = [params_of(r)["query"] for r in fake.requests if "/hierarchicalrequirement" in r.url][-1]
            self.assertIn("(Owner = /user/1)", q)
            self.assertIn("(Iteration = /iteration/401)", q)

    def test_my_items_without_iteration_excludes_done(self):
        with TempHome() as home:
            items = tracker(FakeRally(), home).my_items()
            self.assertEqual(sorted(i.id for i in items), ["DE456", "TA55", "US1190", "US1234"])

    def test_iteration_current_lists_items_and_blockers(self):
        with TempHome() as home:
            it = tracker(FakeRally(), home).iteration("current")
            self.assertEqual(it.name, "Sprint 48")
            ids = {i.id: i for i in it.items}
            self.assertEqual(sorted(ids), ["DE456", "US1234", "US1300"])
            self.assertTrue(ids["DE456"].blocked)
            self.assertEqual(ids["DE456"].blocked_reason, "waiting on networking")
            self.assertEqual(tracker(FakeRally(), home).iteration("next").name, "Sprint 49")

    def test_pagination_follows_total_result_count(self):
        from sre_work.adapters.base import SearchQuery

        with TempHome() as home:
            fake = FakeRally()
            for i in range(250):
                fake.add("hierarchicalrequirement", 10000 + i, FormattedID=f"US{20000 + i}", Name=f"bulk {i}",
                         Owner="/user/2", ScheduleState="Defined", Blocked=False, BlockedReason="",
                         Project="/project/200", LastUpdateDate="2026-11-01T00:00:00.000Z", Tags=[])
            items = tracker(fake, home).search(SearchQuery(text="bulk", limit=300, type="story"))
            self.assertEqual(len(items), 250)
            pages = [params_of(r) for r in fake.requests if "/hierarchicalrequirement" in r.url]
            self.assertEqual([p["start"] for p in pages], ["1", "201"])

    def test_rally_200_with_errors_maps_to_api_error(self):
        from sre_work.adapters.base import SearchQuery
        from sre_work.errors import ApiError
        from sre_work.http import Response

        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            t.workspace_ref(), t.project_ref()
            body = b'{"QueryResult": {"Errors": ["Could not parse: Unknown operator"], "Warnings": [], "Results": []}}'
            t.http.transport = lambda req: Response(200, {}, body)
            with self.assertRaises(ApiError) as cm:
                t.search(SearchQuery(text="x", type="story"))
            self.assertIn("Could not parse", cm.exception.message)

    def test_not_authorized_maps_to_auth_error(self):
        from sre_work.adapters.base import SearchQuery
        from sre_work.errors import AuthError
        from sre_work.http import Response

        with TempHome() as home:
            t = tracker(FakeRally(), home)
            t.workspace_ref(), t.project_ref()
            body = b'{"QueryResult": {"Errors": ["Not authorized to perform action: Invalid key"], "Warnings": []}}'
            t.http.transport = lambda req: Response(200, {}, body)
            with self.assertRaises(AuthError):
                t.search(SearchQuery(text="x", type="story"))

    def test_discover_lists_prefixes_states_tags_portfolio(self):
        with TempHome() as home:
            d = tracker(FakeRally(), home).discover()
            prefixes = {t["prefix"]: t["type_path"] for t in d["types"]}
            self.assertEqual(prefixes["TF"], "PortfolioItem/TeamFeature")
            self.assertEqual(prefixes["FEA"], "PortfolioItem/Feature")
            lowest = [t for t in d["types"] if t.get("lowest_portfolio")]
            self.assertEqual([t["prefix"] for t in lowest], ["TF"])
            self.assertEqual(d["states"]["HierarchicalRequirement"]["ScheduleState"],
                             ["Defined", "In-Progress", "Completed", "Accepted"])
            self.assertEqual(d["states"]["Task"]["State"], ["Defined", "In-Progress", "Completed"])
            self.assertIn("incident-followup", d["tags"])
            self.assertEqual(sorted(p["id"] for p in d["portfolio"]), ["FEA7", "TF101", "TF102"])
            self.assertEqual(d["workspace"], {"name": "Sabre Test", "ref": "/workspace/100"})

    def test_attributes_report_required_and_allowed(self):
        with TempHome() as home:
            attrs = tracker(FakeRally(), home).attributes("Defect")
            self.assertTrue(attrs["Severity"]["required"])
            self.assertIn("Minor Problem", attrs["Severity"]["allowed"])

    def test_validate_key(self):
        from sre_work.adapters.rally import validate_key
        from sre_work.config import load_profile
        from sre_work.errors import AuthError
        from sre_work.http import HttpClient

        p = load_profile(TEST_PROFILE)
        http = HttpClient(p.allowed_hosts(), transport=FakeRally())
        self.assertEqual(validate_key(p, RO_KEY, http).display_name, "Andrii K")
        with self.assertRaises(AuthError):
            validate_key(p, "_wrong", http)


if __name__ == "__main__":
    unittest.main()
