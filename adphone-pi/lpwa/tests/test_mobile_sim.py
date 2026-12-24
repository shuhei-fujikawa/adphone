# -*- coding: utf-8 -*-
"""移動の再現、実 Gateway の到達経路、集計で使う分母の検査。"""
from __future__ import annotations

import contextlib
import csv
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from analysis.mobile import analyze, runs
from sim.mobile import fingerprint, main, trial
from sim.mobility import (CASES, CHECKINS, CONTACTS, CROSSINGS, DRAIN, HOURLY, LOAD, LOAD_HOURS, OVERLAP,
                          RADIO, RADIO_PAIRS, SHIFT, STANDARD, layout, radio_for, submissions)


class PlanTest(unittest.TestCase):
    def test_schedules_and_speed(self):
        self.assertEqual(set(CASES), set(STANDARD) | CONTACTS.keys() | CHECKINS.keys()
                         | HOURLY.keys() | set(LOAD) | RADIO.keys() | set(OVERLAP))
        for name, case in CASES.items():
            with self.subTest(name=name):
                site = layout(case, 8)
                posts = submissions(case, 8)
                self.assertEqual(posts, sorted(posts, key=lambda p: p.t))
                self.assertEqual(len({(p.src, p.seq) for p in posts}), len(posts))
                self.assertTrue(all(p.src != p.target and p.src in site.positions
                                    and p.target in site.positions and p.src != site.stop for p in posts))
                n = case.rounds * {"junction": 3, "star": 4}.get(case.layout, 1)
                self.assertEqual(sum(bool(p.seq) for p in posts), n)
                for addr, points in site.tracks.items():
                    self.assertEqual(points[0], (0, *site.positions[addr]))
                    for a, b in zip(points, points[1:]):
                        self.assertGreater(b[0], a[0])
                        speed = math.dist(a[1:], b[1:]) / (b[0] - a[0])
                        self.assertLessEqual(speed, 1.6 * case.speed + 1e-8)
                    if case.layout == "walk":
                        self.assertGreaterEqual(points[-1][0], posts[-1].t + DRAIN)

    def test_post_schedule_independent_of_links_and_radio(self):
        def plan(name):
            case = CASES[name]
            return fingerprint(layout(case, 8), submissions(case, 8))

        for name in ("walk_70", "walk_140", "walk_dedup", "walk_short", "walk_cold"):
            self.assertEqual(plan(name), plan("walk"))
        self.assertNotEqual(plan("walk_fast"), plan("walk"))
        a, b = (submissions(CASES[k], 2) for k in ("simultaneous", "staggered"))
        self.assertEqual(len(a), len(b))
        for left, right in zip(a, b):
            self.assertEqual((left.src, left.seq), (right.src, right.seq))
            self.assertEqual(right.t - left.t, (right.src - 1) * 15 if left.seq else 0)

    def test_sf7_changes_airtime_and_sensitivity_with_same_environment(self):
        for name in RADIO_PAIRS:
            a, b = CASES["sf7_" + name], CASES["sf9_" + name]
            self.assertEqual(layout(a, 7), layout(b, 7))
            self.assertEqual(submissions(a, 7), submissions(b, 7))
            ra, rb = radio_for(a), radio_for(b)
            self.assertEqual((ra.sf, rb.sf), (7, 9))
            self.assertAlmostEqual(ra.pl0_db, rb.pl0_db)
            self.assertLess(ra.nominal_range_m(0), rb.nominal_range_m(0))
            self.assertAlmostEqual(ra.nominal_range_m(0), a.radius)
        self.assertAlmostEqual(radio_for(CASES["sf7_walk_matched"]).nominal_range_m(0), 100.0)

    def test_shifts_keep_the_schedule_and_speed_across_three_changes(self):
        for name, (base, shift) in SHIFT.items():
            self.assertEqual(submissions(CASES[name], 1), submissions(CASES[base], 1))
            tracks = layout(CASES[name], 1).tracks
            for i, cross in enumerate(CROSSINGS):
                deltas = []
                for path in tracks.values():
                    start, stop = path[2*i + 1:2*i + 3]
                    self.assertEqual(stop[0] - start[0], 120)
                    delta = (start[0] + stop[0]) / 2 - cross
                    self.assertEqual(delta, shift if start[2] == 0 else -shift)
                    deltas.append(delta)
                self.assertEqual(sorted(deltas), [-shift, shift])

    def test_hourly_same_walk_each_period(self):
        base = layout(CASES["hour_30"], 7)
        for case in (*HOURLY.values(), *LOAD_HOURS.values()):
            self.assertEqual(layout(case, 7), base)
            posts = submissions(case, 7)
            self.assertEqual(posts[-1].t - posts[0].t + case.interval, 3600)


class TrialTest(unittest.TestCase):
    def test_only_relay_on_a_star_is_not_silenced(self):
        before, base = trial("star", "mobile", 2)
        after, paced = trial("star", "paced", 2)
        self.assertEqual(paced["paced_relays"], 0)
        self.assertEqual(base["tx"], paced["tx"])
        self.assertEqual([r["arrival_s"] for r in before], [r["arrival_s"] for r in after])

    def test_received_paths_follow_walking_relays(self):
        trace = []
        rows, stats = trial("swap", "mobile", 9, trace)
        self.assertEqual((rows, stats), trial("swap", "mobile", 9))
        self.assertTrue(trace)
        self.assertEqual([r["arrival_path"] for r in rows[:2]], ["1-2-5", "1-3-5"])
        self.assertEqual([r["sent_s"] - r["marker_s"] for r in rows if r["phase"] == "switch"],
                         [15, 15, 15])
        self.assertTrue(all(r["delivered_hops"] == 2 for r in rows[:2]))

    def test_incomplete_path_and_expiration(self):
        rows, stats = trial("meet_call", "carry", 9)
        self.assertGreater(stats["carried"], 0)
        self.assertTrue(all(not r["d60"] and r["d600"] and r["arrival_path"] == "1-2-5"
                            and r["arrival_kind"] == "carry" and r["start_hops"] == "" for r in rows))
        for name, method in (("meet_call", "mobile"), ("meet_long", "carry"),
                             ("meet_late", "carry"), ("meet_unicast", "carry")):
            control, stats = trial(name, method, 9)
            self.assertEqual(len(control), 5)
            self.assertTrue(all(not r["d600"] and not r["arrival_kind"] for r in control))
            self.assertEqual(stats["carried"], 0)


class AnalysisTest(unittest.TestCase):
    def test_complete_manifest_and_pairs_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, out = Path(tmp) / "raw", Path(tmp) / "summary"
            argv = ["sim.mobile", "--out", str(folder), "--start", "3", "--seeds", "2",
                    "--cases", "separate", "meet_call", "--policies", "mobile", "carry"]
            with patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
                main()
            self.assertEqual(analyze(folder, out), (40, 8))
            with (out / "summary.csv").open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual([r["n"] for r in rows], ["10"] * 4)
            self.assertEqual([int(r["d60_count"]) for r in rows], [0] * 4)
            self.assertEqual(float(rows[0]["wait60_s"]), 60)
            self.assertFalse(rows[0]["p50_s"])
            self.assertEqual(rows[-1]["reference"], "mobile")
            self.assertEqual(rows[-1]["d600_pct"], rows[-1]["d600_delta_pp"])
            spec = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(list(runs(folder, spec))), 8)
            with self.assertRaises(ValueError):
                list(runs(folder, dict(spec, first_seed=4)))
            for file, field, bad in [("trials", "plan", "bad"), ("messages", "d60", "1"),
                                     ("messages", "src", "8"), ("messages", "covered60", "99")]:
                path = folder / (file + ".csv")
                old = path.read_text(encoding="utf-8")
                lines = old.splitlines()
                columns = lines[1].split(",")
                columns[lines[0].split(",").index(field)] = bad
                path.write_text("\n".join([lines[0], ",".join(columns), *lines[2:]]), encoding="utf-8")
                with self.assertRaises(ValueError):
                    list(runs(folder, spec))
                path.write_text(old, encoding="utf-8")
            for tail in ([], [lines[-1]] * 2):
                path.write_text("\n".join(lines[:-1] + tail), encoding="utf-8")
                with self.assertRaises(ValueError):
                    list(runs(folder, spec))


if __name__ == "__main__":
    unittest.main()
