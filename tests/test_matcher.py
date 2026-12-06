"""Matcher behaviour: every golden case, plus paths the golden set does not cover."""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from recon.harness import load, run_all  # noqa: E402
from recon.matcher import reconcile  # noqa: E402

CFG = load()["defaults"]


def line(id_, amount, ref="", memo="", day=10, currency="MYR"):
    return {"id": id_, "date": date(2026, 11, day), "amount_minor": amount, "currency": currency,
            "reference": ref, "memo": memo}


class GoldenTests(unittest.TestCase):
    def test_every_golden_case_decision_matches(self):
        failures = {r.case_id: r.decision_diffs for r in run_all() if not r.decision_ok}
        self.assertEqual(failures, {})


class UncoveredPathTests(unittest.TestCase):
    def test_single_amount_only_candidate_is_suggested_not_matched(self):
        r = reconcile([line("B1", 5000, memo="TRANSFER")], [line("L1", 5000, ref="INV-1")], [], CFG)
        self.assertEqual(r.matches, [])
        self.assertEqual(r.suggestions[0]["reason"], "amount_only_match")
        self.assertEqual(r.route, "review")

    def test_overpayment_is_flagged_with_the_excess(self):
        r = reconcile([line("B1", 12000, ref="INV-2")], [line("L1", 10000, ref="INV-2")], [], CFG)
        self.assertEqual(r.suggestions, [{"bank": ["B1"], "ledger": ["L1"], "reason": "overpayment", "variance_minor": 2000}])

    def test_fx_outside_tolerance_is_a_variance_not_a_match(self):
        fx = [{"base": "USD", "quote": "MYR", "date": date(2026, 11, 10), "rate": "4.71"}]
        r = reconcile([line("B1", 25000, ref="INV-3", currency="USD")], [line("L1", 125000, ref="INV-3")], fx, CFG)
        self.assertEqual(r.matches, [])
        self.assertIn("fx_variance", r.review_reasons)

    def test_date_window_edge(self):
        inside = reconcile([line("B1", 100, ref="INV-4", day=13)], [line("L1", 100, ref="INV-4", day=10)], [], CFG)
        outside = reconcile([line("B1", 100, ref="INV-4", day=14)], [line("L1", 100, ref="INV-4", day=10)], [], CFG)
        self.assertEqual(inside.matches[0]["rule"], "date_lag")
        self.assertEqual(outside.matches, [])
        self.assertEqual(outside.review_reasons, ["outside_date_window"])

    def test_clean_batch_posts_automatically(self):
        r = reconcile([line("B1", 100, ref="INV-5")], [line("L1", 100, ref="INV-5")], [], CFG)
        self.assertEqual((r.route, r.review_reasons), ("auto", []))


if __name__ == "__main__":
    unittest.main()
