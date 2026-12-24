# -*- coding: utf-8 -*-
"""比較可能な生データだけで集計し、別の試行の送信履歴を混ぜない。"""
import base64
import csv
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analysis.municipal import analyze, runs, counts, time_windows, choice_summary, notice_summary, by_station
from analysis.municipal_view import pulse_strings
from sim.municipal import manifest, trial
from sim.municipal_replay import replay


def _write(path, data):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=data[0].keys())
        writer.writeheader()
        writer.writerows(data)


class MunicipalResultsTest(unittest.TestCase):
    def test_choice_comparison_keeps_roaming_and_district_groups_separate(self):
        def data(changed):
            return [dict(src=str(src), home="985", target="986" if changed and src == 5 else "985",
                         hint="986" if src == 5 else "", d15="0", d60=str(int(changed or src != 5)),
                         s60="0", d600="1", return120="", extra_inbox="0", signal_s="")
                    for src in (1, 2, 3, 4, 5)]
        groups = {key: {"district7": {1: ({"plan": "same"}, data(use))}}
                  for key, use in (("city_notice", False), ("city_choice", True))}
        summary = choice_summary(groups)
        self.assertEqual([g["changes"] for g in summary], [1, 0, 1])
        self.assertEqual([g["d60_pp"] for g in summary], [20, 0, 100])
        groups.update(city_all_notice=groups["city_notice"], city_all_choice=groups["city_choice"],
                      city_all={"municipal": groups["city_notice"]["district7"]})
        self.assertEqual([r["choice_case"] for r in choice_summary(groups) if r["movement"]=="all"],
                         ["city_choice", "city_all_choice"])
        self.assertEqual([r["d60_pp"] for r in notice_summary(groups)], [0, 0, 0])
        stations = by_station("city_all_choice", "district7", groups["city_all_choice"]["district7"])
        self.assertEqual([(r["station"], r["changes"], r["n"]) for r in stations], [(985, 0, 4), (986, 1, 1)])
        groups["city_notice"]["district7"][1][0]["plan"] = "different"
        with self.assertRaises(ValueError):
            choice_summary(groups)

    def test_late_replies_and_time_windows_use_the_submission_clock(self):
        rows = [dict(sent_s=str(at), d15="1", d60="1", s60="0", d600="1",
                     signal_s=reply, return120="", extra_inbox="0")
                for at, reply in [(180., "600"), (299.9, "600.1"), (300., ""), (301., "100")]]
        totals = counts(rows)
        self.assertEqual((totals["s600"], totals["no_ack600"], totals["s600_pct"]), (2, 2, 50))
        grouped = time_windows("area9", "municipal", {0: ({}, rows)})
        self.assertEqual([(g["start_s"], g["n"], g["s600"]) for g in grouped], [(0, 2, 1), (120, 2, 1)])

    @classmethod
    def setUpClass(cls):
        cls.modes = ["mobile", "municipal"]
        cls.raw = [trial(("area9", m, 41003)) for m in cls.modes]
        cls.record = replay(("area9", "municipal", 41003))

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.folder = Path(d.name)
        self.out = self.folder / "review"
        self.events = self.folder / "replay.jsonl"
        self.events.write_text(json.dumps(self.record) + "\n", encoding="utf-8")
        self.spec = manifest(["area9"], self.modes, [41003], 7, True)
        self.rows = [r.copy() for group, _ in self.raw for r in group]
        self.trials = [stats.copy() for _, stats in self.raw]
        self.save()

    def save(self):
        (self.folder / "manifest.json").write_text(json.dumps(self.spec), encoding="utf-8")
        _write(self.folder / "messages.csv", self.rows)
        _write(self.folder / "trials.csv", self.trials)

    def test_counts_pairing_and_standalone_view(self):
        analyze([self.folder], self.out, replays=[self.events])
        with (self.out / "summary.csv").open(encoding="utf-8", newline="") as f:
            base, new = csv.DictReader(f)
        self.assertEqual(new["n"], "20")
        self.assertGreaterEqual(int(new["d60"]), int(new["s60"]))
        with (self.out / "paired.csv").open(encoding="utf-8", newline="") as f:
            delta, = list(csv.DictReader(f))
        self.assertEqual(delta["d60_low"], "")
        self.assertAlmostEqual(float(delta["d60_pp"]), 5 * (int(new["d60"])-int(base["d60"])))
        report = json.loads((self.out / "audit.json").read_text(encoding="utf-8"))
        self.assertEqual((report["trials"], report["messages"], report["replay_trials"]), (2, 40, 1))
        self.assertEqual(report["replay_messages"], 20)
        page = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("/*RESULTS*/", page)
        self.assertIn('"area9":', page)
        self.assertIn('"pulses":["', page)
        self.assertNotIn("<script src=", page)

    def test_display_data_is_lossless_at_time_and_address_boundaries(self):
        self.assertIsNone(pulse_strings(None))
        empty, record = pulse_strings([[], [[0, 100, 1, 0], [60000, 60105, 1000, 1]]])
        self.assertEqual(empty, "")
        self.assertEqual(base64.b64decode(record).hex(), "000000640001ea60006983e8")
        for a in (0, 32768):
            with self.assertRaises(ValueError):
                pulse_strings([[[0, 100, a, 0]]])

    def test_split_policy_runs_do_not_change_reporting_order(self):
        dirs = []
        for i, mode in enumerate(self.modes):
            folder = self.folder / mode
            folder.mkdir()
            dirs.append(folder)
            spec = manifest(["area9"], [mode], [41003], 7, True)
            (folder / "manifest.json").write_text(json.dumps(spec), encoding="utf-8")
            _write(folder / "messages.csv", self.raw[i][0])
            _write(folder / "trials.csv", [self.raw[i][1]])
        analyze([self.folder], self.out, replays=[self.events])
        other = self.folder / "other"
        analyze(dirs[::-1], other, replays=[self.events])
        for file in self.out.iterdir():
            self.assertEqual(file.read_bytes(), (other / file.name).read_bytes(), file.name)

    def test_missing_or_extra_message_is_an_error(self):
        self.rows.append(self.rows[-1])
        self.save()
        with self.assertRaises(ValueError):
            list(runs(self.folder))
        self.rows = self.rows[:-2]
        self.save()
        with self.assertRaises(ValueError):
            list(runs(self.folder))

    def test_broken_plan_or_mismatched_report(self):
        self.trials[0]["plan"] = "different"
        self.save()
        with self.assertRaises(ValueError):
            list(runs(self.folder))
        self.trials[0] = self.raw[0][1].copy()
        self.rows[2]["src"] = 100
        self.save()
        with self.assertRaises(ValueError):
            list(runs(self.folder))

    def test_no_result_with_changed_settings_or_duplicated_trials(self):
        with self.assertRaises(ValueError):
            analyze([self.folder, self.folder], self.out)
        self.assertFalse(self.out.exists())
        self.spec["cases"]["area9"]["speed"] = 0
        self.save()
        with self.assertRaises(ValueError):
            list(runs(self.folder))

    def test_replay_uses_the_actual_same_measurement(self):
        for bad in (dict(self.record, trial=None), dict(self.record, trial={"tx": "0"}), dict(self.record, rows=self.rows[:20]),
                    dict(self.record, events=[[[1, 2, 1, 1]]] + self.record["events"][1:]),
                    dict(self.record, events=[[[0,1,999,0]]] + self.record["events"][1:])):
            self.events.write_text(json.dumps(bad) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                analyze([self.folder], self.out, replays=[self.events])
            self.assertFalse(self.out.exists())
