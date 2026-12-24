"""Complete the stock E1/E2/E3 matrix outside T2 with the repository's run_one.

T4 contains both unicast and group messages. Preserve the original competing
load and report the two populations separately. No packet content is exported.
"""
from __future__ import annotations

import argparse
import csv
import logging
from pathlib import Path

from .compat_campaign import reduce_result
from .experiments import load_definition, run_one


def extract(condition, seed, result):
    messages=result["messages"]
    unicast=[r for r in messages if not r["broadcast"]]
    broadcast=[r for r in messages if r["broadcast"]]
    if (len(unicast)!=result["unicast_count"] or len(broadcast)!=result["broadcast_count"] or
            not unicast or (condition["scenario"]!="random20" and broadcast)):
        raise ValueError("unexpected population")
    row=reduce_result(condition,seed,result|dict(messages=unicast))
    for limit in (120,3600,86400):
        row[f"within{limit}"]=sum(r["latency"] is not None and r["latency"]<=limit for r in unicast)
        row[f"censored{limit}"]=sum(r["latency"] is None and result["duration"]-r["sent_at"]<limit
                                   for r in unicast)
    row.update(group_messages=len(broadcast),group_attributed=sum(r["tx_count"] for r in broadcast))
    return row


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path,required=True)
    cli.add_argument("--panel",choices=("faults","load"),required=True)
    cli.add_argument("--seeds",type=int,default=50)
    args=cli.parse_args()
    if not 1<=args.seeds<=10000:
        cli.error("choose 1..10000 seeds")
    logging.disable(logging.WARNING)
    panels=("E1","E2") if args.panel=="faults" else ("E3","E3cap")
    conditions=[c for panel in panels
                for c in load_definition(f"experiments/sim/{panel}.json")["conditions"]
                if "-T2-" not in c["condition"] and (panel!="E3cap" or c["condition"].endswith("-M3"))]
    writer=None
    with args.out.open("x",encoding="utf8",newline="") as f:
        for c in conditions:
            for seed in range(1,args.seeds+1):
                result=run_one((c,seed))[2]
                row=extract(c,seed,result)
                if writer is None:
                    writer=csv.DictWriter(f,fieldnames=list(row),lineterminator="\n")
                    writer.writeheader()
                writer.writerow(row)
                if seed%10==0 or seed==args.seeds:
                    f.flush()
                    print(c["condition"],seed,flush=True)


if __name__=="__main__":
    main()
