import copy
import unittest

from tests.fake_rally import FakeRally
from tests.helpers import RW_KEY, TEST_PROFILE, TempHome
from tests.test_rally_reads import tracker

STORY = {
    "type": "story",
    "title": "Alert on PNR sync queue lag above 5 min",
    "context": "Lag spikes went unnoticed during the last incident.",
    "done_criteria": ["Alert with runbook link", "Verified in staging"],
    "service": "PNR Sync",
    "tags": ["incident-followup"],
    "source": {"kind": "incident", "ref": "INC0123456", "note": ""},
}


def draft(**over):
    from sre_work.model import Draft

    d = copy.deepcopy(STORY)
    d.update(over)
    d.setdefault("source", STORY["source"])
    return Draft.from_dict({"owner": None, "parent": None, "iteration": "current", "estimate": None, **d})


def body_of(fake, n=-1):
    import json

    return json.loads(fake.posts()[n].body.decode("utf-8"))


def profile():
    from sre_work.config import load_profile

    return load_profile(TEST_PROFILE)


class CreateTests(unittest.TestCase):
    def test_create_body_story(self):
        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            op = t.plan_create(draft())
            self.assertEqual(op["resolved"]["parent"], "TF102")
            self.assertEqual(op["resolved"]["parent_source"], "profile")
            result = t.apply(op)
            self.assertTrue(result["ok"], result)
            req = fake.posts()[0]
            self.assertTrue(req.url.split("?")[0].endswith("/hierarchicalrequirement/create"))
            self.assertEqual(req.headers["ZSESSIONID"], RW_KEY)
            fields = body_of(fake)["HierarchicalRequirement"]
            self.assertEqual(fields["Name"], "Alert on PNR sync queue lag above 5 min")
            self.assertEqual(fields["Project"], {"_ref": "/project/200"})
            self.assertEqual(fields["Owner"], {"_ref": "/user/1"})
            self.assertEqual(fields["Iteration"], {"_ref": "/iteration/401"})
            self.assertEqual(fields["PortfolioItem"], {"_ref": "/portfolioitem/teamfeature/611"})
            self.assertEqual(fields["Tags"], [{"_ref": "/tag/302"}, {"_ref": "/tag/306"}])
            desc = fields["Description"]
            self.assertIn("<p>Lag spikes went unnoticed during the last incident.</p>", desc)
            self.assertIn("<li>Alert with runbook link</li>", desc)
            self.assertIn("INC0123456", desc)
            self.assertIn("sre-toolkit", desc)
            self.assertNotIn("PlanEstimate", fields)
            self.assertEqual(result["id"], "US1401")
            self.assertRegex(result["url"], r"^https://rally1\.rallydev\.com/#/detail/userstory/\d+$")
            self.assertEqual(fake.find("US1401")[1]["Name"], "Alert on PNR sync queue lag above 5 min")

    def test_create_task_uses_workproduct_and_estimate(self):
        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            t.apply(t.plan_create(draft(type="task", parent="US1234", estimate=2, done_criteria=[], tags=[])))
            fields = body_of(fake)["Task"]
            self.assertEqual(fields["WorkProduct"], {"_ref": "/hierarchicalrequirement/700"})
            self.assertEqual(fields["Estimate"], 2.0)
            self.assertNotIn("PortfolioItem", fields)
            self.assertNotIn("PlanEstimate", fields)

    def test_defect_parent_is_requirement_and_defaults_applied(self):
        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            t.apply(t.plan_create(draft(type="defect", parent="US1234")))
            fields = body_of(fake)["Defect"]
            self.assertEqual(fields["Requirement"], {"_ref": "/hierarchicalrequirement/700"})
            self.assertEqual(fields["Severity"], "Minor Problem")

    def test_wrong_parent_relationships_rejected(self):
        from sre_work.errors import ValidationError

        with TempHome() as home:
            t = tracker(FakeRally(), home)
            for d in (draft(type="defect", parent="TF101"), draft(type="task", parent="TF101", done_criteria=[]),
                      draft(type="story", parent="TA55")):
                with self.subTest(type=d.type, parent=d.parent):
                    with self.assertRaises(ValidationError):
                        t.plan_create(d)

    def test_missing_tag_in_rally_is_validation_error(self):
        from sre_work.errors import ValidationError

        with TempHome() as home:
            fake = FakeRally()
            del fake.objects["/tag/300"]  # "toil"
            with self.assertRaises(ValidationError) as cm:
                tracker(fake, home).plan_create(draft(tags=["toil"]))
            self.assertIn("toil", " ".join([cm.exception.message] + cm.exception.details))
            self.assertIn("never creates tags", cm.exception.hint)
            self.assertEqual(fake.posts(), [])

    def test_done_criteria_field_mode(self):
        with TempHome() as home:
            p = profile()
            p.rally.done_criteria_field = "c_AcceptanceCriteria"
            fake = FakeRally()
            t = tracker(fake, home, p)
            t.apply(t.plan_create(draft()))
            fields = body_of(fake)["HierarchicalRequirement"]
            self.assertEqual(fields["c_AcceptanceCriteria"],
                             "<ul><li>Alert with runbook link</li><li>Verified in staging</li></ul>")
            self.assertNotIn("Done when", fields["Description"])

    def test_service_field_mode(self):
        with TempHome() as home:
            p = profile()
            p.rally.service_mode, p.rally.service_field = "field", "c_BusinessService"
            fake = FakeRally()
            t = tracker(fake, home, p)
            t.apply(t.plan_create(draft()))
            fields = body_of(fake)["HierarchicalRequirement"]
            self.assertEqual(fields["c_BusinessService"], "PNR Sync")
            self.assertEqual(fields["Tags"], [{"_ref": "/tag/302"}])

    def test_explicit_owner_resolved_and_unknown_rejected(self):
        from sre_work.errors import ValidationError

        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            op = t.plan_create(draft(owner="jane@example.com"))
            self.assertEqual(op["resolved"]["owner_ref"], "/user/2")
            self.assertEqual(op["resolved"]["owner_name"], "Jane Doe")
            with self.assertRaises(ValidationError):
                t.plan_create(draft(owner="nobody@example.com"))

    def test_iteration_none_and_missing_current(self):
        with TempHome() as home:
            fake = FakeRally()
            op = tracker(fake, home).plan_create(draft(iteration="none"))
            self.assertNotIn("iteration_ref", op["resolved"])
            del fake.objects["/iteration/401"]
        with TempHome() as home:
            op = tracker(fake, home).plan_create(draft())
            self.assertNotIn("iteration_ref", op["resolved"])
            self.assertTrue(any("no current iteration" in w for w in op["warnings"]))

    def test_duplicates_scored(self):
        with TempHome() as home:
            dups = tracker(FakeRally(), home).find_duplicates(draft())
            self.assertEqual([d["id"] for d in dups], ["US1190"])
            self.assertGreaterEqual(dups[0]["score"], 0.6)

    def test_incident_duplicate_found_by_description(self):
        with TempHome() as home:
            fake = FakeRally()
            fake.add("hierarchicalrequirement", 790, FormattedID="US1350", Name="Queue alarms", Owner="/user/2",
                     ScheduleState="Defined", Blocked=False, BlockedReason="", Project="/project/200",
                     Description="<p>Follow-up for INC0123456</p>", LastUpdateDate="2026-11-24T00:00:00.000Z", Tags=[])
            dups = tracker(fake, home).find_duplicates(draft())
            self.assertEqual(dups[0]["id"], "US1350")
            self.assertEqual(dups[0]["score"], 1.0)

    def test_apply_failure_is_reported_not_raised(self):
        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            op = t.plan_create(draft())
            fake.fail_next_post = "Validation error: HierarchicalRequirement.Name should not be null"
            result = t.apply(op)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"]["code"], "api")
            self.assertIn("should not be null", result["error"]["message"])


class UpdateTests(unittest.TestCase):
    def change(self, **kw):
        from sre_work.model import Change

        return Change(**kw)

    def test_update_state_story_and_task(self):
        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            op = t.plan_update("US1234", self.change(state="Completed"))
            self.assertEqual(op["before"]["state"], "In-Progress")
            self.assertTrue(t.apply(op)["ok"])
            self.assertTrue(fake.posts()[0].url.split("?")[0].endswith("/hierarchicalrequirement/700"))
            self.assertEqual(body_of(fake), {"HierarchicalRequirement": {"ScheduleState": "Completed"}})
            t.apply(t.plan_update("TA55", self.change(state="In-Progress")))
            self.assertEqual(body_of(fake), {"Task": {"State": "In-Progress"}})

    def test_block_and_unblock(self):
        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            t.apply(t.plan_update("TA55", self.change(block_reason="waiting on CAB")))
            self.assertEqual(body_of(fake), {"Task": {"Blocked": True, "BlockedReason": "waiting on CAB"}})
            t.apply(t.plan_update("DE456", self.change(unblock=True)))
            self.assertEqual(body_of(fake), {"Defect": {"Blocked": False, "BlockedReason": ""}})

    def test_comment_posts_conversationpost(self):
        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            t.apply(t.plan_update("US1234", self.change(comment="Deployed to staging")))
            self.assertTrue(fake.posts()[0].url.split("?")[0].endswith("/conversationpost/create"))
            self.assertEqual(body_of(fake), {"ConversationPost": {
                "Artifact": {"_ref": "/hierarchicalrequirement/700"}, "Text": "<p>Deployed to staging</p>"}})

    def test_link_pr_connection_mode(self):
        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            url = "https://github.com/sabre/pnr-sync/pull/87"
            t.apply(t.plan_update("US1234", self.change(pr_url=url, pr_title="Retry with backoff")))
            self.assertEqual(body_of(fake), {"PullRequest": {
                "Artifact": {"_ref": "/hierarchicalrequirement/700"}, "Url": url, "Name": "Retry with backoff",
                "ExternalId": "sabre/pnr-sync#87", "ExternalFormattedId": "#87"}})

    def test_link_pr_discussion_mode(self):
        with TempHome() as home:
            p = profile()
            p.rally.pr_mode = "discussion"
            fake = FakeRally()
            t = tracker(fake, home, p)
            url = "https://github.com/sabre/pnr-sync/pull/87"
            t.apply(t.plan_update("US1234", self.change(pr_url=url)))
            text = body_of(fake)["ConversationPost"]["Text"]
            self.assertIn(f'<a href="{url}">', text)

    def test_state_then_comment_partial_failure(self):
        with TempHome() as home:
            fake = FakeRally()
            t = tracker(fake, home)
            op = t.plan_update("US1234", self.change(state="Completed", comment="done"))
            fake.fail_on_post = {2: "Could not create ConversationPost"}
            result = t.apply(op)
            self.assertFalse(result["ok"])
            self.assertEqual([a["ok"] for a in result["actions"]], [True, False])

    def test_plan_update_flags_not_mine(self):
        with TempHome() as home:
            op = tracker(FakeRally(), home).plan_update("US1300", self.change(comment="ping"))
            self.assertTrue(op["not_mine"])
            self.assertEqual(op["owner_name"], "Jane Doe")

    def test_same_state_only_change_rejected(self):
        from sre_work.errors import ValidationError

        with TempHome() as home:
            with self.assertRaises(ValidationError) as cm:
                tracker(FakeRally(), home).plan_update("US1234", self.change(state="In-Progress"))
            self.assertIn("already", cm.exception.message)


if __name__ == "__main__":
    unittest.main()
