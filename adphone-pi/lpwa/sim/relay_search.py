"""Matched simulation of one bounded blind retry. This is not a deployment option."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import product
import logging
from pathlib import Path

from .field_data import KEY, RUN, POST, key, merge, read, require, save, summarize
from .fixed_target import CASES, SEEDS

CONTROL = "dispatch_distances"
FLAGS = KEY + ["mid", "src", "desk", "handoff"]


def tasks():
    return [((case, mode, seed, 9, 200, 240), 4096)
            for case, seed, mode in product(CASES, SEEDS, (CONTROL, "search"))]


def simulate(task):
    from .map_campaign import Audit, execute

    class Tracking(Audit):
        def finish(self, sim, result, reports, arrivals, receipts, received):
            super().finish(sim, result, reports, arrivals, receipts, received)
            sent = set()
            count = 0
            for node in sim.nodes.values():
                sent.update(getattr(node.router, "handoffs", ()))
                count += node.router.stats["handoff_tx"]
            self.used = {m for m,(p,_) in reports.items() if p.key in sent}
            require(len(self.used) == count, "more than one blind handoff per submission")

    audit = Tracking()
    run, items = execute(task, audit)
    flags = [dict(**{k:item[k] for k in FLAGS[:-1]}, handoff=int(item["mid"] in audit.used))
             for item in items]
    return run, items, flags


def check(runs, posts, flags, fixed=None, fixed_posts=None):
    expected = {(*args, budget) for args,budget in tasks()}
    require(set(runs)==set(posts)==expected, "relay search coverage")
    policy = {}
    for flag in flags:
        tag = key(flag), flag["mid"]
        require(tag not in policy and flag["handoff"] in (0, 1), "handoff flags")
        policy[tag] = flag
    require(len(policy) == 1200, "incomplete relay search observations")
    for k,run in runs.items():
        require(not run["switched"] and run["seconds"] == 954, "relay search workload")
        base = (k[0],CONTROL,*k[2:])
        if fixed is not None:
            require(fixed[base]==runs[base] and fixed_posts[base]==posts[base], "relay control drift")
        count = 0
        for p,ref in zip(posts[k], posts[base], strict=True):
            require((k,p["mid"]) in policy, "missing handoff flag")
            f = policy[k,p["mid"]]
            require(all(p[col]==f[col]==ref[col] for col in ("src","mid","desk")), "unpaired address")
            count += f["handoff"]
        attempts = run["legs"]-run["relays"]
        require(count <= run["retry"] <= 2*run["posts"] and (k[1]=="search" or not count) and
                count <= attempts-run["retry"] <= run["posts"], "handoff or attempt limit")

    rows = summarize(runs, posts)
    for row in rows:
        keys = [k for k in runs if k[:2]==(row["case"],row["mode"])]
        pairs = [(p,ref,policy[k,p["mid"]]["handoff"]) for k in keys
                 for p,ref in zip(posts[k], posts[(k[0],CONTROL,*k[2:])], strict=True)]
        require(len(pairs)==300, "relay search denominator")
        row["handoffs"] = sum(used for p,ref,used in pairs)
        row["expired"] = sum(runs[k]["expired"] for k in keys)
        row["relays"] = sum(runs[k]["relays"] for k in keys)
        for name in ("desk180", "ack180"):
            row[name+"_gain"] = sum(p[name]>ref[name] for p,ref,_ in pairs)
            row[name+"_loss"] = sum(p[name]<ref[name] for p,ref,_ in pairs)
            row[name+"_with_handoff"] = sum(p[name]*used for p,ref,used in pairs)
    return rows


def run(folder, jobs):
    if not 1 <= jobs <= 4:
        raise ValueError("one to four workers")
    folder.mkdir(parents=True)
    runs, posts, flags = [], [], []
    with ProcessPoolExecutor(jobs) as pool:
        for i,(row,items,observations) in enumerate(pool.map(simulate,tasks()),1):
            runs.append(row)
            posts.extend(items)
            flags.extend(observations)
            print(i,len(tasks()),*key(row),row["desk180"],row["ack180"],row["tx"],
                  sum(o["handoff"] for o in observations),flush=True)
    for name, records, fields in (("runs",runs,RUN),("posts",posts,POST),("flags",flags,FLAGS)):
        save(folder/(name+".csv"),records,fields)
    runs, posts, dup = merge([folder])
    require(not dup, "duplicate relay trial")
    save(folder/"summary.csv",check(runs,posts,read(folder/"flags.csv",FLAGS)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--jobs",type=int,default=1)
    args = parser.parse_args()
    logging.disable(logging.WARNING)
    run(args.out,args.jobs)


if __name__ == "__main__":
    main()
