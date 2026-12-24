"""Five new workloads, varying connectivity, one dated incident per trial.

Reuse the existing first-reception measurement. No routing component has
access to the global reception table or to the radio's simulated positions.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import logging
from pathlib import Path

from .map_reach import summarize
from .map_trial import trial

MODES=("quiet","community","notice","reach","sustain")
SEEDS=(131,137,139,149,151)
RADII=(200,100,400)


def measure(task):
    logging.disable(logging.WARNING)
    times=[]
    result=trial(task,capacity=True,first_receptions=times)
    sample=summarize(result,times)
    for key in ("posts","nodes","desks","desk180","directed180","ack180","all_addr","tx","deltas",
                "short_fetch","wire_bytes","air_s","peak60_s","peak_bytes60","max_frames","max_raw"):
        sample[key]=result[key]
    if (sample["all_addr"] or sample["peak_bytes60"]>4096 or sample["max_raw"]+10>200 or
            sample["ack180"]>sample["directed180"] or sample["listeners"]!=999):
        raise ValueError("invalid unicast or report accounting")
    return sample


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--jobs",type=int,default=1)
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    if not 1<=args.jobs<=8:
        cli.error("choose 1..8 workers")
    tasks=[("one1000",mode,seed,9,radius,240) for radius in RADII for seed in SEEDS for mode in MODES]
    with args.out.open("x",encoding="utf8",newline="") as f,ProcessPoolExecutor(args.jobs) as pool:
        writer=None
        for i,row in enumerate(pool.map(measure,tasks),1):
            if writer is None:
                writer=csv.DictWriter(f,fieldnames=list(row),lineterminator="\n")
                writer.writeheader()
            writer.writerow(row)
            f.flush()
            print(i,len(tasks),row["radius"],row["seed"],row["mode"],
                  row["n180"],row["n899"],row["tx"],flush=True)


if __name__=="__main__":
    main()
