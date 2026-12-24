# -*- coding: utf-8 -*-
"""固定した本部での評価と、試行・配置の再現性。"""
from __future__ import annotations

import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analysis.field_routing import analyze, groups, margin_comparisons, paired_interval  # noqa: E402
from sim.field_routing import (CASES, HQ, MARGIN_CASES, POLICIES, START, layout, main,  # noqa: E402
                               policies_for, submissions, trial)
from sim.radio import RadioParams  # noqa: E402


class FieldRoutingTest(unittest.TestCase):
    def test_conditions_and_denominators(self):
        for case in CASES.values():
            with self.subTest(case=case.name):
                pos, mask = layout(case, RadioParams(sf=9))
                self.assertIn(HQ, pos)
                self.assertNotIn(HQ, case.sources)
                self.assertTrue(set(case.sources) <= set(pos))
                names = policies_for(case)
                self.assertEqual(names[0], "base")
                self.assertEqual(len(names), len(set(names)))
                for name in names:
                    policy = POLICIES[name]
                    self.assertTrue(set(policy.fixed_relays) <= set(pos))
                    if policy.retry_offsets:
                        self.assertEqual(len(policy.retry_offsets), len(case.sources))
                schedule = list(submissions(case, 1))
                self.assertEqual(len(schedule), (case.rounds + 1) * len(case.sources))
                self.assertEqual(len({(src, seq) for _, src, seq, _ in schedule}), len(schedule))

    def test_partition_does_not_change_denominator_or_equate_signal_to_delivery(self):
        rows, totals = trial(CASES["partition"], "slots", 1)
        self.assertEqual(totals["n"], 5)
        self.assertTrue(all(r["targets"] == 4 and not r["d600"] for r in rows))
        self.assertTrue(any(r["s60"] for r in rows))

    def test_restart_and_parallel_arrivals(self):
        rows, totals = trial(CASES["dual_sync_loss"], "dual_assigned", 4)
        self.assertEqual(len(rows), 15)
        self.assertEqual(sum(r["outage"] for r in rows), 9)
        self.assertTrue(all(r["batch60"] == r["d60"] for r in rows))
        self.assertTrue(all(r["d60"] <= r["d120"] <= r["d600"] for r in rows))
        self.assertGreater(totals["airtime_s"], 0)
        self.assertGreaterEqual(totals["max3600_s"], totals["max60_s"])

    def test_duplicate_filter_keeps_experiment_ids(self):
        rows, totals = trial(CASES["mixed"], "dedup", 5)
        self.assertEqual({r["mode"] for r in rows}, {"unicast", "group"})
        self.assertEqual(sum(r["extra_inbox"] for r in rows), 0)
        self.assertTrue(all(r["network_tx"] > 0 and r["batch60"] <= r["d60"] for r in rows))

    def test_reproducible_with_jitter(self):
        self.assertEqual(trial(CASES["near_sync"], "hub_slots_offset", 6),
                         trial(CASES["near_sync"], "hub_slots_offset", 6))

    def test_intermediate_restart_advances_one_then_hears_headquarters(self):
        before, _ = trial(CASES["relay_return"], "feedback", 6)
        early, _ = trial(CASES["relay_return"], "via_relay", 6)
        self.assertGreater(sum(r["by_restart120"] for r in early),
                           sum(r["by_restart120"] for r in before))

    def test_unrelated_restart_does_not_resend(self):
        before, _ = trial(CASES["unrelated_return"], "feedback", 6)
        early, _ = trial(CASES["unrelated_return"], "via_relay", 6)
        for rows in (before, early):
            for row in rows:
                row.pop("policy")
        self.assertEqual(before, early)

    def test_paired_analysis_checks_denominator_and_truncation(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "results"
            with patch.object(sys, "argv", ["sim.field_routing", "--out", str(out), "--cases",
                                             "line", "--policies", "base", "slots", "--seeds", "2",
                                             "--start", "12"]):
                main()
            self.assertEqual(analyze(out, out), (4, 20))
            with (out / "summary.csv").open(encoding="utf-8", newline="") as f:
                base, slots = list(csv.DictReader(f))
            self.assertEqual(base["n"], "10")
            self.assertAlmostEqual(float(slots["d60_delta_pp"]),
                                   float(slots["d60_pct"]) - float(base["d60_pct"]))
            path = out / "messages.csv"
            path.write_text("".join(path.read_text(encoding="utf-8").splitlines(True)[:-1]),
                            encoding="utf-8")
            with self.assertRaises(ValueError):
                analyze(out, out)

    def test_paired_intervals(self):
        self.assertEqual(paired_interval([0.5, 0.5]), (50, 50, 50))
        self.assertEqual(paired_interval([-1, 1]), (0, -100, 100))
        self.assertEqual(paired_interval([0.25]), (25, "", ""))
        self.assertEqual(paired_interval([-0.3, 0.2, 0.4]), paired_interval([-0.3, 0.2, 0.4]))

    def test_hourly_intervals_use_timestamp_and_exclude_warmup(self):
        case = CASES["hour45"]
        rows = [dict(case=case.name, mode="mixed", outage=0, sent_s=at)
                for at, src, seq, dest in submissions(case, 1) if seq]
        parts = dict(groups(rows))
        self.assertEqual(len(parts["all"]), 240)
        self.assertEqual(len(parts["minute_50_60"]), 40)
        self.assertEqual(sum(len(g) for k, g in parts.items() if k.startswith("minute_")), 240)

    def test_outage_splits_hour_even_with_per_report_jitter(self):
        case = CASES["hour_weak_4"]
        rows, _ = trial(case, "dual_assigned", 3)
        chunks = dict(groups(rows, START))
        self.assertEqual([len(chunks[k]) for k in ("before", "during", "after")], [60, 120, 60])
        self.assertEqual([len(g) for k, g in chunks.items() if k.startswith("minute_")], [40] * 6)
        self.assertTrue(all(START + 900 <= r["sent_s"] < START + 2700 for r in chunks["during"]))
        self.assertTrue(all(r["by_restart120"] == "" for r in chunks["before"] + chunks["after"]))
        self.assertTrue(all(r["by_restart120"] in (0, 1) for r in chunks["during"]))

    def test_margin_comparison_only_varies_distance_or_timing(self):
        self.assertEqual(len(MARGIN_CASES), 10)
        for hub in (4, 6):
            weak, closer, slower = (CASES[f"hour_{kind}_{hub}"] for kind in ("weak", "closer", "slower"))
            self.assertEqual(list(submissions(weak, 2)), list(submissions(closer, 2)))
            self.assertEqual(sum(1 for *_, seq, dest in submissions(slower, 2) if seq), 180)
            for case in (weak, closer, slower):
                self.assertEqual((case.stop, case.shadowing_db, case.packet_error_rate), (hub, 4, 0.05))
            self.assertGreater(closer.margin_db, weak.margin_db)
            self.assertEqual(weak.margin_db, slower.margin_db)
            p0, mask = layout(weak, RadioParams(sf=9))
            p1, other = layout(closer, RadioParams(sf=9))
            self.assertEqual(mask, other)
            self.assertGreater(p0[5][0], p1[5][0])

    def test_margin_comparison_matches_seed_and_missing_runs_are_rejected(self):
        key = ("hour_slower_4", "dual_assigned", "during")
        rates = {("hour_weak_4", "dual_assigned", "during"): {1: 0.25, 2: 0.75},
                 key: {2: 1.0, 1: 0.5}}
        before, after = list(margin_comparisons(rates))
        self.assertEqual(before["d60_p10_pct"], 25)
        self.assertEqual(after["reference_case"], "hour_weak_4")
        self.assertEqual((after["delta_pp"], after["lo_pp"], after["hi_pp"]), (25, 25, 25))
        rates[key].pop(1)
        with self.assertRaises(ValueError):
            list(margin_comparisons(rates))


if __name__ == "__main__":
    unittest.main()
