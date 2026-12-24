"""Follow a synthetic handoff from a phone's BLE window to a routed receipt.

Generate the paired input with the app's scripts/simulate-station-handoff.mjs.
Only the evaluator sees the path of the unpaired visitor and the contact time.
"""
from __future__ import annotations

import argparse
import csv
import logging
import math
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from mesh.reliable import ReliableRouter
from .defaults import router_params
from .engine import Simulator
from .mobility import START, layout, radio_for
from .municipal import WORKLOADS
from .scenarios import _share_keys

SETUP, WINDOW = 8, 60
CHOICES = ("guided", "matched", "uniform", "entry")
SUMS = ("walks", "hints", "in_range", "sent", "arrived", "ack_pi", "ack_phone")
COLUMNS = ("sample", "speed", "mode")


def probe(seed, age, dx, dy, check):
    """One unicast. Run from the same start state for each possible check time."""
    case = WORKLOADS["area25"]
    site, radio = layout(case, seed), radio_for(case)
    centre = case.side / 2

    def position(t):
        elapsed = t - START + age
        return centre + dx * elapsed, centre + dy * elapsed

    site.positions[1] = position(0)
    site.tracks[1] = [(0, *position(0)), (START + 300, *position(START + 300))]
    params = router_params("routed_v2", sf=radio.sf, hop_limit=7, announce_sec=case.announce)
    params.update(role="CLIENT", airtime_cap_mode="priority", mobile_routing=True,
                  relay_slotting=True, route_feedback=True, municipal_routing=True)
    sent_at = START + check + SETUP
    first = {}
    key = None

    def create(ctx):
        def notice(event, info):
            if (ctx.address == 1 and event == "delivered" and key is not None
                    and info["msg_id"] == key.msg_id):
                first.setdefault("ack", sim.now - sent_at)
        return ReliableRouter(ctx, on_event=notice, **params)

    def receive(addr, d):
        if addr == case.nodes and d.src == 1 and d.payload == body:
            first.setdefault("arrival", sim.now - sent_at)

    body = b"ADCK|1|a17c00de"
    sim = Simulator(site.positions, create, radio, seed=seed)
    for addr, track in site.tracks.items():
        sim.medium.set_track(addr, track)
    _share_keys(sim, hub=case.nodes)
    sim.deliver_hooks.append(receive)
    sim.run(sent_at)
    key = sim.nodes[1].router.send(case.nodes, body)
    sim.run(sent_at + WINDOW)
    if "ack" in first and not 0 <= first.get("arrival", math.inf) <= first["ack"] <= WINDOW:
        raise ValueError("inconsistent receipt")
    return first


def account(hint, contact, result):
    # The local gateway may have a receipt after the phone has lost the link.
    sent = contact >= SETUP
    return (1, hint, int(contact >= 0), int(sent), int(sent and "arrival" in result),
            int(sent and "ack" in result), int(sent and result.get("ack", math.inf) <= contact - SETUP))


def evaluate(task):
    (sample, trial, speed), observations = task
    if set(observations) != set(CHOICES):
        raise ValueError("incomplete matched trials")
    seed = sample * 1000 + trial
    outcomes, cache = [], {}
    for mode, row in observations.items():
        hint, age, contact = (int(row[k]) for k in ("hint", "age", "contact"))
        dx, dy, check = (float(row[k]) for k in ("dx", "dy", "check"))
        if (hint not in (0, 1) or not (0 < age < 135 and -1 <= contact <= SETUP + WINDOW
                and 0 <= check <= 150 and abs(math.hypot(dx, dy) - speed) < 0.00001)):
            raise ValueError("invalid phone window")
        if contact >= SETUP and check not in cache:
            cache[check] = probe(seed, age, dx, dy, check)
        outcomes.append(((sample, speed, mode), account(hint, contact, cache.get(check, {}))))
    return outcomes


def read_trials(path):
    groups = defaultdict(dict)
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            sample, trial, speed = int(row["sample"]), int(row["trial"]), float(row["speed"])
            if not (0 < sample < 100000 and 0 <= trial < 1000 and speed in (0, .5, 1)):
                raise ValueError("bad sample")
            modes = groups[sample, trial, speed]
            if row["mode"] in modes or any(modes and row[x] != next(iter(modes.values()))[x]
                                           for x in ("age", "hint", "dx", "dy")):
                raise ValueError("duplicate or unmatched row")
            modes[row["mode"]] = row
    if not groups:
        raise ValueError("no trials")
    return groups.items()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--out", type=Path, default=Path("station-handoff-results.csv"))
    opts = ap.parse_args()
    logging.disable(logging.WARNING)
    tasks = read_trials(opts.source)
    totals = defaultdict(lambda: [0] * len(SUMS))
    with ProcessPoolExecutor(opts.jobs) as pool:
        for n, outcomes in enumerate(pool.map(evaluate, tasks, chunksize=4), 1):
            for group, counts in outcomes:
                totals[group] = [a + b for a, b in zip(totals[group], counts)]
            if n % 240 == 0:
                print(f"{n}/{len(tasks)} paired trials", flush=True)
    opts.out.parent.mkdir(exist_ok=True, parents=True)
    with opts.out.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow((*COLUMNS, *SUMS))
        for group, counts in sorted(totals.items()):
            writer.writerow((*group, *counts))
            print(*group, *counts)


if __name__ == "__main__":
    main()
