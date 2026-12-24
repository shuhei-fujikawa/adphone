"""Exercise the E0/E4 worksheet with synthetic data. No radios or services."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from sim import field_calibration as e0
from sim import link_check as e4
from sim.radio import RadioParams
from sim.scenarios import SCENARIOS


class LinkSheetTest(unittest.TestCase):
    def setUp(self):
        self.rows = list(e0.example())

    def test_exact_free_model_including_losses(self):
        for row in self.rows:
            row["received"] = int(row["seq"] <= 195)
            row["rssi_dbm"] = (13 - 32 - 30*math.log10(row["distance_m"])) if row["received"] else ""
        base, fitted, meta = e0.fit(self.rows[::-1], strong_m=35)
        self.assertEqual(base, RadioParams())
        self.assertAlmostEqual(fitted.pl0_db, 32)
        self.assertAlmostEqual(fitted.path_loss_exponent, 3)
        self.assertAlmostEqual(fitted.shadowing_sigma_db, 0)
        self.assertAlmostEqual(fitted.fading_sigma_db, 0)
        self.assertAlmostEqual(fitted.packet_error_rate, .025)
        self.assertEqual(meta["strong_received"], 780)
        self.assertEqual(meta["observations"], 2400)

    def test_censored_link_stays_in_denominator(self):
        for row in self.rows:
            if row["distance_m"] == 400:
                row.update(received=0, rssi_dbm="")
        _, _, meta = e0.fit(self.rows, strong_m=35)
        self.assertEqual(meta["link_means"], 10)
        self.assertEqual(meta["by_day"][-1]["prr"], 0.)
        self.assertIsNone(meta["by_day"][-1]["mean_rssi"])
        self.assertEqual(meta["observations"], 2400)
        with self.assertRaises(ValueError):
            e0.fit(self.rows, strong_m=400)

    def test_one_source_complete_paired_runs_only(self):
        for data in (self.rows[:-1], self.rows[:-1]+self.rows[:1], self.rows[200:],
                     [r for r in self.rows if r["distance_m"] in (10, 35, 90)]):
            with self.assertRaises(ValueError):
                e0.fit(data, strong_m=35)
        for bad in (dict(rssi_dbm="NaN", received=1), dict(seq=4.5), dict(sf=8),
                    dict(received=0, rssi_dbm=-100), dict(received=1, rssi_dbm=""),
                    dict(day=0), dict(tx_dbm=7), dict(bw_hz=250000), dict(distance_m=math.inf),
                    dict(source="measured"), dict(frame_bytes=88), dict(unexpected="hi")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                e0.fit([dict(self.rows[0], **bad)]+self.rows[1:], strong_m=35)

    def test_example_is_not_a_measurement(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sheet = folder/"observations.csv"
            e4._save(sheet, self.rows)
            with self.assertRaises(ValueError):
                e4.run(folder/"out", 1, 300, worksheet=sheet, strong=35)
            with self.assertRaises(ValueError):
                e4.run(folder/"out", 1, 300, trials=sheet)
            with self.assertRaises(ValueError):
                e4.run(folder/"out", 1, 600)
            self.assertFalse((folder/"out").exists())


class FixedStudyTest(unittest.TestCase):
    def test_geometry_kept_in_metres_without_modifying_stock_scenarios(self):
        for name in ("line3", "diamond4"):
            old = SCENARIOS[name]
            case = e4.fixed({"scenario": name}, 300)
            a = case.build(RadioParams(), None)
            self.assertEqual(a, case.build(e0.example_model(), None))
            for src, dest in case.links:
                self.assertAlmostEqual(math.dist(a[src], a[dest]), 300)
            self.assertTrue(case.fixed_shadowing)
            self.assertFalse(old.fixed_shadowing)
            self.assertNotEqual(old.build(RadioParams(), None), old.build(e0.example_model(), None))

    def test_existing_event_log_loads(self):
        for name in e4.CONDITIONS:
            with TemporaryDirectory() as tmp:
                trial = e4.replay(name, 201, e0.example_model(), 300, "synthetic_reference", log=tmp)
                self.assertEqual(trial["posts"], 20)
                self.assertLessEqual(trial["delivered"], 20)

    def test_observation_validation(self):
        row = dict(zip(e4.TRIAL_FIELDS, ("measured", e4.CONDITIONS[0], "1", "300", "7",
                                         "125000", "13", "20", "0", "130", ""), strict=True))
        item = e4.observed([row], RadioParams(), 300)[0]
        self.assertEqual(item["delivered"], 0)
        self.assertIsNone(item["median_s"])
        with self.assertRaises(ValueError):
            e4.observed([row, row], RadioParams(), 300)
        for bad in (dict(source="base"), dict(posts=19), dict(spacing_m=299), dict(sf=9),
                    dict(median_s=1), dict(delivered=2), dict(condition="other"),
                    dict(delivered=21, median_s=.5), dict(all_tx=-1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                e4.observed([dict(row, **bad)], RadioParams(), 300)

    def test_do_not_count_missing_latency_or_invent_interval(self):
        def entry(source, index, rx):
            return dict(source=source, condition=e4.CONDITIONS[0], trial=index, delivered=rx,
                        all_tx=90, median_s=.7 if rx else None)
        data = [entry("base", 1, 10), entry("base", 2, 0), entry("synthetic_reference", 4, 0)]
        result = e4.compare(data)[0]
        self.assertEqual(result["pdr"], .25)
        self.assertEqual(result["median_runs"], 1)
        self.assertEqual(result["median_s"], .7)
        self.assertIsNone(result["reference_median_s"])
        self.assertIsNone(result["pdr_inside"])
        self.assertIsNone(result["median_s_inside"])
        with self.assertRaises(ValueError):
            e4.compare(data+[entry("measured", 3, 10)])

    def test_nonoverwriting_export_no_reference(self):
        # Only use virtual CSVs in a private temporary directory.
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sheet = folder/"observations.csv"
            e4._save(sheet, [dict(r, source="measured") for r in e0.example()])
            out = folder/"output"
            e4.run(out, 1, 300, worksheet=sheet, strong=35)
            with (out/"link_summary.csv").open(encoding="utf8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 8)
            self.assertTrue(all(x["reference"] == "none" and x["pdr_inside"] == "" for x in rows))
            with self.assertRaises(FileExistsError):
                e4.run(out, 1, 300, worksheet=sheet, strong=35)


if __name__ == "__main__":
    unittest.main()
