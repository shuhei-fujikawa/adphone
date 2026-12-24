"""Post-hoc reachability at mean power. No output is consumed by MapRouter."""
from __future__ import annotations

import argparse
from bisect import bisect_right
import csv
from dataclasses import replace
import math
from pathlib import Path

from .map_trial import CASES, REGIONAL, SINGLE, deployment
from .municipal import WORKLOADS
from .mobility import radio_for
from .engine import Simulator
import numpy as np


def at(site, a, when):
    points=site.tracks.get(a)
    if not points or when<=0:
        return site.positions[a]
    i=bisect_right(points,(when,math.inf))
    t,x,y=points[i-1]
    if i==len(points):
        return x,y
    end,u,v=points[i]
    f=(when-t)/(end-t)
    return x+(u-x)*f,y+(v-y)*f


def link_limits(site,case,seed):
    # Include the actual pair-specific static shadowing from the trial.
    # Compute the sensitivity threshold once. Fading and simultaneous
    # activity are deliberately left to the live collision simulation.
    radio=radio_for(case)
    medium=Simulator.preview_medium(site.positions,radio,seed,site.mask)
    n=len(site.positions)
    assert sorted(site.positions)==list(range(1,n+1))
    limits=np.zeros((n,n))
    for i in range(n-1):
        shadow=medium._shadow
        values=(shadow.rows[i] if hasattr(shadow,"rows") and shadow.rows else
                [shadow[i+1,j+1] for j in range(i+1,n)])
        radial=case.radius*10**(-np.asarray(values)/(10*radio.path_loss_exponent))
        limits[i,i+1:]=limits[i+1:,i]=radial**2
    return limits


def least_links(site, start, dest, when, limits, limit=11):
    """Bounded bidirectional BFS at one instant, for the undirected radio model."""
    n=len(site.positions)
    xy=np.array([at(site,i,when) for i in range(1,n+1)])
    seen=np.zeros((2,n),dtype=bool)
    seen[0,start-1]=True
    seen[1,dest-1]=True
    front=[np.array([start-1]),np.array([dest-1])]
    for depth in range(1,limit+1):
        side=int(len(front[1])<len(front[0]))
        old=front[side]
        if not len(old):
            return None
        dx=xy[old,0,None]-xy[:,0]
        dy=xy[old,1,None]-xy[:,1]
        connected=(dx*dx+dy*dy<=limits[old]).any(axis=0)
        if (connected & seen[1-side]).any():
            return depth
        front[side]=np.flatnonzero(connected & ~seen[side])
        seen[side]|=connected
    return None


def measure(name,seed,radius):
    if name in REGIONAL:
        raise ValueError("the dense matrix oracle does not model the sparse regional profile")
    case,site,posts,_=deployment(name,replace(WORKLOADS[CASES[name]],radius=radius),seed)
    assert site.mask is None
    limits=link_limits(site,case,seed)
    if name in SINGLE:
        posts=posts[:1]
    observed=[]
    for p in posts:
        # Four independent topology snapshots, no traffic or sensor oracle.
        opportunities=[least_links(site,p.src,p.target,p.t+dt,limits) or 999 for dt in (0,60,120,180)]
        observed.append((opportunities[0],min(opportunities)))
    return dict(case=name,seed=seed,nodes=case.nodes,posts=len(posts),radius=radius,
                one=sum(x<=1 for x,_ in observed),within8=sum(x<=8 for x,_ in observed),
                within11=sum(x<=11 for x,_ in observed),sample8=sum(y<=8 for _,y in observed),
                sample11=sum(y<=11 for _,y in observed))


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cases",nargs="+",choices=[n for n in CASES if n not in REGIONAL],
                     default=["city1000","free1000","town4096"])
    cli.add_argument("--seeds",nargs="+",type=int,default=[41])
    cli.add_argument("--radius",type=int,default=200)
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    if args.radius<=0:
        cli.error("positive radius needed")
    with args.out.open("w",encoding="utf8",newline="") as out:
        writer=None
        for name in args.cases:
            for seed in args.seeds:
                row=measure(name,seed,args.radius)
                if writer is None:
                    writer=csv.DictWriter(out,fieldnames=list(row),lineterminator="\n")
                    writer.writeheader()
                writer.writerow(row)
                out.flush()
                print(*row.values(),flush=True)


if __name__=="__main__":
    main()
