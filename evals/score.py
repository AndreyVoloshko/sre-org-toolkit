#!/usr/bin/env python3
"""Score extraction evals: the drafts an agent produced vs. the expected items, field by field.

    python3 evals/score.py --cases evals/capture/cases --results evals/results [--min 15] [--json]

A result file is <case id>.json holding either the drafts JSON the agent passed to `sre plan create`
({"create": [...]} or {"items": [...]}) or a copied plan file from ~/.sre-toolkit/plans/.
Checks per expected item: type, service, tags (same set), title keywords (at least half present),
done criteria present for stories/defects, source kind; and the number of items. A case passes when
every check passes. Exit 0 when passed >= --min (default: three quarters of the cases, i.e. 15 of 20).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path


def load_items(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "operations" in data:
        return [op["item"] for op in data["operations"] if op.get("op") == "create"]
    if isinstance(data, dict):
        return list(data.get("create", data.get("items", [])))
    return list(data) if isinstance(data, list) else []


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def keyword_share(title: str, keywords: list[str]) -> float:
    words = _words(title)
    return sum(1 for k in keywords if k.lower() in words) / len(keywords) if keywords else 1.0


def check_item(expected: dict, got: dict) -> list[str]:
    failures = []
    if got.get("type") != expected["type"]:
        failures.append(f"type: expected {expected['type']}, got {got.get('type')}")
    if "service" in expected and got.get("service") != expected["service"]:
        failures.append(f"service: expected {expected['service']}, got {got.get('service')}")
    if "tags" in expected and set(got.get("tags") or []) != set(expected["tags"]):
        failures.append(f"tags: expected {sorted(expected['tags'])}, got {sorted(got.get('tags') or [])}")
    share = keyword_share(got.get("title", ""), expected.get("title_keywords", []))
    if share < 0.5:
        failures.append(f"title: '{got.get('title', '')}' has {share:.0%} of {expected['title_keywords']}")
    if expected["type"] in ("story", "defect") and not got.get("done_criteria"):
        failures.append("done_criteria: missing")
    kind = (got.get("source") or {}).get("kind")
    if "source_kind" in expected and kind != expected["source_kind"]:
        failures.append(f"source.kind: expected {expected['source_kind']}, got {kind}")
    return failures


def score_case(case: dict, items: list[dict] | None) -> list[str]:
    if items is None:
        return ["no result file"]
    expected = case["expected"]["items"]
    failures = []
    if len(items) != len(expected):
        failures.append(f"count: expected {len(expected)} items, got {len(items)}")
    remaining = list(items)
    for i, exp in enumerate(expected, 1):
        if not remaining:
            break
        best = max(remaining, key=lambda g: keyword_share(g.get("title", ""), exp.get("title_keywords", [])))
        remaining.remove(best)
        failures += [f"item {i} {f}" for f in check_item(exp, best)]
    return failures


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--cases", default=str(Path(__file__).parent / "capture" / "cases"))
    ap.add_argument("--results", required=True)
    ap.add_argument("--min", type=int, help="cases that must pass (default: 75%% of the cases)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    cases = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(args.cases).glob("*.json"))]
    report = []
    for case in cases:
        result = Path(args.results) / f"{case['id']}.json"
        failures = score_case(case, load_items(result) if result.is_file() else None)
        report.append({"id": case["id"], "passed": not failures, "failures": failures})
    passed = sum(r["passed"] for r in report)
    required = args.min if args.min is not None else math.ceil(0.75 * len(cases))
    if args.json:
        print(json.dumps({"passed": passed, "total": len(cases), "required": required, "cases": report}, indent=2))
    else:
        for r in report:
            print(f"{'PASS' if r['passed'] else 'FAIL'}  {r['id']}" + "".join(f"\n      {f}" for f in r["failures"]))
        print(f"\n{passed} of {len(cases)} cases passed; {required} required.")
    return 0 if passed >= required else 1


if __name__ == "__main__":
    sys.exit(main())
