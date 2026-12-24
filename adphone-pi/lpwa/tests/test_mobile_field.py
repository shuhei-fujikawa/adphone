# -*- coding: utf-8 -*-
"""通常のログだけで時刻と受信を再現し、ログの欠損を失敗数に入れない。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from analysis.mobile_field import compare, judge
from sim.mobile import trial


class FieldTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_logs_match_store_across_retries_fragments_and_contact(self):
        for name, policy in (("swap", "mobile"), ("downstream_long", "mobile"),
                             ("check_short_dedup", "checkin"), ("separate", "mobile")):
            with self.subTest(case=name):
                actual = trial(name, policy, 9, logs=self.root)
                self.assertEqual(actual, trial(name, policy, 9))
                ref, _ = actual
                folder = self.root / f"{name}-{policy}-9"
                rows = compare(folder, 1, 5, error_ms=0)
                if name == "downstream_long":
                    self.assertGreater(max(r["mesh_ids"] for r in rows), 1)
                for row, sim in zip(rows, ref, strict=True):
                    for k in ("d15", "d60", "d600", "arrival_s", "arrival_path", "arrival_kind",
                              "signal_s", "extra_inbox"):
                        self.assertEqual(row[k], sim[k], (name, row["row_id"], k))
                self.assertTrue(all(r["d60"] == "" for r in compare(folder, 1, 5)))

    def test_clock_bounds_and_missing_end(self):
        self.assertEqual(judge(60, 60, 0, -10, 100), 1)
        self.assertEqual(judge(60, 60, 1, -10, 100), "")
        self.assertEqual(judge(None, 60, 1, -10, 60), "")
        self.assertEqual(judge(None, 60, 1, 1, 80), "")
        self.assertEqual(judge(None, 60, 1, -4, 65), 0)
        self.assertEqual(judge(-2, 60, 1, -10, 80), "")
        self.assertEqual(judge(100, 60, 1, -10, 150), 0)

    def test_known_clock_offset_jump_truncated_and_missing_lines(self):
        trial("check", "checkin", 9, logs=self.root)
        folder = self.root / "check-checkin-9"
        expected = compare(folder, 1, 5, error_ms=0)
        path = folder / "5.jsonl"
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

        def write(items):
            path.write_text("".join(json.dumps(e) + "\n" for e in items), encoding="utf-8")

        for e in events:
            e["t_wall"] += 120
        write(events)
        self.assertEqual(compare(folder, 1, 5, error_ms=0, offset_ms=120000), expected)
        events[-1]["t_wall"] += 5
        write(events)
        self.assertTrue(all(r["d600"] == "" for r in compare(folder, 1, 5, error_ms=200)))
        write([e for e in events if e["t_mono"] <= 255])
        self.assertTrue(all(r["d60"] == "" for r in compare(folder, 1, 5, error_ms=0, offset_ms=120000)))
        write(events[:10] + events[11:])
        with self.assertRaises(ValueError):
            compare(folder, 1, 5, error_ms=1)
        write([dict(e, run_id="different") for e in events])
        with self.assertRaisesRegex(ValueError, "試行が異なり"):
            compare(folder, 1, 5)
