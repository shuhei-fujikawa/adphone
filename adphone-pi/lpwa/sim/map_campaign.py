"""Paired, local-only mobile trials. Keep the paths, the failures and the denominator.

A monitor counts link-layer serial pressure, including discarded frames.
These counters do not feed the protocol. Nominal range is an input, not field data.
"""
from __future__ import annotations

import argparse
import csv
import logging
import math
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from mesh import mapwire as W
from .map_distance import DistanceAudit
from .map_trial import CASES, MODES, trial


def q(values, pct):
    return sorted(values)[math.ceil(len(values)*pct/100)-1] if values else ""


class Peak:
    """Maximum bytes per one radio per half-open, sliding minute."""
    def __init__(self):
        self.rows = defaultdict(deque)
        self.total = Counter()
        self.high = 0

    def add(self, node, at, size):
        queue = self.rows[node]
        while queue and queue[0][0] <= at-60:
            self.total[node] -= queue.popleft()[1]
        queue.append((at, size))
        self.total[node] += size
        self.high = max(self.high, self.total[node])


class Audit(DistanceAudit):
    def __init__(self):
        super().__init__()
        self.tx = Peak()
        self.rx = Peak()
        self.count = Counter()
        self.delay = {}

    def on_air(self, tx):
        super().on_air(tx)
        n = len(tx.pkt)+10
        if n > 200 or tx.meta.next_hop in (None, 0, 65535):
            raise ValueError("serial envelope or next hop outside field profile")
        self.tx.add(tx.sender, tx.start, n)
        self.count[tx.meta.kind] += 1

    def on_reception(self, tx, addr, reason):
        # Monitor assumption: 7 bytes framing + 1 RSSI byte on reception.
        # Not a simulation of AUX, UART buffering or CPU service time.
        if reason == "ok":
            n = len(tx.pkt)+8
            self.rx.add(addr, tx.end, n)
            self.count["rx"] += n
            if addr != tx.meta.next_hop and not tx.meta.route_observable:
                self.count["discard"] += n
        if addr == tx.meta.next_hop:
            self.count["named"] += 1
            self.count["named_"+reason] += 1
            if W.HEADER.unpack_from(tx.pkt)[1] == W.REPORT:
                self.count["report_"+reason] += 1

    def finish(self, sim, result, reports, arrivals, receipts, received):
        stats = Counter()
        for node in sim.nodes.values():
            stats.update(node.router.stats)
        for mid, (point, at) in reports.items():
            def delay(table):
                elapsed = table.get(mid, math.inf)-at
                return round(elapsed, 4) if elapsed <= 180 else ""
            self.delay[mid] = dict(desk=point.dest, arrival_s=delay(arrivals), ack_s=delay(receipts))
        arrivals180 = [r["arrival_s"] for r in self.delay.values() if r["arrival_s"] != ""]
        ack180 = [r["ack_s"] for r in self.delay.values() if r["ack_s"] != ""]
        if len(arrivals180) != result["desk180"] or len(ack180) != result["ack180"]:
            raise ValueError("deadline mismatch")
        c = self.count
        result.update(
            started_bytes60=self.tx.high, monitor_rx60=self.rx.high, monitor_bytes=c["rx"],
            other_private_bytes=c["discard"], vectors=c["map_vector"],
            retry=c["map_retry"], ack_frames=c["map_ack"]+c["map_ack_return"],
            rx_candidates=c["named"], rx_ok=c["named_ok"], rx_collision=c["named_collision"],
            report_ok=c["report_ok"], report_collision=c["report_collision"],
            report_half_duplex=c["report_half_duplex"],
            air_hour_s=round(sim.metrics.max_airtime_in_window(3600), 4),
            p50_arrival_s=q(arrivals180, 50), p95_arrival_s=q(arrivals180, 95),
            p95_ack_s=q(ack180, 95),
            pairs180=sum(t-reports[mid][1] <= 180 for (_,mid),t in received.items()),
            held=stats["held"], resumed=stats["resumed"], expired=stats["hold_expired"],
            paced_polls=stats["paced_polls"], deferred=stats["deferred_delta"],
            suppressed=stats["suppressed"], ack_wait=stats["ack_wait"])


def execute(job, audit=None):
    task, budget = job
    audit = Audit() if audit is None else audit
    outcomes = []
    row = trial(task, bytes_per_minute=budget, capacity=True, audit=audit, outcomes=outcomes)
    head = {k:row[k] for k in ("case", "mode", "seed", "sf", "radius", "interval", "budget60")}
    by_id = {p["mid"]:p for p in audit.rows}
    fields = ("path", "start_s", "links", "moving_m", "snapshot_m", "optimal_links", "optimal_m", "excess_m")
    rows = []
    for o in outcomes:
        mid = o["mid"]
        if bool(o["directed180"]) != (mid in by_id):
            raise ValueError("path audit mismatch")
        route = {k:by_id.get(mid, {}).get(k, "") for k in fields}
        rows.append(dict(**head, **o, **audit.delay[mid], **route))
    return row, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", nargs="+", choices=CASES, required=True)
    parser.add_argument("--modes", nargs="+", choices=[m for m in MODES if m not in ("map","direct","group")],
                        required=True)
    parser.add_argument("--seeds", nargs="+", type=int, default=[83,89,97])
    parser.add_argument("--sf", type=int, choices=(7,9), default=9)
    parser.add_argument("--radius", type=int, default=200)
    parser.add_argument("--budget", type=int, default=4096)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True, help="new directory for both CSV files")
    args = parser.parse_args()
    if (args.jobs < 1 or args.radius < 1 or not 512 <= args.budget <= 65536 or
            any(len(set(v)) != len(v) for v in (args.cases,args.seeds,args.modes))):
        parser.error("invalid limits or duplicate tasks")
    logging.disable(logging.WARNING)
    tasks = [((case, mode, seed, args.sf, args.radius, 240), args.budget)
             for seed in args.seeds for case in args.cases for mode in args.modes]
    args.out.mkdir(parents=True)
    with (args.out.joinpath("runs.csv").open("x", encoding="utf8", newline="") as totals,
          args.out.joinpath("posts.csv").open("x", encoding="utf8", newline="") as posts,
          ProcessPoolExecutor(args.jobs) as pool):
        for i, (row, records) in enumerate(pool.map(execute, tasks), 1):
            if i == 1:
                main_writer = csv.DictWriter(totals, fieldnames=list(row), lineterminator="\n")
                post_writer = csv.DictWriter(posts, fieldnames=list(records[0]), lineterminator="\n")
                main_writer.writeheader()
                post_writer.writeheader()
            main_writer.writerow(row)
            post_writer.writerows(records)
            totals.flush()
            posts.flush()
            print(i, len(tasks), *(row[k] for k in ("case", "mode", "seed", "desk180", "ack180",
                  "switched", "tx", "air_s", "peak60_s", "started_bytes60")), flush=True)


if __name__ == "__main__":
    main()
