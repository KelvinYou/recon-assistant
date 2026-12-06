"""The validator must reject each kind of wrong expected answer.

Each test corrupts one real golden case in a specific way and checks the
validator names the problem. If a corruption slips through, the golden set
could carry a wrong "truth" and the harness would reward a broken matcher.
"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from validate_cases import validate  # noqa: E402

DOCUMENT = yaml.safe_load((ROOT / "evals" / "golden_cases.yaml").read_text(encoding="utf-8"))


def corrupt(case_id: str, mutate) -> list[str]:
    document = copy.deepcopy(DOCUMENT)
    case = next(c for c in document["cases"] if c["id"] == case_id)
    mutate(case)
    return validate(document)


class GoldenSetTests(unittest.TestCase):
    def test_shipped_cases_are_consistent(self):
        self.assertEqual(validate(DOCUMENT), [])

    def test_there_are_fifteen_distinct_failure_modes(self):
        cases = DOCUMENT["cases"]
        self.assertEqual(len(cases), 15)
        self.assertEqual(len({c["guards_against"] for c in cases}), 15)


class CorruptionTests(unittest.TestCase):
    def assertCaught(self, errors: list[str], fragment: str):
        self.assertTrue(any(fragment in e for e in errors), f"{fragment!r} not in {errors}")

    def test_wrong_fee_amount(self):
        def m(c):
            c["expected"]["matches"][0]["adjustment_minor"] = 200
        self.assertCaught(corrupt("RC-03", m), "fee should be 220")

    def test_split_that_does_not_sum(self):
        def m(c):
            c["input"]["ledger"][2]["amount_minor"] = 12500
        self.assertCaught(corrupt("RC-05", m), "amounts differ by -50")

    def test_line_left_out_of_the_answer(self):
        def m(c):
            c["expected"]["unmatched_bank"] = []
        self.assertCaught(corrupt("RC-07", m), "bank ids must each appear once")

    def test_auto_route_with_open_items(self):
        def m(c):
            c["expected"]["route"] = "auto"
        self.assertCaught(corrupt("RC-08", m), "route auto requires")

    def test_review_without_a_reason(self):
        def m(c):
            c["expected"]["review_reasons"] = []
        self.assertCaught(corrupt("RC-13", m), "requires at least one review reason")

    def test_fx_match_on_a_stale_rate(self):
        def m(c):
            c["input"]["fx"][0]["date"] = c["input"]["fx"][0]["date"].replace(day=10)
        self.assertCaught(corrupt("RC-10", m), "no usable FX rate")

    def test_exact_rule_with_a_date_gap(self):
        def m(c):
            c["expected"]["matches"][0]["rule"] = "exact"
        self.assertCaught(corrupt("RC-02", m), "rule exact needs identical dates")

    def test_float_amount(self):
        def m(c):
            c["input"]["bank"][0]["amount_minor"] = 1250.0
        self.assertCaught(corrupt("RC-01", m), "amount_minor must be an integer")

    def test_rounding_gap_over_tolerance(self):
        def m(c):
            c["input"]["bank"][2]["amount_minor"] = 33300
        self.assertCaught(corrupt("RC-15", m), "rounding gap")

    def test_explanation_citing_a_missing_line(self):
        def m(c):
            c["expected"]["explanation"]["must_cite"].append("B9")
        self.assertCaught(corrupt("RC-14", m), "explanation cites unknown ids")


if __name__ == "__main__":
    unittest.main()
