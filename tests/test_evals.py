import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import ROOT

SCORE = ROOT / "evals" / "score.py"
CASES = ROOT / "evals" / "capture" / "cases"

CASE = {
    "id": "t1",
    "input": "Marta: sync lagged, nobody paged. Tom: let's alert on queue lag.",
    "expected": {"items": [{"type": "story", "service": "PNR Sync", "tags": ["reliability"],
                            "title_keywords": ["alert", "lag"], "source_kind": "thread"}]},
}
GOOD = {"create": [{"type": "story", "title": "Alert on PNR sync queue lag above 5 min", "context": "x",
                    "done_criteria": ["Alert fires"], "service": "PNR Sync", "tags": ["reliability"],
                    "source": {"kind": "thread", "ref": "teams: lag"}}]}


def run_score(cases: dict, results: dict, *extra) -> tuple[int, dict]:
    with tempfile.TemporaryDirectory() as tmp:
        cdir, rdir = Path(tmp, "cases"), Path(tmp, "results")
        cdir.mkdir()
        rdir.mkdir()
        for cid, case in cases.items():
            (cdir / f"{cid}.json").write_text(json.dumps(case))
        for cid, result in results.items():
            (rdir / f"{cid}.json").write_text(json.dumps(result))
        proc = subprocess.run([sys.executable, str(SCORE), "--cases", str(cdir), "--results", str(rdir), "--json",
                               *extra], capture_output=True, text=True)
        return proc.returncode, json.loads(proc.stdout)


class ScoreTests(unittest.TestCase):
    def test_perfect_case_passes(self):
        code, report = run_score({"t1": CASE}, {"t1": GOOD})
        self.assertEqual(code, 0)
        self.assertEqual(report["passed"], 1)
        self.assertEqual(report["cases"][0]["failures"], [])

    def test_wrong_fields_fail_with_reasons(self):
        bad = json.loads(json.dumps(GOOD))
        bad["create"][0].update(type="task", service="Ticketing", tags=[], done_criteria=[])
        bad["create"][0]["title"] = "Do something"
        code, report = run_score({"t1": CASE}, {"t1": bad}, "--min", "1")
        self.assertEqual(code, 1)
        failures = " ".join(report["cases"][0]["failures"])
        for field in ("type", "service", "tags", "title"):
            self.assertIn(field, failures)

    def test_missing_result_and_wrong_count_fail(self):
        two = {"create": GOOD["create"] * 2}
        code, report = run_score({"t1": CASE, "t2": dict(CASE, id="t2")}, {"t1": two}, "--min", "0")
        self.assertEqual(code, 0)
        by_id = {c["id"]: c for c in report["cases"]}
        self.assertIn("count", " ".join(by_id["t1"]["failures"]))
        self.assertIn("no result", " ".join(by_id["t2"]["failures"]))
        self.assertEqual(report["passed"], 0)

    def test_plan_file_is_accepted_as_result(self):
        plan = {"id": "p-abc123", "operations": [{"op": "create", "item": GOOD["create"][0], "resolved": {}}]}
        code, report = run_score({"t1": CASE}, {"t1": plan})
        self.assertEqual(report["passed"], 1)

    def test_default_threshold_is_three_quarters(self):
        cases = {f"c{i}": dict(CASE, id=f"c{i}") for i in range(4)}
        results = {f"c{i}": GOOD for i in range(3)}
        code, report = run_score(cases, results)
        self.assertEqual((report["passed"], report["required"], code), (3, 3, 0))

    def test_sample_cases_are_well_formed(self):
        files = sorted(CASES.glob("*.json"))
        self.assertGreaterEqual(len(files), 3)
        for f in files:
            case = json.loads(f.read_text())
            with self.subTest(case=f.name):
                self.assertEqual(case["id"], f.stem.split("-")[0])
                self.assertTrue(case["input"].strip())
                for item in case["expected"]["items"]:
                    self.assertIn(item["type"], ("story", "defect", "task"))
                    self.assertTrue(item["title_keywords"])
                    self.assertIn(item["source_kind"], ("thread", "email", "incident", "session", "pr", "manual"))


if __name__ == "__main__":
    unittest.main()
