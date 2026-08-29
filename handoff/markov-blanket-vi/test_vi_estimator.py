"""Tests for vi_estimator and detector_fire_log. Stdlib unittest, no deps.

Run:  python3 -m unittest discover -s handoff/markov-blanket-vi -v
"""

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from detector_fire_log import (
    KIND_FIRE,
    KIND_REMEDIATION,
    read_history,
    record_fire,
    record_remediation,
)
from vi_estimator import (
    STATUS_HELD_BY_POLICY,
    STATUS_INSUFFICIENT_N,
    STATUS_MEASURED_ZERO,
    STATUS_POSITIVE_NEEDS_INCIDENT_COST,
    ViEstimate,
    estimate_v_i_detector,
    vi_row_fields,
    zero_success_upper_bound,
)

BASE = datetime(2026, 8, 1, 12, 0, 0, tzinfo=timezone.utc)


def ts(days=0, hours=0):
    return (BASE + timedelta(days=days, hours=hours)).isoformat(timespec="seconds")


def fire(day, metric=10.0, detector="index-drift"):
    return {"ts": ts(day), "detector": detector, "metric": metric,
            "fired": True, "kind": KIND_FIRE}


def reading(day, metric, detector="index-drift"):
    return {"ts": ts(day), "detector": detector, "metric": metric,
            "fired": False, "kind": KIND_FIRE}


def remediation(day, run_id="r1", detector="index-drift"):
    return {"ts": ts(day), "detector": detector, "metric": None,
            "fired": False, "kind": KIND_REMEDIATION, "run_id": run_id}


class TestUpperBound(unittest.TestCase):
    def test_closed_form_matches_rule_of_three(self):
        # 0 successes in n trials: p_upper = 1 - alpha**(1/n), approx 3/n.
        for n, expected in ((10, 0.2588656), (30, 0.0950339), (50, 0.0581551)):
            self.assertAlmostEqual(zero_success_upper_bound(n), expected, places=7)

    def test_degenerate_inputs(self):
        self.assertIsNone(zero_success_upper_bound(0))
        self.assertIsNone(zero_success_upper_bound(-5))
        with self.assertRaises(ValueError):
            zero_success_upper_bound(10, alpha=0.0)


class TestMeasuredZero(unittest.TestCase):
    def test_many_fires_no_remediation_is_measured_zero(self):
        history = [fire(d) for d in range(12)]
        est = estimate_v_i_detector(history, window_days=7, detector="index-drift",
                                    as_of=ts(60), min_fires=10)
        self.assertEqual(est.status, STATUS_MEASURED_ZERO)
        self.assertEqual(est.n_fires, 12)
        self.assertEqual(est.n_acts, 0)
        self.assertEqual(est.p_act_given_fire, 0.0)
        self.assertTrue(est.licenses_dissolve)
        self.assertAlmostEqual(est.p_upper_bound_95, 0.2209222, places=7)

    def test_design_specified_triple_unpacks(self):
        # The design named a 3-tuple return; that contract must still hold.
        history = [fire(d) for d in range(12)]
        p, n, status = estimate_v_i_detector(history, window_days=7,
                                             detector="index-drift",
                                             as_of=ts(60), min_fires=10)
        self.assertEqual((p, n, status), (0.0, 12, STATUS_MEASURED_ZERO))


class TestInsufficientN(unittest.TestCase):
    def test_too_few_fires_is_not_measured_zero(self):
        history = [fire(d) for d in range(3)]
        est = estimate_v_i_detector(history, window_days=7, detector="index-drift",
                                    as_of=ts(60), min_fires=10)
        self.assertEqual(est.status, STATUS_INSUFFICIENT_N)
        self.assertFalse(est.licenses_dissolve)
        # Same number as measured-zero, opposite meaning. This is the whole
        # reason the status field exists.
        self.assertEqual(est.p_act_given_fire, 0.0)

    def test_empty_history_licenses_nothing(self):
        est = estimate_v_i_detector([], window_days=7, detector="index-drift",
                                    as_of=ts(60))
        self.assertEqual(est.status, STATUS_INSUFFICIENT_N)
        self.assertEqual(est.n_fires, 0)
        self.assertFalse(est.licenses_dissolve)
        self.assertIsNone(est.p_upper_bound_95)


class TestWindowOpenExclusion(unittest.TestCase):
    def test_open_window_fires_excluded_from_both_sides(self):
        # 12 fires, but as_of is only 2 days after the last one and W=7,
        # so several windows have not closed.
        history = [fire(d) for d in range(12)]
        est = estimate_v_i_detector(history, window_days=7, detector="index-drift",
                                    as_of=ts(13), min_fires=1)
        # Fires on days 0..6 have closed windows by day 13; 7..11 have not.
        self.assertEqual(est.n_fires, 7)
        self.assertEqual(est.n_fires_window_open, 5)

    def test_open_windows_cannot_manufacture_a_measured_zero(self):
        # All 12 windows still open -> must NOT report measured-zero, because
        # the evidence has not finished arriving. Wrong in the safe direction.
        history = [fire(d) for d in range(12)]
        est = estimate_v_i_detector(history, window_days=30, detector="index-drift",
                                    as_of=ts(12), min_fires=10)
        self.assertEqual(est.status, STATUS_INSUFFICIENT_N)
        self.assertEqual(est.n_fires, 0)
        self.assertEqual(est.n_fires_window_open, 12)
        self.assertFalse(est.licenses_dissolve)


class TestRemediationGuard(unittest.TestCase):
    def test_drop_without_logged_remediation_is_not_an_act(self):
        # The design's falsifier guard: a metric drop alone can happen for an
        # unrelated reason, so it must coincide with a logged remediation.
        history = [fire(0, metric=10.0), reading(1, 2.0)] + [fire(d) for d in range(2, 14)]
        est = estimate_v_i_detector(history, window_days=7, detector="index-drift",
                                    as_of=ts(60), min_fires=10)
        self.assertEqual(est.n_acts, 0)
        self.assertEqual(est.status, STATUS_MEASURED_ZERO)

    def test_drop_with_logged_remediation_is_an_act(self):
        history = [fire(0, metric=10.0), remediation(1), reading(2, 2.0)]
        history += [fire(d) for d in range(3, 14)]
        est = estimate_v_i_detector(history, window_days=7, detector="index-drift",
                                    as_of=ts(60), min_fires=10)
        self.assertGreaterEqual(est.n_acts, 1)
        self.assertEqual(est.status, STATUS_POSITIVE_NEEDS_INCIDENT_COST)
        self.assertFalse(est.licenses_dissolve)
        self.assertGreater(est.p_act_given_fire, 0.0)

    def test_guard_can_be_disabled_explicitly(self):
        history = [fire(0, metric=10.0), reading(1, 2.0)] + [fire(d) for d in range(2, 14)]
        est = estimate_v_i_detector(history, window_days=7, detector="index-drift",
                                    as_of=ts(60), min_fires=10,
                                    require_remediation=False)
        self.assertGreaterEqual(est.n_acts, 1)

    def test_remediation_outside_window_does_not_count(self):
        history = [fire(0, metric=10.0), remediation(20), reading(21, 2.0)]
        history += [fire(d) for d in range(1, 13)]
        est = estimate_v_i_detector(history, window_days=7, detector="index-drift",
                                    as_of=ts(60), min_fires=10)
        self.assertEqual(est.n_acts, 0)


class TestHeldByPolicy(unittest.TestCase):
    def test_hold_short_circuits_and_licenses_dissolve(self):
        # "a detector held by policy decision has P(act|fire)=0 by declaration"
        history = [fire(0, metric=10.0), remediation(1), reading(2, 1.0)]
        est = estimate_v_i_detector(history, window_days=7, detector="index-drift",
                                    as_of=ts(60), held_by_policy=True,
                                    hold_reason="RAG/embed department on hold")
        self.assertEqual(est.status, STATUS_HELD_BY_POLICY)
        self.assertEqual(est.p_act_given_fire, 0.0)
        self.assertTrue(est.licenses_dissolve)
        self.assertIn("RAG/embed department on hold", est.note)

    def test_hold_is_labelled_declared_not_measured(self):
        est = estimate_v_i_detector([], window_days=7, detector="d",
                                    as_of=ts(1), held_by_policy=True)
        self.assertEqual(vi_row_fields(est)["v_i_honesty"], "[DECLARED]")


class TestNeverFabricatesADollarValue(unittest.TestCase):
    def test_no_status_emits_a_dollar_v_i(self):
        cases = [
            ([fire(d) for d in range(12)], {"min_fires": 10}),
            ([fire(d) for d in range(2)], {"min_fires": 10}),
            ([fire(0, 10.0), remediation(1), reading(2, 1.0)] + [fire(d) for d in range(3, 14)],
             {"min_fires": 10}),
            ([], {"held_by_policy": True}),
        ]
        for history, kwargs in cases:
            est = estimate_v_i_detector(history, window_days=7,
                                        detector="index-drift", as_of=ts(60), **kwargs)
            fields = vi_row_fields(est)
            self.assertIn(est.status, ("measured-zero", "insufficient-n",
                                       "positive-needs-incident-cost", "held-by-policy"))
            for key in fields:
                self.assertNotIn("usd", key.lower())
                self.assertNotIn("dollar", key.lower())

    def test_detector_isolation(self):
        history = [fire(d, detector="index-drift") for d in range(12)]
        history += [fire(d, detector="fsys-delta") for d in range(3)]
        est = estimate_v_i_detector(history, window_days=7, detector="fsys-delta",
                                    as_of=ts(60), min_fires=10)
        self.assertEqual(est.n_fires, 3)
        self.assertEqual(est.status, STATUS_INSUFFICIENT_N)


class TestValidation(unittest.TestCase):
    def test_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            estimate_v_i_detector([], window_days=0, detector="d", as_of=ts(1))
        with self.assertRaises(ValueError):
            estimate_v_i_detector([], window_days=7, detector="", as_of=ts(1))
        with self.assertRaises(ValueError):
            estimate_v_i_detector([], window_days=7, detector="d", as_of="not-a-time")
        with self.assertRaises(ValueError):
            estimate_v_i_detector([], window_days=7, detector="d", as_of=ts(1), min_fires=0)

    def test_malformed_rows_are_skipped_not_fatal(self):
        history = [fire(d) for d in range(12)]
        history += [{"detector": "index-drift"}, {"ts": "garbage", "detector": "index-drift"},
                    "not-a-dict", None]
        est = estimate_v_i_detector(history, window_days=7, detector="index-drift",
                                    as_of=ts(60), min_fires=10)
        self.assertEqual(est.n_fires, 12)


class TestFireLogRoundTrip(unittest.TestCase):
    def test_written_rows_feed_the_estimator(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "nested", ".detector-fire-history.jsonl")
            for day in range(12):
                record_fire(path, "index-drift", 10.0, True, ts=ts(day))
            rows = read_history(path)
            self.assertEqual(len(rows), 12)
            # The schema the design named must be a subset of what we write.
            for row in rows:
                self.assertTrue({"ts", "detector", "metric", "fired"} <= set(row))
            est = estimate_v_i_detector(rows, window_days=7, detector="index-drift",
                                        as_of=ts(60), min_fires=10)
            self.assertEqual(est.status, STATUS_MEASURED_ZERO)

    def test_missing_file_reads_empty_not_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(read_history(os.path.join(tmp, "absent.jsonl")), [])

    def test_remediation_row_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.jsonl")
            record_fire(path, "index-drift", 10.0, True, ts=ts(0))
            record_remediation(path, "index-drift", "run-42", ts=ts(1))
            record_fire(path, "index-drift", 1.0, False, ts=ts(2))
            rows = read_history(path)
            self.assertEqual([r["kind"] for r in rows], ["fire", "remediation", "fire"])
            self.assertEqual(rows[1]["run_id"], "run-42")

    def test_rejects_bad_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.jsonl")
            with self.assertRaises(ValueError):
                record_fire(path, "", 1.0, True)
            with self.assertRaises(ValueError):
                record_fire(path, "d", True, True)  # bool is not a metric
            with self.assertRaises(ValueError):
                record_remediation(path, "d", "")


if __name__ == "__main__":
    unittest.main()
