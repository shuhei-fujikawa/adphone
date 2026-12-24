"""Sustained map load, rolling radio windows and a restarting desk. Offline only.

A small deliberately overloaded network tests rolling windows across resets;
results must not be multiplied to predict a city's throughput or battery life.
"""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
import csv
from dataclasses import replace
from pathlib import Path
import tempfile

from mesh import mapwire as W
from mesh.airtime import lora_airtime
from mesh.mapdispatch import DispatchRouter
from mesh.mapledger import RadioLedger
from mesh.maproute import MapRouter
from .engine import Simulator
from .map_playback import links
from .map_trial import EPOCH, make_book
from .mobility import radio_for
from .municipal import WORKLOADS

WARM = 180
PHASES = ("direct", "first", "second", "rush")
MODES = ("continuous", "quiet", "dispatch", "durable")
NODES = tuple(range(1,9))


class Window:
    """Measure independently of the router, preserving history through reboot."""
    def __init__(self, duration):
        self.duration=duration
        self.rows=deque()
        self.time=self.size=0

    def add(self, when, duration, size):
        while self.rows and self.rows[0][0] < when-self.duration:
            _,dt,n=self.rows.popleft()
            self.time-=dt
            self.size-=n
        # All modelled radio times are integer multiples of one microsecond.
        dt=round(duration*1000000)
        self.rows.append((when,dt,size))
        self.time+=dt
        self.size+=size
        return self.time/1000000,self.size


class Observe:
    def __init__(self, addr, hour, now):
        self.addr=addr
        self.hour=hour
        self.now=now
        self.windows={k:(Window(60),Window(3600)) for k in ("admit","start")}

    def tx(self, pkt, meta):
        n=len(pkt)+10
        self.record("admit",self.now(),pkt,meta,lora_airtime(n,9,125000))

    def on_air(self, tx):
        self.record("start",tx.start,tx.pkt,tx.meta,tx.end-tx.start)

    def record(self, kind, at, pkt, meta, cost):
        magic,_,src,dest,_,_=W.HEADER.unpack_from(pkt)
        n=len(pkt)+10
        if (magic!=W.MAGIC or src!=self.addr or dest!=meta.next_hop or dest not in NODES or
                src==dest or n>200):
            raise ValueError("invalid radio frame")
        r=self.hour(at)
        short,long=self.windows[kind]
        s,b=short.add(at,cost,n)
        h,_=long.add(at,cost,n)
        r[kind+"_tx"]+=1
        r[kind+"_bytes"]+=n
        r[kind+"_us"]+=round(cost*1000000)
        for metric,value in (("60_s",s),("60_b",b),("3600_s",h)):
            key=kind+metric
            r[key]=max(r[key],value)
            if self.addr==8:
                r["desk_"+key]=max(r["desk_"+key],value)
        if s>6 or h>180 or b>4096:
            r[kind+"_over"]+=1
        r["max_bytes"]=max(r["max_bytes"],n)

    def rx(self,*_):
        pass

    def deliver(self,*_):
        pass


def topology(index):
    if index in (0,3):
        return links(*[(a,8) for a in range(1,6)])
    relay=5+index
    return links(*[(a,relay) for a in range(1,6)],(relay,8))


def run(mode, seed, state, phase_hours=6):
    if mode not in MODES or phase_hours not in (1,6):
        raise ValueError("invalid day trial")
    length=phase_hours*3600
    end=WARM+4*length
    drained=end+182
    ids,book=make_book({a:8 for a in NODES},seed)
    if mode=="durable":
        RadioLedger(state,8).initialize()
    by_hour=[defaultdict(int) for _ in range(4*phase_hours+2)]

    def hour(t):
        return by_hour[min(len(by_hour)-1, int((t-WARM)//3600)+1)]

    tasks={}
    def create(ctx):
        def event(kind,data):
            if kind not in ("map_desk","map_delivered","map_failed"):
                return
            r=tasks[data["msg_id"]]
            if kind=="map_desk":
                if ctx.address!=8 or data["src"]!=r["source"]:
                    raise ValueError("wrong destination")
                r.setdefault("directed",sim.now)
            elif ctx.address!=r["source"]:
                raise ValueError("status for different origin")
            elif kind=="map_delivered":
                if "directed" not in r or "expiry" in r:
                    raise ValueError("invalid receipt")
                r["receipt"]=sim.now
            else:
                r["expiry"]=sim.now

        ledger=RadioLedger(state,8) if ctx.address==8 and mode=="durable" else None
        cls=MapRouter if mode=="quiet" else DispatchRouter
        return cls(ctx,identity=ids[ctx.address],roster=book,sf=9,listen=True,interval=240,
                   ledger=ledger,on_event=event,wall=lambda:EPOCH+int(sim.now))

    coords={a:(0,20*(a-3)) for a in range(1,6)}
    coords.update({6:(58,-19),7:(58,19),8:(116,0)})
    params=radio_for(replace(WORKLOADS["city_local"],radius=200))
    sim=Simulator(coords,create,params,mask=topology(0),seed=seed)
    observers={a:Observe(a,hour,lambda:sim.now) for a in NODES}
    for a,node in sim.nodes.items():
        node.explog=observers[a]
    sim.air_hooks.append(lambda tx:observers[tx.sender].on_air(tx))

    def receive(a,d):
        if a==8:
            p=W.Point.from_phone(d.payload)
            if tasks[p.nonce]["source"]!=p.src or p.dest!=8:
                raise ValueError("unexpected desk copy")
            tasks[p.nonce].setdefault("arrived",sim.now)

    def post(mid):
        r=tasks[mid]
        a=r["source"]
        p=W.Point(a,8,mid,EPOCH+int(sim.now),1,265905,1279795)
        if sim.nodes[a].router.submit(p)!="queued":
            raise ValueError("unexpected local result")

    sim.deliver_hooks.append(receive)
    def restarted(node):
        if node.address!=8:
            raise ValueError("unplanned restart")
        hour(sim.now)["restarts"]+=1
        hour(sim.now)["restored"]+=node.router.stats["restored"]

    sim.restart_hooks.append(restarted)
    for i in range(4):
        base=WARM+i*length
        sim.schedule(base,lambda i=i:setattr(sim.medium,"mask",topology(i)))
        # The continuous control retains all state. Otherwise each phase
        # has one 12 s desk restart, separate from the 600 s link outages.
        if mode!="continuous":
            sim.stop_node(8,base+length//2+7,down_for=12)
        if i in (1,2):
            sim.schedule(base+length//4,lambda:setattr(sim.medium,"mask",set()))
            sim.schedule(base+length//4+600,lambda i=i:setattr(sim.medium,"mask",topology(i)))
        step=12 if i==3 else 24
        for j,t in enumerate(range(base,base+length,step)):
            mid=len(tasks)+1
            tasks[mid]=dict(source=1+j%5,at=t)
            sim.schedule(t,lambda m=mid:post(m))

    last_limited=0
    peak_keys=("peers","pending","records","forwarded","replay")
    for tick in [*range(WARM,drained,60),drained]:
        sim.run(tick)
        row=hour(tick-.001)
        for node in sim.nodes.values():
            r=node.router
            if r.accounting_fault or r.stats["send_error"]:
                raise ValueError("unexpected day trial radio error")
            for name in peak_keys:
                row[name]=max(row[name],len(getattr(r,name)))
        total=sum(r.stats["air_limited"]+r.stats["byte_limited"]
                  for r in sim.retired_routers+[n.router for n in sim.nodes.values()])
        row["denials"]+=total-last_limited
        last_limited=total
    for r in tasks.values():
        when=r["at"]
        row=hour(when)
        row["posts"]+=1
        if r.get("arrived",float("inf"))<=when+120:
            row["desk120"]+=1
        for key,col in (("arrived","desk180"),("directed","directed180"),("receipt","ack180")):
            if r.get(key,float("inf"))<=when+180:
                row[col]+=1
        if "expiry" in r:
            row["expired"]+=1
        if ("expiry" in r)==("receipt" in r):
            raise ValueError("unresolved or conflicting local status")
    rows=[]
    for i,r in enumerate(by_hour):
        phase="warm" if i==0 else "drain" if i==len(by_hour)-1 else PHASES[(i-1)//phase_hours]
        cols="posts desk120 desk180 directed180 ack180 expired restarts restored denials max_bytes".split()
        for kind in ("admit","start"):
            cols.extend(kind+"_"+c for c in ("tx","bytes","us","over"))
            for prefix in ("","desk_"):
                cols.extend(prefix+kind+c for c in ("60_s","60_b","3600_s"))
        cols.extend(peak_keys)
        rows.append(dict(mode=mode,seed=seed,hour=i,phase=phase,**{k:r[k] for k in cols}))
    return rows


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--modes",choices=MODES,nargs="+",default=list(MODES))
    cli.add_argument("--seeds",nargs="+",type=int,default=[17])
    cli.add_argument("--out",type=Path,required=True)
    cli.add_argument("--short",action="store_true",help="four-hour development run")
    args=cli.parse_args()
    if (len(set(args.seeds))!=len(args.seeds) or any(not 0<s<=10000 for s in args.seeds)
            or len(set(args.modes))!=len(args.modes)):
        cli.error("provide distinct modes and seeds 1..10000")
    with args.out.open("x",encoding="utf8",newline="") as f:
        writer=None
        for seed in args.seeds:
            for mode in args.modes:
                with tempfile.TemporaryDirectory(prefix="adphone-day-") as root:
                    rows=run(mode,seed,Path(root),1 if args.short else 6)
                if writer is None:
                    writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
                    writer.writeheader()
                writer.writerows(rows)
                f.flush()
                print(seed,mode,sum(r["posts"] for r in rows),
                      sum(r["desk180"] for r in rows),sum(r["ack180"] for r in rows),
                      max(r["admit3600_s"] for r in rows),max(r["start3600_s"] for r in rows),flush=True)


if __name__=="__main__":
    main()
