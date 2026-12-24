"""Measure a copy at any other enrolled desk independently of the signed final receipt."""
from __future__ import annotations

import argparse
import csv
import logging
from collections import defaultdict
from pathlib import Path

from .map_campaign import Audit, execute


class CopyAudit(Audit):
    def finish(self, sim, result, reports, arrivals, receipts, received):
        super().finish(sim, result, reports, arrivals, receipts, received)
        self.copies = {}
        enrolled = sim.nodes[1].router.book.desk_id
        others = defaultdict(list)
        for (addr,mid),when in received.items():
            point,at = reports[mid]
            if addr in enrolled and addr != point.dest and when-at <= 180:
                others[mid].append((when-at,addr))
        for mid,(point,at) in reports.items():
            if point.src in enrolled:
                raise ValueError("expected origin outside reception desks")
            other,desk = min(others[mid],default=(None,None))
            self.copies[mid] = dict(src=point.src,mid=mid,target=point.dest,
                                    other_desk=desk, other_s=round(other,4) if desk else None,
                                    other_count=len(others[mid]),
                                    original=int(arrivals.get(mid,float("inf"))-at<=180),
                                    ack=int(receipts.get(mid,float("inf"))-at<=180))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cases",required=True, nargs="+",
                     choices=("city1000","free1000","all1000","wards4096","town4096","wards10000","town10000"))
    cli.add_argument("--modes",required=True,nargs="+",choices=("dispatch","carry"))
    cli.add_argument("--seeds",required=True,nargs="+",type=int)
    cli.add_argument("--out",required=True,type=Path)
    args = cli.parse_args()
    if any(len(set(v))!=len(v) for v in (args.cases,args.modes,args.seeds)):
        cli.error("duplicate condition")
    logging.disable(logging.WARNING)
    args.out.mkdir(parents=True)
    writers = []
    with ((args.out/"runs.csv").open("x",encoding="utf8",newline="") as runs,
          (args.out/"posts.csv").open("x",encoding="utf8",newline="") as posts,
          (args.out/"copies.csv").open("x",encoding="utf8",newline="") as copies):
        for seed in args.seeds:
            for case in args.cases:
                for mode in args.modes:
                    audit = CopyAudit()
                    result, records = execute(((case,mode,seed,9,200,240),4096),audit)
                    extras = [dict(case=case,mode=mode,seed=seed,**r) for r in audit.copies.values()]
                    for i,(f,rows) in enumerate(((runs,[result]),(posts,records),(copies,extras))):
                        if i>=len(writers):
                            writers.append(csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n"))
                            writers[i].writeheader()
                        writers[i].writerows(rows)
                        f.flush()
                    other_only=sum(bool(r["other_desk"]) and not r["original"] for r in extras)
                    print(case,mode,seed,result["desk180"],result["ack180"],other_only,result["tx"],flush=True)


if __name__ == "__main__":
    main()
