"""Post-hoc distance audit of the routes actually taken by first REPORT deliveries.

Observe only transmissions and destination acceptances. No simulated node,
real node or phone is given locations, connectivity or the audit results.
"""
from __future__ import annotations

import argparse
import csv
import heapq
import logging
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from mesh import mapwire as W
from .map_trial import CASES, MODES, shortest_observed, trial


def total_length(medium, path, when):
    return sum(math.dist(medium.position_at(a,when),medium.position_at(b,when))
               for a,b in zip(path,path[1:]))


def least_distance(medium, start, dest, when, max_links):
    """A* over (station, links used). Euclidean distance is a lower bound."""
    if start == dest:
        return 0.
    goal = medium.position_at(dest,when)
    positions = {start:medium.position_at(start,when)}
    neighbors = {}
    frontier = [(math.dist(positions[start],goal),0.,start,0)]
    best = {(start,0):0.}
    while frontier:
        _,cost,node,hops = heapq.heappop(frontier)
        if cost > best[node,hops]:
            continue
        if node == dest:
            return cost
        if hops >= max_links:
            continue
        if node not in neighbors:
            neighbors[node]=medium.neighbors(node,at=when)
        for peer in neighbors[node]:
            if peer == start:
                continue
            if peer not in positions:
                positions[peer]=medium.position_at(peer,when)
            dist = cost+math.dist(positions[node],positions[peer])
            step = hops+1
            if any(best.get((peer,j),math.inf) <= dist for j in range(1,step+1)):
                continue
            best[peer,step]=dist
            heuristic=math.dist(positions[peer],goal)
            heapq.heappush(frontier,(dist+heuristic,dist,peer,step))
    return None


class DistanceAudit:
    def __init__(self):
        self.legs = {}
        self.completed = {}
        self.rows = []

    def on_air(self,tx):
        _,kind,src,peer,_,xid=W.HEADER.unpack_from(tx.pkt)
        if kind != W.REPORT:
            return
        assert src==tx.sender and peer==tx.meta.next_hop
        key=tx.meta.key
        legs=self.legs.setdefault((key.msg_id,xid),[])
        assert (legs[-1][1] if legs else key.src)==src
        legs.append((src,peer,tx.start))

    def arrived(self,mid,packet):
        _,kind,src,peer,_,xid=W.HEADER.unpack_from(packet)
        assert kind==W.REPORT and self.legs[mid,xid][-1][:2]==(src,peer)
        self.completed.setdefault(mid,tuple(self.legs[mid,xid]))

    def measure(self,medium,result):
        assert len(self.completed)==result["directed180"]
        limit=11 if result["mode"]=="eleven" else 8
        for mid,legs in sorted(self.completed.items()):
            t=legs[0][2]
            path=(legs[0][0],)+tuple(b for a,b,at in legs)
            assert len(set(path))==len(path) and len(legs)<=limit
            moving=sum(total_length(medium,(a,b),at) for a,b,at in legs)
            best_links=shortest_observed(medium,path,t)
            snapshot=total_length(medium,path,t)
            best_m=None
            if best_links is not None:
                best_m=least_distance(medium,path[0],path[-1],t,limit)
                assert best_m is not None and best_m<=snapshot+1e-6
            self.rows.append(dict(case=result["case"],mode=result["mode"],seed=result["seed"],
                sf=result["sf"],radius=result["radius"],posts=result["posts"],mid=mid,
                path="-".join(map(str,path)),start_s=round(t,4),links=len(legs),
                moving_m=round(moving,3),snapshot_m=round(snapshot,3),
                optimal_links=best_links,optimal_m=round(best_m,3) if best_m is not None else None,
                excess_m=round(max(0.,snapshot-best_m),3) if best_m is not None else None))


def run(task):
    audit=DistanceAudit()
    result=trial(task,audit=audit)
    return result,audit.rows


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cases",nargs="+",choices=CASES,default=["city1000","free1000"])
    cli.add_argument("--modes",nargs="+",choices=[m for m in MODES if m!="group"],default=["quiet","auto"])
    cli.add_argument("--seeds",nargs="+",type=int,default=[41])
    cli.add_argument("--jobs",type=int,default=1)
    cli.add_argument("--radius",type=int,default=200)
    cli.add_argument("--sf",type=int,choices=(7,9),default=7)
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    if args.radius<1 or args.jobs<1:
        cli.error("invalid radius or concurrency")
    logging.disable(logging.WARNING)
    tasks=[(n,m,s,args.sf,args.radius,240) for n in args.cases for s in args.seeds for m in args.modes]
    with args.out.open("w",encoding="utf8",newline="") as output, ProcessPoolExecutor(args.jobs) as pool:
        writer=None
        for result,rows in pool.map(run,tasks):
            if rows:
                if writer is None:
                    writer=csv.DictWriter(output,fieldnames=list(rows[0]),lineterminator="\n")
                    writer.writeheader()
                writer.writerows(rows)
                output.flush()
            valid=[x for x in rows if x["optimal_links"] is not None]
            print(result["case"],result["mode"],result["seed"],len(rows),len(valid),
                  sum(x["links"]==x["optimal_links"] for x in valid),
                  sum(x["excess_m"]==0 for x in valid),flush=True)


if __name__=="__main__":
    main()
