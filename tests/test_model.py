import copy
import unittest

from tests.helpers import TEST_PROFILE

SPEC_EXAMPLE = {
    "items": [
        {
            "type": "story",
            "title": "Alert on PNR sync queue lag above 5 min",
            "context": "Lag spikes went unnoticed during the last incident.",
            "done_criteria": ["Alert with runbook link", "Verified in staging"],
            "service": "PNR Sync",
            "tags": ["incident-followup", "reliability"],
            "source": {"kind": "incident", "ref": "INC0123456"},
        }
    ]
}


def profile():
    from sre_work.config import load_profile

    return load_profile(TEST_PROFILE)


def details_of(fn):
    from sre_work.errors import ValidationError

    try:
        fn()
    except ValidationError as e:
        return " | ".join([e.message] + e.details)
    raise AssertionError("expected ValidationError")


class DraftTests(unittest.TestCase):
    def test_valid_story_parses(self):
        from sre_work.model import parse_plan_input

        plan = parse_plan_input(copy.deepcopy(SPEC_EXAMPLE), profile())
        self.assertEqual(len(plan.creates), 1)
        d = plan.creates[0]
        self.assertEqual(d.type, "story")
        self.assertEqual(d.iteration, "current")
        self.assertEqual(d.tags, ["incident-followup", "reliability"])
        self.assertEqual(d.source.kind, "incident")
        self.assertEqual(d.source.ref, "INC0123456")
        self.assertIsNone(d.parent)
        self.assertEqual(plan.updates, [])

    def test_create_key_and_items_alias_are_exclusive(self):
        from sre_work.model import parse_plan_input

        p = profile()
        data = {"create": SPEC_EXAMPLE["items"]}
        self.assertEqual(len(parse_plan_input(data, p).creates), 1)
        both = {"create": SPEC_EXAMPLE["items"], "items": SPEC_EXAMPLE["items"]}
        self.assertIn("either", details_of(lambda: parse_plan_input(both, p)))

    def test_wrong_types_are_reported_per_field(self):
        from sre_work.model import parse_plan_input

        bad = copy.deepcopy(SPEC_EXAMPLE["items"][0])
        bad.update({"tags": "toil", "done_criteria": "x", "estimate": "big", "colour": "red"})
        msg = details_of(lambda: parse_plan_input({"create": [bad]}, profile()))
        for path in ("create[0].tags", "create[0].done_criteria", "create[0].estimate", "create[0].colour"):
            self.assertIn(path, msg)

    def test_not_an_object(self):
        from sre_work.model import parse_plan_input

        for data in ([], "x", None, {}, {"create": []}, {"create": "x"}, {"nonsense": 1}):
            with self.subTest(data=data):
                details_of(lambda: parse_plan_input(data, profile()))

    def test_task_requires_parent(self):
        from sre_work.model import parse_plan_input

        task = {"type": "task", "title": "Rotate certs", "context": "Expiring", "service": "PNR Sync",
                "source": {"kind": "manual", "ref": "chat"}}
        self.assertIn("create[0].parent", details_of(lambda: parse_plan_input({"create": [task]}, profile())))
        task["parent"] = "US1234"
        self.assertEqual(parse_plan_input({"create": [task]}, profile()).creates[0].parent, "US1234")

    def test_story_requires_done_criteria(self):
        from sre_work.model import parse_plan_input

        story = copy.deepcopy(SPEC_EXAMPLE["items"][0])
        story["done_criteria"] = []
        self.assertIn("create[0].done_criteria", details_of(lambda: parse_plan_input({"create": [story]}, profile())))

    def test_title_over_120_rejected(self):
        from sre_work.model import parse_plan_input

        story = copy.deepcopy(SPEC_EXAMPLE["items"][0])
        story["title"] = "x" * 121
        self.assertIn("120", details_of(lambda: parse_plan_input({"create": [story]}, profile())))
        story["title"] = "x" * 120
        parse_plan_input({"create": [story]}, profile())

    def test_unknown_service_and_tag_rejected_with_allowed_values(self):
        from sre_work.model import parse_plan_input

        story = copy.deepcopy(SPEC_EXAMPLE["items"][0])
        story["service"] = "Billing"
        story["tags"] = ["toil", "urgent"]
        msg = details_of(lambda: parse_plan_input({"create": [story]}, profile()))
        self.assertIn("PNR Search", msg)
        self.assertIn("'urgent'", msg)

    def test_iteration_and_source_kind_values(self):
        from sre_work.model import parse_plan_input

        story = copy.deepcopy(SPEC_EXAMPLE["items"][0])
        story["iteration"] = "later"
        story["source"] = {"kind": "slack", "ref": "x"}
        msg = details_of(lambda: parse_plan_input({"create": [story]}, profile()))
        self.assertIn("create[0].iteration", msg)
        self.assertIn("create[0].source.kind", msg)

    def test_unknown_parent_prefix_rejected(self):
        from sre_work.model import parse_plan_input

        story = copy.deepcopy(SPEC_EXAMPLE["items"][0])
        story["parent"] = "ZZ12"
        self.assertIn("create[0].parent", details_of(lambda: parse_plan_input({"create": [story]}, profile())))

    def test_too_many_items(self):
        from sre_work.model import parse_plan_input

        items = [copy.deepcopy(SPEC_EXAMPLE["items"][0]) for _ in range(11)]
        self.assertIn("10", details_of(lambda: parse_plan_input({"create": items}, profile())))


class ChangeTests(unittest.TestCase):
    def test_normalize_state_aliases(self):
        from sre_work.model import normalize_state

        p = profile()
        self.assertEqual(normalize_state("done", "story", p), "Completed")
        self.assertEqual(normalize_state("in progress", "task", p), "In-Progress")
        self.assertEqual(normalize_state("ACCEPTED", "story", p), "Accepted")
        msg = details_of(lambda: normalize_state("Accepted", "task", p))
        self.assertIn("Defined, In-Progress, Completed", msg)

    def test_update_entries_parsed(self):
        from sre_work.model import parse_plan_input

        data = {"update": [{"id": "us1234", "state": "done", "pr_url": "https://github.com/sabre/x/pull/87"}]}
        plan = parse_plan_input(data, profile())
        item_id, change = plan.updates[0]
        self.assertEqual(item_id, "US1234")
        self.assertEqual(change.state, "Completed")
        self.assertEqual(change.pr_url, "https://github.com/sabre/x/pull/87")

    def test_block_requires_reason(self):
        from sre_work.model import parse_change

        self.assertIn("reason", details_of(lambda: parse_change("US1", {"block": "  "}, profile())))

    def test_block_and_unblock_conflict(self):
        from sre_work.model import parse_change

        details_of(lambda: parse_change("US1", {"block": "net", "unblock": True}, profile()))

    def test_empty_change_rejected(self):
        from sre_work.model import parse_change

        self.assertIn("nothing", details_of(lambda: parse_change("US1", {}, profile())).lower())

    def test_pr_url_must_be_http(self):
        from sre_work.model import parse_change

        details_of(lambda: parse_change("US1", {"pr_url": "javascript:alert(1)"}, profile()))

    def test_state_change_on_portfolio_item_rejected(self):
        from sre_work.model import parse_change

        details_of(lambda: parse_change("TF101", {"state": "done"}, profile()))


class NamingTests(unittest.TestCase):
    def test_branch_name_and_slug_cut(self):
        from sre_work.model import branch_name, slugify

        self.assertEqual(branch_name("US1234", "Alert on PNR sync queue lag above 5 min"),
                         "US1234-alert-on-pnr-sync-queue-lag-above-5-min")
        self.assertEqual(slugify("Investigate intermittent timeouts between PNR sync and ticketing"),
                         "investigate-intermittent-timeouts")
        self.assertEqual(slugify("Zażółć gęślą jaźń — fix!"), "zazolc-gesla-jazn-fix")


if __name__ == "__main__":
    unittest.main()
