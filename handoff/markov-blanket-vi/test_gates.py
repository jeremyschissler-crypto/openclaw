"""Tests for restorability (Method 1) and promotion_gate (the §5 fix)."""

import json
import math
import os
import tempfile
import unittest

from promotion_gate import (
    VERDICT_DATA_INSUFFICIENT,
    VERDICT_KEEP,
    VERDICT_SPLIT_DISSOLVE_CANDIDATE,
    guarded_verdict,
    promotion_ready,
)
from restorability import (
    CLASS_GIT_TRACKED,
    CLASS_IRREPLACEABLE,
    CLASS_REGENERABLE,
    CLASS_UNCLASSIFIED,
    build_stub_table,
    ceiling_for,
    dissolve_licensed,
    load_table,
    validate_table,
)


class TestCeilings(unittest.TestCase):
    def test_irreplaceable_is_infinite(self):
        v, reason = ceiling_for({"rule_id": "r", "protected_asset": "corpus/conversations/",
                                 "restorability_class": CLASS_IRREPLACEABLE})
        self.assertTrue(math.isinf(v))
        self.assertIn("never licensed", reason)

    def test_git_tracked_is_bounded(self):
        v, _ = ceiling_for({"rule_id": "r", "protected_asset": "src/x.py",
                            "restorability_class": CLASS_GIT_TRACKED})
        self.assertTrue(math.isfinite(v))

    def test_unclassified_refuses_a_ceiling(self):
        v, reason = ceiling_for({"rule_id": "r", "restorability_class": CLASS_UNCLASSIFIED})
        self.assertIsNone(v)
        self.assertIn("no restorability class", reason)

    def test_explicit_override_wins(self):
        v, reason = ceiling_for({"rule_id": "r", "protected_asset": "a",
                                 "restorability_class": CLASS_REGENERABLE,
                                 "recovery_cost_usd": 12.5})
        self.assertEqual(v, 12.5)
        self.assertIn("DECLARED", reason)

    def test_bad_override_rejected(self):
        with self.assertRaises(ValueError):
            ceiling_for({"rule_id": "r", "protected_asset": "a",
                         "restorability_class": CLASS_GIT_TRACKED,
                         "recovery_cost_usd": -1})


class TestDissolveLicensing(unittest.TestCase):
    def test_irreplaceable_vetoes_regardless_of_r_i(self):
        # Including r_i = 0, where the naive arithmetic would be 0 * inf = nan.
        for r_i in (0.0, 0.001, 500.0):
            licensed, l_bound, reason = dissolve_licensed(r_i, 1.0, math.inf, 10.0)
            self.assertFalse(licensed)
            self.assertIsNone(l_bound)
            self.assertIn("irreplaceable", reason)

    def test_unclassified_is_refusal_not_denial(self):
        licensed, l_bound, reason = dissolve_licensed(10.0, 1.0, None, 5.0)
        self.assertFalse(licensed)
        self.assertIn("not the same as DISSOLVE being denied", reason)

    def test_bounded_ceiling_can_license(self):
        # Cheap-to-restore asset, expensive gate: dissolving is licensed.
        licensed, l_bound, _ = dissolve_licensed(r_i=100.0, c_i=1.0, v_bar_i=0.5, m_B=10.0)
        self.assertTrue(licensed)
        self.assertAlmostEqual(l_bound, 100.0 * 0.5 + 10.0)

    def test_valuable_boundary_is_not_dissolved(self):
        licensed, l_bound, _ = dissolve_licensed(r_i=100.0, c_i=1.0, v_bar_i=50.0, m_B=10.0)
        self.assertFalse(licensed)
        self.assertLess(l_bound, 0)

    def test_zero_fire_rate_carries_the_insurance_asymmetry_warning(self):
        licensed, l_bound, reason = dissolve_licensed(0.0, 1.0, 0.5, 10.0)
        self.assertEqual(l_bound, 10.0)
        self.assertIn("insurance-asymmetry", reason)
        self.assertIn("not a decision", reason)

    def test_nan_inputs_rejected(self):
        with self.assertRaises(ValueError):
            dissolve_licensed(float("nan"), 1.0, 0.5, 1.0)


class TestTableDiscipline(unittest.TestCase):
    def test_stub_is_unclassified_and_sorted(self):
        table = build_stub_table(["z-rule", "a-rule", "a-rule", " m-rule "])
        self.assertEqual([e["rule_id"] for e in table], ["a-rule", "m-rule", "z-rule"])
        self.assertTrue(all(e["restorability_class"] == CLASS_UNCLASSIFIED for e in table))

    def test_stub_table_fails_validation_loudly(self):
        # The anti-"vacuous pass" property: an unfilled table must NOT pass.
        ok, problems = validate_table(build_stub_table(["a", "b"]))
        self.assertFalse(ok)
        self.assertEqual(len(problems), 2)
        self.assertTrue(all("unclassified" in p for p in problems))

    def test_missing_rule_is_reported(self):
        table = [{"rule_id": "a", "protected_asset": "x",
                  "restorability_class": CLASS_GIT_TRACKED}]
        ok, problems = validate_table(table, required_rule_ids=["a", "b"])
        self.assertFalse(ok)
        self.assertIn("rule 'b' is in the gate but missing from the table", problems)

    def test_complete_table_passes(self):
        table = [{"rule_id": "a", "protected_asset": "x",
                  "restorability_class": CLASS_GIT_TRACKED},
                 {"rule_id": "b", "protected_asset": "corpus/conversations/",
                  "restorability_class": CLASS_IRREPLACEABLE}]
        ok, problems = validate_table(table, required_rule_ids=["a", "b"])
        self.assertTrue(ok, problems)

    def test_duplicate_rule_id_caught(self):
        table = [{"rule_id": "a", "protected_asset": "x", "restorability_class": CLASS_GIT_TRACKED},
                 {"rule_id": "a", "protected_asset": "y", "restorability_class": CLASS_GIT_TRACKED}]
        ok, problems = validate_table(table)
        self.assertFalse(ok)
        self.assertIn("duplicate rule_id 'a'", problems)

    def test_load_accepts_list_or_wrapped(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "a.json")
            p2 = os.path.join(tmp, "b.json")
            rows = build_stub_table(["a"])
            with open(p1, "w") as fh:
                fh.write(json.dumps(rows))
            with open(p2, "w") as fh:
                fh.write(json.dumps({"rules": rows}))
            self.assertEqual(load_table(p1), load_table(p2))
        with self.assertRaises(FileNotFoundError):
            load_table("/nonexistent/table.json")


class TestPromotionBar(unittest.TestCase):
    def test_bar_from_detector_contract(self):
        self.assertTrue(promotion_ready(50, 0, 0.01)[0])
        self.assertFalse(promotion_ready(49, 0, 0.01)[0])
        self.assertFalse(promotion_ready(50, 1, 0.01)[0])
        self.assertFalse(promotion_ready(50, 0, 0.05)[0])

    def test_unknown_inputs_do_not_pass(self):
        ok, reasons = promotion_ready(None, None, None)
        self.assertFalse(ok)
        self.assertEqual(len(reasons), 3)


class TestGate1Regression(unittest.TestCase):
    """Replays CRYSTALLIZATION_20260829.md §5's three-row disagreement.

    Prose verdict (08-27): DATA-INSUFFICIENT, earliest honest recheck
    2026-09-01, below the 50-eval bar. Ledger verdict (08-29): KEEP, on
    recency alone. The gate must restore the prose verdict.
    """

    GATE_1_RULES = ("copy-free-move", "single-hub", "ledger-orphan-block")

    def test_recent_firing_no_longer_flips_a_young_rule_to_keep(self):
        for rule_id in self.GATE_1_RULES:
            verdict, reason = guarded_verdict(
                VERDICT_KEEP,
                n_evals=4, n_missed=0, extra_rate=0.0,
                earliest_honest_recheck="2026-09-01",
                as_of="2026-08-29T00:00:00Z")
            self.assertEqual(verdict, VERDICT_DATA_INSUFFICIENT, rule_id)
            self.assertIn("2026-09-01", reason)
            self.assertIn("Recent firing alone does not license", reason)

    def test_version_filename_row_is_not_regressed(self):
        # The OTHER disagreement in §5 was explicitly "not a bug -- the loop
        # working as designed" (the rule genuinely fired again). Once its
        # evidence clears the bar, KEEP must survive even though its stated
        # recheck date (2026-09-10) has not arrived. A blunt date floor would
        # have broken this row while fixing the three above.
        verdict, reason = guarded_verdict(
            VERDICT_KEEP,
            n_evals=64, n_missed=0, extra_rate=0.01,
            earliest_honest_recheck="2026-09-10",
            as_of="2026-08-29T00:00:00Z")
        self.assertEqual(verdict, VERDICT_KEEP)
        self.assertIn("promotion bar met", reason)

    def test_strict_mode_makes_the_date_a_hard_floor(self):
        verdict, _ = guarded_verdict(
            VERDICT_KEEP, n_evals=64, n_missed=0, extra_rate=0.01,
            earliest_honest_recheck="2026-09-10", as_of="2026-08-29T00:00:00Z",
            strict_recheck_date=True)
        self.assertEqual(verdict, VERDICT_DATA_INSUFFICIENT)

    def test_human_override_is_never_gated(self):
        # m14-conductor-solo-read-edit: KEEP by human decision, relayed.
        verdict, reason = guarded_verdict(
            VERDICT_KEEP, n_evals=1, n_missed=0, extra_rate=0.0,
            human_override=True, override_citation="calculus.md:317")
        self.assertEqual(verdict, VERDICT_KEEP)
        self.assertIn("calculus.md:317", reason)

    def test_dissolve_candidacy_is_gated_symmetrically(self):
        verdict, _ = guarded_verdict(
            VERDICT_SPLIT_DISSOLVE_CANDIDATE, n_evals=4, n_missed=0, extra_rate=0.0)
        self.assertEqual(verdict, VERDICT_DATA_INSUFFICIENT)

    def test_gate_never_strengthens_a_verdict(self):
        verdict, reason = guarded_verdict(
            VERDICT_DATA_INSUFFICIENT, n_evals=500, n_missed=0, extra_rate=0.0)
        self.assertEqual(verdict, VERDICT_DATA_INSUFFICIENT)
        self.assertIn("asserts no sufficiency", reason)

    def test_mature_clean_rule_keeps_its_verdict(self):
        verdict, _ = guarded_verdict(VERDICT_KEEP, n_evals=120, n_missed=0, extra_rate=0.02)
        self.assertEqual(verdict, VERDICT_KEEP)


if __name__ == "__main__":
    unittest.main()
