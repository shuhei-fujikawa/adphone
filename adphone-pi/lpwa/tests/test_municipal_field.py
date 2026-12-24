"""複数の送信局と受付の照合。局間で同じ通信番号を使っても混同しない。"""
import json
from pathlib import Path
import tempfile
import unittest

from analysis.municipal_field import collect, evaluate, messages
from mesh import bleproto as B, packet as P
from sim.municipal import trial


class MunicipalFieldTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "summary"

    def log(self, addr, *entries, run="test", stop=650):
        data = [(0, "header", {}), (0, "run_start", {}), (0, "outbox", dict(op="recover", row_id=None)),
                *entries, (stop, "stats", {})]
        with (self.root / f"{addr}.jsonl").open("w", encoding="utf-8") as stream:
            for seq, (t, event, details) in enumerate(data):
                row = dict(v=1, node=addr, seq=seq, event=event, run_id=run, t_wall=t, t_mono=t)
                row.update(details)
                stream.write(json.dumps(row)+"\n")

    def source(self, addr, *, confirmed=True, stop=650):
        self.log(addr,
                 (1, "outbox", dict(row_id=1, op="add", dest=P.BROADCAST_ADDR)),
                 (2, "outbox", dict(row_id=2, op="add", dest=3)),
                 (4, "outbox", dict(row_id=2, op="update", mesh_msg_id=7)),
                 (9, "outbox", dict(row_id=2, op="update", mesh_msg_id=13)),
                 (25, "outbox", dict(row_id=2, op="update", state=B.ST_DELIVERED if confirmed else B.ST_RELAYED)),
                 stop=stop)

    @staticmethod
    def entry(src=1, t=21, mid=13, duplicate=False, **extra):
        return t, "outbox", dict(op="inbox", src=src, dest=3, mesh_msg_id=mid, duplicate=duplicate, **extra)

    def test_results_match_virtual_inboxes_and_returns(self):
        for policy in ("municipal", "adaptive7"):
            actual, _ = trial(("area9", policy, 41003), logs=self.root)
            data, totals, coverage = evaluate(self.root / ("area9-"+policy+"-41003"), self.root / policy, 0)
            self.assertEqual(len(coverage), 9)
            self.assertEqual(totals[0]["posts"], len(actual))
            self.assertEqual(sum(r["posts"] for r in totals[1:]), len(actual))
            for a, b in zip(data, sorted(actual, key=lambda r:(r["src"],r["sent_s"])), strict=True):
                for k in ("src", "target", "d60", "d600", "s60", "arrival_s", "arrival_path", "signal_s"):
                    self.assertEqual(a[k], b[k], k)
                self.assertEqual(a["s600"], int(b["signal_s"] != "" and b["signal_s"] <= 600))

    def test_same_id_different_senders_group_ignored_and_retries_linked(self):
        self.source(1)
        self.source(2, confirmed=False)
        self.log(3, self.entry(), self.entry(mid=7, t=26, duplicate=True))
        rows, summary, coverage = evaluate(self.root, self.out, 0, range(1, 5))
        self.assertEqual([(r["src"], r["mesh_ids"], r["d60"], r["s60"], r["dedup_drops"]) for r in rows],
                         [(1, 2, 1, 1, 1), (2, 2, 0, 0, 0)])
        self.assertEqual(summary[0]["posts"], 2)
        self.assertEqual(coverage[-1]["log"], 0)
        self.assertEqual(coverage[-1]["posts"], "")
        with self.assertRaises(FileExistsError):
            evaluate(self.root, self.out, 0)

    def test_missing_receiver_never_turns_ack_into_timestamp(self):
        self.source(1)
        rows, summary, coverage = evaluate(self.root, self.out, 0)
        self.assertEqual(rows[0]["issue"], "no_receiver_log")
        self.assertEqual(rows[0]["s60"], 1)
        self.assertEqual(summary[0]["d60_unknown"], 1)
        self.assertEqual(summary[0]["d60_miss"], 0)
        self.assertEqual(coverage[-1]["station"], 3)
        self.log(3)
        row, = messages(collect(self.root), 0)
        self.assertEqual(row["issue"], "inbox_not_observed")
        self.assertEqual(row["d60"], "")

    def test_missing_bound_changes_and_incomplete_end(self):
        self.source(1)
        self.log(3, self.entry())
        row, = messages(collect(self.root))
        self.assertEqual((row["d60"], row["s60"], row["inbox"]), ("", 1, 1))
        self.log(3, self.entry(t_wall=24))
        row, = messages(collect(self.root), 20)
        self.assertEqual(row["issue"], "clock_changed")
        self.log(3, self.entry(t=30))
        row, = messages(collect(self.root), 20)
        self.assertEqual(row["issue"], "clock_order")
        self.source(1, confirmed=False, stop=42)
        self.log(3)
        row, = messages(collect(self.root), 0)
        self.assertEqual((row["d60"], row["s60"]), ("", ""))
        self.source(1, confirmed=False)
        self.log(3, self.entry(t=62))
        row, = messages(collect(self.root), 500)
        self.assertEqual((row["d60"], row["d600"]), ("", 1))

    def test_run_boundary_and_invalid_arguments(self):
        self.source(1)
        self.log(3, run="another")
        with self.assertRaises(ValueError):
            collect(self.root)
        with self.assertRaises(ValueError):
            collect(self.root, range(1, 3))
        for bound in (float("nan"), float("inf"), -1):
            with self.assertRaises(ValueError):
                list(messages({}, bound))
