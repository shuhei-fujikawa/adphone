"""Merge matched trials, check invariants and optionally repeat the exact run matrix."""
from __future__ import annotations

import argparse
import csv
import logging
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .map_trial import CASES, MODES, _run

KEY = ("case", "mode", "seed", "sf", "radius", "interval")
COLUMNS = (*KEY, "nodes", "posts", "seconds", "desks", "switched", "known", "desk60", "ack60",
           "desk180", "directed180", "ack180", "receivers60", "receivers180", "receivers",
           "pairs", "tx", "all_addr", "control", "deltas", "legs", "relays", "max_raw",
           "wire_bytes", "air_s", "peak60_s", "viable", "shortest", "extra_links", "repairs",
           "limited", "posts10", "all_pairs")
AUDIT = ("budget60", "blocked", "peak_bytes60", "mean_total", "p95_total", "max_total",
         "max_frames", "short_fetch")


def check(row):
    if row["mode"] not in MODES or row["case"] not in CASES:
        raise ValueError("unexpected mode or case")
    numeric = COLUMNS[2:] + (AUDIT if "budget60" in row else ())
    if any(row[k] < 0 or not math.isfinite(row[k]) for k in numeric):
        raise ValueError("negative or non-finite measurement")
    if not (1 <= row["posts"] and 1 <= row["desks"] <= row["nodes"] and
            row["sf"] in (7, 9) and row["radius"] >= 1 and row["seconds"] > 0 and
            row["tx"] <= row["wire_bytes"] and row["control"] <= row["tx"] and
            row["deltas"] <= row["control"] and row["relays"] <= row["legs"] <= row["tx"]):
        raise ValueError("invalid operating conditions or transmission totals")
    if not (0 <= row["ack60"] <= row["ack180"] <= row["directed180"] <= row["desk180"] <= row["posts"]
            and 0 <= row["posts10"] <= row["desk60"] <= row["desk180"]
            and row["ack60"] <= row["desk60"]
            and 0 <= row["receivers60"] <= row["receivers180"] <= row["receivers"] <= row["nodes"]
            and 0 <= row["shortest"] <= row["viable"] <= row["known"] <= row["posts"]
            and row["all_pairs"] <= row["receivers"] <= row["pairs"] <= row["posts"]*(row["nodes"]-1)
            and row["desks"] <= row["nodes"] and row["switched"] <= row["posts"]
            and row["tx"] > 0 and 0 < row["max_raw"] <= 193
            and row["wire_bytes"] <= (row["max_raw"]+10)*row["tx"]):
        raise ValueError("invalid counts")
    if row["mode"] == "group":
        if row["all_addr"] != row["tx"] or row["ack180"]:
            raise ValueError("invalid comparison baseline")
    elif row["all_addr"] or row["legs"] > 3*(11 if row["mode"]=="eleven" else 8)*row["posts"]:
        raise ValueError("unexpected broadcast or relay count")
    if "budget60" in row and not (512 <= row["budget60"] <= 65536 and
                                   row["peak_bytes60"] <= min(row["budget60"],row["max_total"]) and
                                   row["p95_total"] <= row["max_total"] and
                                   row["max_frames"] <= row["tx"] and
                                   row["short_fetch"] <= row["control"]):
        raise ValueError("invalid per-device budget")


def merge(paths):
    fields, rows = None, {}
    for path in paths:
        with path.open(encoding="utf-8-sig",newline="") as f:
            reader = csv.DictReader(f)
            schema = tuple(reader.fieldnames or ())
            if schema not in (COLUMNS,COLUMNS+AUDIT) or (fields and fields != schema):
                raise ValueError(f"{path} incompatible CSV columns")
            fields = schema
            for line, item in enumerate(reader,2):
                try:
                    row = {k: v if k in ("mode","case") else float(v) if k in
                           ("seconds","air_s","peak60_s","mean_total") else int(v) for k,v in item.items()}
                    check(row)
                    key = tuple(row[k] for k in KEY)+(row.get("budget60"),)
                    if key in rows and rows[key] != row:
                        raise ValueError(f"different results for {key}")
                    rows[key]=row
                except (TypeError,KeyError,ValueError,OverflowError) as e:
                    raise ValueError(f"{path}, line {line}, {e}") from e
    if not rows:
        raise ValueError("empty result")
    return [rows[k] for k in sorted(rows)]


def verify(rows,jobs):
    tasks = [((r["case"],r["mode"],r["seed"],r["sf"],r["radius"],r["interval"] or 240),
              r.get("budget60")) for r in rows]
    with ProcessPoolExecutor(jobs) as pool:
        for i, (expected, actual) in enumerate(zip(rows,pool.map(_run,tasks))):
            if actual != expected:
                diff = {k:(v,actual.get(k)) for k,v in expected.items() if actual.get(k)!=v}
                raise ValueError(f"{tasks[i]} differences {diff}")
            print(i+1,len(rows),*tasks[i][0],flush=True)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("files",nargs="+",type=Path)
    cli.add_argument("--out",type=Path)
    cli.add_argument("--repeat",action="store_true",help="repeat the included experiments with synthetic keys")
    cli.add_argument("--jobs",type=int,default=1)
    args=cli.parse_args()
    logging.disable(logging.WARNING)
    rows=merge(args.files)
    print(len(rows),"trials",len({r["case"] for r in rows}),"layouts",sum(r["all_addr"] for r in rows
          if r["mode"]!="group"),"all-station sends outside comparison")
    if args.repeat:
        verify(rows,args.jobs)
    if args.out:
        with args.out.open("w",encoding="utf8",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=rows[0].keys(),lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
