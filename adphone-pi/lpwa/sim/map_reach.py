"""Measure time until a fraction of all intended listeners hears one signed report."""
from __future__ import annotations

import argparse
from bisect import bisect_right
from concurrent.futures import ProcessPoolExecutor
import logging
import math
from pathlib import Path

from .map_report import check, merge, KEY
from .map_trial import SINGLE, trial
from .map_wards import write_rows

FRACTIONS = (50, 90, 99, 100)
SAMPLES = (60, 180, 300, 600, 899)


def summarize(result, times):
    """Use all listeners as denominator, including those that never received."""
    n = result["nodes"]-1
    times = sorted(times)
    if (n <= 0 or result["posts"] != 1 or len(times) != result["receivers"]
            or len(times) > n or not all(0 <= t <= SAMPLES[-1] for t in times)):
        raise ValueError("invalid first-reception times")
    counts = {f"n{s}": bisect_right(times,s) for s in SAMPLES}
    if (counts["n60"] != result["receivers60"] or counts["n180"] != result["receivers180"]
            or counts["n899"] != result["receivers"]):
        raise ValueError("first-reception totals disagree with the recorded trial")
    row = {k:result[k] for k in KEY}
    row.update(listeners=n, **counts)
    for percent in FRACTIONS:
        # Never round a late delivery into an earlier second. Leave a cell
        # empty when that many listeners did not receive before the cutoff.
        rank = (n*percent+99)//100
        row[f"t{percent}_s"] = math.ceil(times[rank-1]) if rank <= len(times) else None
    return row


def execute(task):
    times = []
    result = trial(task, first_receptions=times)
    check(result)
    return result, summarize(result, times)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--jobs", type=int, default=1)
    cli.add_argument("--cases", nargs="+", choices=SINGLE, default=SINGLE)
    cli.add_argument("--seeds", nargs="+", type=int, default=[41,43,47])
    modes = ("lean", "invited")
    cli.add_argument("--modes", nargs="+", choices=modes, default=modes)
    cli.add_argument("--reference", type=Path, help="check all columns of the original trials")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--totals", type=Path, help="also export completed trial rows")
    args = cli.parse_args()
    files = [p.resolve() for p in (args.out,args.totals,args.reference) if p is not None]
    if (len(files) != len(set(files)) or args.jobs < 1 or
            any(len(items) != len(set(items)) for items in (args.cases,args.modes,args.seeds))):
        cli.error("use different files, no duplicate trials and at least one worker")
    logging.disable(logging.WARNING)
    tasks = [(case,mode,seed,7,200,240) for case in args.cases for seed in args.seeds for mode in args.modes]
    reference = merge([args.reference]) if args.reference else None
    totals, samples = [], []
    with ProcessPoolExecutor(args.jobs) as pool:
        for result, sample in pool.map(execute,tasks):
            if reference is not None and result not in reference:
                raise ValueError("repeat differs from reference")
            totals.append(result)
            samples.append(sample)
            print(sample["case"],sample["mode"],sample["seed"],
                  *(sample[f"n{n}"] for n in SAMPLES),*(sample[f"t{p}_s"] for p in FRACTIONS), flush=True)
    write_rows(args.out,samples)
    if args.totals:
        write_rows(args.totals,totals)


if __name__=="__main__":
    main()
