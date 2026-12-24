"""Post-hoc mean-power reachability for mobile tests, including the sparse region.

Each snapshot is independent. This is neither a causal path over time nor an
upper bound on delivery with carrying or fading. It must never drive a router.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import csv
import heapq
import math
from pathlib import Path

from .engine import Simulator
from .map_trial import CASES, REGIONAL, city_walker, deployment
from .mobility import radio_for
from .municipal import WORKLOADS

MIXED = ("city1000", "wards4096", "wards10000")
AREAS = (*MIXED, "free1000", "town4096", "town10000")
PROBES = (0,60,120,180)


def distance_in_links(medium, start, dest, when, radius, limit=8):
    """Shortest hops up to limit. Prune only using the largest possible single hop."""
    dst = medium.position_at(dest,when)
    def lower_bound(node):
        return math.ceil(math.dist(medium.position_at(node,when),dst)/radius)
    estimate = lower_bound(start)
    if estimate > limit:
        return None
    frontier = [(estimate,0,start)]
    best = {start:0}
    while frontier:
        _, used, a = heapq.heappop(frontier)
        if used != best.get(a):
            continue
        if a == dest:
            return used
        if used == limit:
            continue
        if not medium.masked(a,dest) and medium.mean_rssi(a,dest,when) >= medium.params.sensitivity:
            return used+1
        step = used+1
        for b in medium.neighbors(a,at=when):
            if best.get(b,limit+1) <= step:
                continue
            bound = step+lower_bound(b)
            if bound <= limit:
                best[b] = step
                heapq.heappush(frontier,(bound,step,b))
    return None


def snapshots(name, seed, radius=200):
    case = replace(WORKLOADS[CASES[name]],radius=radius)
    case, site, posts, contacts = deployment(name,case,seed)
    radio = radio_for(case)
    radio.sparse_shadow = name in REGIONAL
    medium = Simulator.preview_medium(site.positions,radio,seed,site.mask)
    for addr, track in site.tracks.items():
        medium.set_track(addr,track)
    medium.index_receivers()
    reach = max(1.,radio.nominal_range_m(medium._receiver_index.low))*(1+1.e-10)
    results = {}
    for p in posts:
        mixed = name in MIXED
        region = "local" if mixed and not city_walker(name,p.src) else "city"
        if contacts.get(p.src) != p.target:
            raise ValueError("unexpected assigned desk")
        results[p.seq] = dict(case=name, seed=seed, radius=radius, sf=radio.sf,
                              mid=p.seq+1, src=p.src, target=p.target, walkers=region,
                              start_s=round(p.t,4))
    tasks = [(p.t+dt, p.seq, dt, p) for p in posts for dt in PROBES]
    for when, seq, dt, p in sorted(tasks):
        n = distance_in_links(medium,p.src,p.target,when,reach)
        results[seq]["hops_"+str(dt)] = n
        # The roster is public in the test. The hypothetical ability to hear
        # SOME desk depends on actual simulated positions and is evaluated
        # separately from delivery to the originally signed recipient.
        results[seq]["direct_desks_"+str(dt)] = sum(
            b not in contacts for b in medium.neighbors(p.src,at=when))
    return list(results.values())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cases", nargs="+", choices=AREAS, required=True)
    cli.add_argument("--seeds", nargs="+", type=int, required=True)
    cli.add_argument("--radius", type=int, default=200)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if (args.radius<1 or len(set(args.cases)) != len(args.cases) or
            len(set(args.seeds)) != len(args.seeds)):
        cli.error("choose unique cases/seeds and a positive radius")
    writer = None
    with args.out.open("x", encoding="utf8", newline="") as f:
        for name in args.cases:
            for seed in args.seeds:
                rows = snapshots(name,seed,args.radius)
                if writer is None:
                    writer = csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
                    writer.writeheader()
                writer.writerows(rows)
                f.flush()
                for region in ("local","city"):
                    cohort = [r for r in rows if r["walkers"]==region]
                    if cohort:
                        print(name, seed, region, len(cohort),
                              sum(bool(r["hops_0"]) for r in cohort),
                              sum(any(r["hops_"+str(t)] for t in PROBES) for r in cohort),
                              sum(any(r["direct_desks_"+str(t)] for t in PROBES) for r in cohort),
                              flush=True)


if __name__ == "__main__":
    main()
