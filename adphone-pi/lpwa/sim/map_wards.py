"""Check mobile ward service separately for district walkers and city-wide walkers."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import logging
from pathlib import Path

from .map_distance import DistanceAudit
from .map_report import check, merge
from .map_trial import city_walker, trial

METRICS = ("switched", "desk180", "directed180", "ack180")


def breakdown(result, outcomes):
    """Use the scenario's preassigned mobility class, never the outcome itself."""
    # The original 4096 panel's cohort records predate the nodes/desks
    # fields. Infer their bounds from the workload, never from the results.
    shape = {"wards4096":(4096,256), "wards10000":(10000,625)}.get(result["case"])
    if (shape is None or (result.get("nodes",shape[0]),result.get("desks",shape[1])) != shape or
            len(outcomes) != result["posts"] or
            len({o["mid"] for o in outcomes}) != len(outcomes) or
            len({o["src"] for o in outcomes}) != len(outcomes) or
            any(not 1 <= o["src"] <= shape[0]-shape[1] for o in outcomes)):
        raise ValueError("invalid ward sample")
    if any(not 0 <= o["ack180"] <= o["directed180"] <= o["desk180"] <= 1 or
           o["switched"] not in (0,1) for o in outcomes):
        raise ValueError("invalid mobile outcome")
    groups = []
    for label, roaming in (("local",False),("city",True)):
        sample = [o for o in outcomes if city_walker(result["case"],o["src"]) == roaming]
        head = {k:result[k] for k in ("case","mode","seed","sf","radius","interval")}
        totals = {k:sum(o[k] for o in sample) for k in METRICS}
        groups.append(dict(**head, walkers=label, posts=len(sample), **totals))
    for k in ("posts", *METRICS):
        if sum(r[k] for r in groups) != result[k]:
            raise ValueError("mobile cohorts differ from the original trial")
    return groups


def execute(task):
    outcomes = []
    audit = DistanceAudit()
    result = trial(task, audit=audit, outcomes=outcomes)
    check(result)
    return result, breakdown(result, outcomes), audit.rows


def write_rows(path, rows):
    if not rows:
        raise ValueError("no samples to export")
    with path.open("w", encoding="utf8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--jobs", type=int, default=1)
    cli.add_argument("--seeds", nargs="+", type=int, default=[41,43,47])
    modes = ("quiet","auto","retain")
    cli.add_argument("--modes", nargs="+", choices=modes, default=modes)
    cli.add_argument("--reference", type=Path, help="check all original trial columns")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--routes", type=Path, help="also export first directed arrival paths")
    cli.add_argument("--totals", type=Path, help="also export trial rows for independent checks")
    args = cli.parse_args()
    files = [p.resolve() for p in (args.out,args.routes,args.totals,args.reference) if p is not None]
    if (len(files) != len(set(files)) or args.jobs < 1 or len(args.seeds) != len(set(args.seeds))
            or len(args.modes) != len(set(args.modes))):
        cli.error("use different files, distinct seeds and at least one worker")
    logging.disable(logging.WARNING)
    tasks = [("wards4096",mode,seed,7,200,240) for seed in args.seeds for mode in args.modes]
    reference = merge([args.reference]) if args.reference else None
    samples, paths, totals = [], [], []
    with ProcessPoolExecutor(args.jobs) as pool:
        for result, groups, rows in pool.map(execute, tasks):
            if reference is not None and result not in reference:
                raise ValueError("ward results differ from reference")
            totals.append(result)
            samples.extend(groups)
            paths.extend(rows)
            print(result["mode"], result["seed"],
                  *((r["walkers"],r["desk180"],r["posts"],r["ack180"]) for r in groups), flush=True)
    write_rows(args.out,samples)
    if args.routes:
        write_rows(args.routes,paths)
    if args.totals:
        write_rows(args.totals,totals)


if __name__=="__main__":
    main()
