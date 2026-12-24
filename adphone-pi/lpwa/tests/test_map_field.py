"""Offline, anonymous field observation sheets."""
import tempfile
import unittest
from pathlib import Path

from sim.map_field import HEADER, parse, summarize, template


class MapObservationTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.sheet = Path(root.name) / "field.csv"

    def rows(self, *rows):
        self.sheet.write_text("\ufeff" + ",".join(HEADER) + "\n" + "\n".join(rows),
                              encoding="utf8")

    def test_unused_template_does_not_count_as_failed_trials(self):
        template(self.sheet, 3)
        self.assertEqual(len(self.sheet.read_text(encoding="utf8").splitlines()), 22)
        self.assertEqual(list(summarize(self.sheet)), [])
        with self.assertRaises(FileExistsError):
            template(self.sheet, 2)

    def test_shown_receipt_and_multiple_pins_are_separate(self):
        self.rows("1,moving,1,5.5,4.2,1,2,1,4096,4096",
                  "2,moving,1,180,-,2,3,0,4096,4097",
                  "3,moving,1,-,17,0,0,0,4096,-",
                  "4,split,1,-,-,0,0,0,4096,0",
                  "5,moving,0,-,-,0,0,0,4096,-",
                  "6,rejoin,,,,,,,,")
        move, split = list(summarize(self.sheet))
        self.assertEqual((move["trials"], move["admitted"]), (4, 3))
        self.assertEqual((move["shown180"], move["receipt180"]), (2, 2))
        self.assertEqual((move["receipt_only"], move["shown_only"]), (1, 1))
        self.assertEqual((move["median_shown_s"], move["median_receipt_s"]), (92.75, 10.6))
        self.assertEqual(move["duplicate_runs"], 1)
        self.assertEqual((move["other_phones"], move["other_shown"]), (5, 1))
        self.assertEqual((move["meter_samples"], move["over_budget"]), (2, 1))
        self.assertEqual((split["scene"], split["median_shown_s"]), ("split", ""))

    def test_partial_invalid_duplicate_or_inconsistent_rows(self):
        valid = "1,relay,1,4,-,1,2,0,1024,90"
        for row in ("2,relay,1,,,,,,,", "2,relay,1,-,-,1,2,0,1024,0",
                    "2,relay,0,4,-,1,2,0,1024,0", "2,relay,1,181,-,1,2,0,1024,0",
                    "2,relay,1,1,nan,1,2,0,1024,0", "2,relay,1,1,0,1,2,3,1024,0",
                    "2,relay,1,0,-,1,2,0,511,0", valid, "2,private-data,1,4,-,1,2,0,1024,0"):
            self.rows(valid, row)
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "line 3$"):
                list(parse(self.sheet))
