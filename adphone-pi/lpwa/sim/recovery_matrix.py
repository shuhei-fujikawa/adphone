"""E5-style paired replay using the normal gateway's existing recovery switch.

The stock E2 M4 JSON drives both arms. The sole changed input is
resend_on_recovery. T4 has independent links with no global restore time.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
from pathlib import Path

from .experiments import load_definition, run_one
from .plan_matrix import extract


def conditions():
    return [c for c in load_definition("experiments/sim/E2.json")["conditions"]
            if c["condition"].endswith("-M4") and c["scenario"] in ("diamond4","random20")]


def after_restore(c, r):
    # Only T2 isolates a known destination with a single restore time.
    if not c.get("faults") or c["scenario"] != "diamond4":
        return dict(during_cut=None, after_cut=None, within120_of_reconnect=None,
                    before_end=None, sum_wait_s=None)
    fault, = c["faults"]
    if fault["type"] != "link_outage" or fault["links"] != "isolate:4":
        raise ValueError("unexpected isolation model")
    start = r["fault_start"]
    end = start + fault["duration"]
    during = [m for m in r["messages"] if start <= m["sent_at"] < end and m["dest"] == 4]
    waits = [m["sent_at"]+m["latency"]-end for m in during if m["latency"] is not None]
    # An in-flight packet on a boundary belongs in delivery metrics, but is
    # not a demonstration of recovering service. Keep those cases separate.
    after = [w for w in waits if w>=0.]
    return dict(during_cut=len(during), after_cut=len(after),
                within120_of_reconnect=sum(w<=120 for w in after),
                before_end=len(waits)-len(after), sum_wait_s=round(sum(after),6))


def run_pair(c, seed):
    rows=[]
    signatures=set()
    for enable in (False,True):
        config = dict(c,resend_on_recovery=True) if enable else c
        r = run_one((config,seed))[2]
        if r["resend_on_recovery"] != enable or r["msg_dedup"] or r["router_params"]["sf"] != 7:
            raise ValueError("unexpected recovery settings")
        traffic = sorted((m["sent_at"],m["src"],m["dest"]) for m in r["messages"])
        digest = hashlib.sha256(json.dumps(traffic, separators=(",",":")).encode()).hexdigest()
        signatures.add(digest)
        rows.append(dict(extract(config,seed,r),resend_on_recovery=enable,
                         traffic_sha256=digest, peak_resends_30s=r["peak_resends_30s"],
                         **after_restore(c,r)))
    if len(signatures)!=1:
        raise ValueError("generated traffic differs across pair")
    return rows


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path,required=True)
    cli.add_argument("--seeds",type=int,default=50)
    args=cli.parse_args()
    if not 1<=args.seeds<=10000:
        cli.error("choose 1..10000 seeds")
    logging.disable(logging.WARNING)
    with args.out.open("x",encoding="utf8",newline="") as f:
        writer=None
        for c in conditions():
            for seed in range(1,args.seeds+1):
                rows=run_pair(c,seed)
                if writer is None:
                    writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
                    writer.writeheader()
                writer.writerows(rows)
                if seed%10==0 or seed==args.seeds:
                    f.flush()
                    print(c["condition"],seed,flush=True)


if __name__=="__main__":
    main()
