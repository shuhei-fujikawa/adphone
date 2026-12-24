"""Paired mobility comparison. Never change the enrolled destination.

The radio never sees the observation list. The standalone verifier needs
only the standard library and the exported rows of the main study.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from itertools import product
import logging
from pathlib import Path
import tempfile

from .field_data import KEY, POST, RUN, merge, read, require, save, summarize

CASES = ("city1000", "roam1000")
MODES = ("dispatch", "dispatch_distances", "dispatch_compact")
SEEDS = (83, 89, 97)
INTERVALS = (240, 120, 60)


def tasks():
    return [((case, mode, seed, 9, 200, interval), 4096)
            for seed, interval, mode, case in product(SEEDS, INTERVALS, MODES, CASES)]


def check(runs, posts):
    require(set(runs) == {(*task, budget) for task, budget in tasks()}, "incomplete renewal trials")
    for seed in SEEDS:
        # The full posting schedule, not just the number of participants,
        # is matched between configurations and mobility patterns.
        schedules = {tuple((r["mid"],r["src"],r["desk"]) for r in rows)
                     for k,rows in posts.items() if k[2] == seed}
        require(len(schedules)==1, "moved a sender or changed address")
    for k,r in runs.items():
        require(not r["switched"] and r["seconds"] == 954, "invalid observation window")
    reference = {}
    for k,rows in posts.items():
        if k[1]=="dispatch" and k[5]==240:
            for row in rows:
                reference[k[0], k[2], row["mid"]] = row
    result = summarize(runs, posts)
    for metrics in result:
        rows = [row for k,group in posts.items() if
                (metrics["case"],metrics["mode"],metrics["interval"]) == (k[0],k[1],k[5])
                for row in group]
        require(len(rows)==300, "fixed-target denominator")
        changes = Counter()
        for row in rows:
            old=reference[row["case"],row["seed"],row["mid"]]
            for col in ("desk180", "ack180"):
                if row[col] != old[col]:
                    changes[col+("_gain" if row[col] else "_loss")] += 1
        for name in ("desk180_gain","desk180_loss","ack180_gain","ack180_loss"):
            metrics[name] = changes[name]
        metrics["multi"] = sum(bool(row["links"] and row["links"]>1) for row in rows)
        metrics["max_links"] = max((row["links"] or 0 for row in rows), default=0)
        metrics["at_least_four_links"] = sum(1 for r in rows if r["directed180"] and r["links"]>=4)
    return result


def run(out, jobs):
    from .map_campaign import execute
    if not 1 <= jobs <= 4:
        raise ValueError("one to four workers")
    out.mkdir(parents=True)
    work = tasks()
    with ((out/"runs.csv").open("x",encoding="utf8",newline="") as totals,
          (out/"posts.csv").open("x",encoding="utf8",newline="") as posts,
          ProcessPoolExecutor(jobs) as pool):
        rw = csv.DictWriter(totals,fieldnames=RUN,lineterminator="\n")
        pw = csv.DictWriter(posts,fieldnames=POST,lineterminator="\n")
        rw.writeheader()
        pw.writeheader()
        for n,(row,items) in enumerate(pool.map(execute, work),1):
            rw.writerow(row)
            pw.writerows(items)
            totals.flush()
            posts.flush()
            print(n,len(work),*(row[f] for f in ("seed","interval","case","mode","desk180",
                                                   "directed180","ack180","tx")),flush=True)
    runs, posts, _ = merge([out], intervals=INTERVALS)
    save(out/"summary.csv", check(runs, posts))


def verify(out, study):
    runs, posts, duplicates = merge([out],intervals=INTERVALS)
    require(not duplicates,"duplicate trial")
    with tempfile.TemporaryDirectory() as folder:
        summary = Path(folder)/"summary.csv"
        save(summary, check(runs,posts))
        require(summary.read_bytes() == (out/"summary.csv").read_bytes(), "renewal summary mismatch")
    baseline = {k for k in runs if k[0]=="city1000" and k[1]=="dispatch" and k[5]==240}
    for tag, columns, expected in (("runs",RUN,runs), ("posts",POST,posts)):
        matches = Counter()
        for item in read(study/(tag+".csv"), columns):
            k = tuple(item[f] for f in KEY)
            if k not in baseline:
                continue
            if tag=="runs":
                require(expected[k]==item, "repeated run differs")
            else:
                require(expected[k][matches[k]]==item, "repeated submission differs")
            matches[k]+=1
        require(matches==Counter({k:1 if tag=="runs" else 100 for k in baseline}), "reference missing")
    print("verified trials, submissions, repeated controls", len(runs),sum(map(len,posts.values())),len(baseline))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action",choices=("run","verify"))
    study = Path(__file__).resolve().parents[2]/"docs"/"field-study"
    cli.add_argument("--out", type=Path, default=study/"fixed-target")
    cli.add_argument("--study", type=Path, default=study/"results")
    cli.add_argument("--jobs", type=int, default=1)
    args = cli.parse_args()
    logging.disable(logging.WARNING)
    if args.action=="run":
        run(args.out,args.jobs)
    else:
        verify(args.out,args.study)


if __name__=="__main__":
    main()
