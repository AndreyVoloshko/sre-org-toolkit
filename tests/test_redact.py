import json
import unittest
from collections import Counter

from tests.helpers import FIXTURES, TEST_PROFILE

CORPUS = json.loads((FIXTURES / "redaction_corpus.json").read_text(encoding="utf-8"))


def redactor():
    from sre_work.config import load_profile
    from sre_work.redact import make_redactor

    return make_redactor(load_profile(TEST_PROFILE))


class RedactionTests(unittest.TestCase):
    def test_corpus_has_enough_lines(self):
        self.assertGreaterEqual(len(CORPUS), 50)

    def test_corpus(self):
        r = redactor()
        for case in CORPUS:
            with self.subTest(text=case["text"]):
                kinds = [k for k, _, _ in r.find(case["text"])]
                self.assertEqual(sorted(kinds), sorted(case["expect"]))

    def test_redact_is_idempotent(self):
        r = redactor()
        for case in CORPUS:
            with self.subTest(text=case["text"]):
                once, _ = r.redact(case["text"])
                twice, counts = r.redact(once)
                self.assertEqual(twice, once)
                self.assertEqual(counts, Counter())

    def test_label_replaces_only_the_locator(self):
        text, counts = redactor().redact("PNR ABC12D failed")
        self.assertEqual(text, "PNR [REDACTED:pnr] failed")
        self.assertEqual(counts, Counter({"pnr": 1}))

    def test_label_replaces_only_the_secret_value(self):
        text, _ = redactor().redact("password = hunter2!")
        self.assertEqual(text, "password = [REDACTED:token]")

    def test_find_reports_spans(self):
        self.assertEqual(redactor().find("mail a@b.io"), [("email", 5, 11)])

    def test_redact_obj_skips_structural_keys(self):
        obj = {"id": "US1", "title": "call +48 600 000 000",
               "source": {"kind": "thread", "ref": "teams: PNR ABC12D outage"},
               "tags": ["toil"], "done_criteria": ["mail ops@example.com"]}
        out, counts = redactor().redact_obj(obj)
        self.assertEqual(out["id"], "US1")
        self.assertEqual(out["title"], "call [REDACTED:phone]")
        self.assertEqual(out["source"]["kind"], "thread")
        self.assertEqual(out["source"]["ref"], "teams: PNR [REDACTED:pnr] outage")
        self.assertEqual(out["done_criteria"], ["mail [REDACTED:email]"])
        self.assertEqual(counts, Counter({"phone": 1, "pnr": 1, "email": 1}))
        self.assertEqual(obj["title"], "call +48 600 000 000", "input must not be mutated")

    def test_refs_are_never_redacted(self):
        # 4111111111111111 passes the card checksum: inside a ref it must stay intact.
        op = {"resolved": {"owner_ref": "/user/4111111111111111", "tag_refs": ["/tag/4111111111111111"],
                           "parent_ref": "/portfolioitem/teamfeature/4111111111111111"},
              "target_ref": "/hierarchicalrequirement/4111111111111111"}
        out, counts = redactor().redact_obj(op)
        self.assertEqual(out, op)
        self.assertEqual(counts, Counter())
        self.assertEqual(redactor().find_obj(op), [])
        self.assertEqual(redactor().redact("see /defect/4111111111111111")[1], Counter())

    def test_profile_prefix_allowlisted(self):
        text, counts = redactor().redact("record FEA123 and locator TF1234")
        self.assertEqual(text, "record FEA123 and locator TF1234")
        self.assertEqual(counts, Counter())

    def test_extra_and_allow_patterns(self):
        from sre_work.redact import Redactor

        r = Redactor(allow=["QWERTY"], extra=[("employee-id", r"\bE\d{6}\b")])
        self.assertEqual(r.redact("PNR QWERTY")[0], "PNR QWERTY")
        self.assertEqual(r.redact("badge E123456")[0], "badge [REDACTED:employee-id]")

    def test_format_summary(self):
        from sre_work.redact import format_summary

        self.assertEqual(format_summary(Counter({"email": 1, "pnr": 2})), "PNR×2, email×1")
        self.assertEqual(format_summary(Counter()), "none")


if __name__ == "__main__":
    unittest.main()
