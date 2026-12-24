"""Deterministic four-station hand-off, partition, clock and restart trials.

The caller does not open any device or use real identity files. The simulator
replaces a stopped router, losing its volatile state. Keeping synthetic keys
does not make this a simulation of physical power-up or durable accounting.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import replace
from pathlib import Path

from mesh import mapwire as W
from mesh.mapdispatch import CommunityRouter, ContactRouter, DispatchRouter
from mesh.maproute import MapRouter
from .engine import Simulator
from .map_playback import links
from .map_trial import EPOCH, make_book
from .mobility import radio_for
from .municipal import WORKLOADS

WARM = 240
END = 210
SCENARIOS = ("stable", "change", "return45", "return85", "return180", "isolated",
             "sender_restart", "desk_restart", "desk_slow10", "desk_fast10", "desk_fast5")
ROUTERS = {"quiet": MapRouter, "dispatch": DispatchRouter, "community": CommunityRouter, "contact": ContactRouter}


def run(scenario, mode, seed, interval=240, *, stack=None):
    if scenario not in SCENARIOS or mode not in ROUTERS:
        raise ValueError("unknown fault panel")
    elapsed = {}
    ids, book = make_book({i:3 for i in range(1,5)}, seed)
    after = {"return45":45, "return85":85, "sender_restart":85, "return180":180}
    offset = {"desk_slow10":-10, "desk_fast10":10, "desk_fast5":5}.get(scenario, 0)
    frames = []
    point = W.Point(1, 3, 41, EPOCH, 2, 265500, 1279200)

    def factory(node):
        def event(kind, info):
            if kind == "map_desk":
                if node.address != 3 or info["msg_id"] != 41 or not elapsed.get("arrived"):
                    raise ValueError("wrong directed receipt")
                elapsed.setdefault("directed", sim.now-WARM)
            elif kind == "map_delivered":
                if node.address != 1 or info["msg_id"] != 41 or "directed" not in elapsed:
                    raise ValueError("unexpected acknowledgement")
                elapsed.setdefault("acked", sim.now-WARM)
            elif kind == "map_failed":
                elapsed.setdefault("expired", sim.now-WARM)
        opts = dict(identity=ids[node.address], roster=book,
                    wall=lambda:EPOCH+int(sim.now)-WARM+(offset if node.address==3 else 0),
                    on_event=event, listen=True, interval=interval, sf=9)
        if stack is not None:
            return stack.router(node,opts)
        return ROUTERS[mode](node,**opts)

    def receive(addr, d):
        if W.Point.from_phone(d.payload) != point:
            raise ValueError("unexpected message")
        if addr == 3:
            elapsed.setdefault("arrived", sim.now-WARM)

    def record(tx):
        if tx.meta.next_hop in (0, 65535, None) or len(tx.pkt)+10 > 200:
            raise ValueError("unexpected frame profile")
        frames.append(tx.meta.kind)

    old = links((1,2),(2,3))
    new = links((1,4),(4,3))
    coords = {1:(0,0), 2:(88,30), 3:(185,0), 4:(92,-45)}
    params = radio_for(replace(WORKLOADS["city_local"], radius=200))
    sim = Simulator(coords,factory,params,mask=old,seed=seed)
    # Equal walking velocity isolates the effect of an explicit link mask.
    for i, (x,y) in coords.items():
        sim.medium.set_track(i, [(0,x,y),(WARM+END,x+WARM+END,y)])
    sim.deliver_hooks.append(receive)
    sim.air_hooks.append(record)
    sim.run(WARM)
    frames.clear()
    if scenario == "change":
        sim.medium.mask = new
    if scenario == "isolated" or scenario in after:
        sim.medium.mask = set()
        if scenario in after:
            sim.schedule(WARM+after[scenario], lambda:setattr(sim.medium, "mask", new))
    if scenario == "sender_restart":
        sim.stop_node(1, WARM+3, 5)
    if scenario == "desk_restart":
        # At +181 s a formerly reachable desk loses power AND is isolated.
        # Its previously received points cannot be re-fetched at +186 s.
        sim.schedule(WARM+181, lambda:setattr(sim.medium, "mask", set()))
        sim.stop_node(3, WARM+181, 5)
    sender = sim.nodes[1].router
    known = sender.route_for(3) is not None
    sender.submit(point if stack is None else stack.submission(point))
    sim.run(WARM+END)
    def time(name):
        return round(elapsed[name],4) if name in elapsed else ""
    def due(name):
        return int(name in elapsed and elapsed[name] <= 180)
    attempts = frames.count("map_send")+frames.count("map_retry")
    if not due("acked") <= due("directed") <= due("arrived") or attempts > 3:
        raise ValueError("confirmation ordering or retry bound")
    # Dataclass equality rejects a different package's Point even when
    # every field is the same. Compare canonical on-wire fields instead.
    retained = any(item.pack() == point.pack() for item in sim.nodes[3].router.snapshot())
    return dict(scenario=scenario, mode=mode, seed=seed, sf=9, interval=interval,
                known=int(known), desk180=due("arrived"), directed180=due("directed"),
                ack180=due("acked"), arrived_s=time("arrived"), directed_s=time("directed"),
                ack_s=time("acked"), expired_s=time("expired"), attempts=attempts,
                tx=len(frames), retained210=int(retained))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--seeds", type=int, default=50, help="number of seeds starting at 1")
    cli.add_argument("--intervals", type=int, nargs="+", default=[240])
    cli.add_argument("--modes", nargs="+", choices=ROUTERS, default=list(ROUTERS))
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if (not 1 <= args.seeds <= 10000 or len(set(args.intervals)) != len(args.intervals)
            or len(set(args.modes)) != len(args.modes)):
        cli.error("choose 1..10000 seeds and distinct intervals and modes")
    writer = None
    with args.out.open("x", encoding="utf8", newline="") as f:
        for interval in args.intervals:
            for scenario in SCENARIOS:
                for mode in args.modes:
                    rows = [run(scenario,mode,s,interval) for s in range(1,args.seeds+1)]
                    if writer is None:
                        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
                        writer.writeheader()
                    writer.writerows(rows)
                    f.flush()
                    print(interval, scenario, mode, *(sum(r[k] for r in rows)
                          for k in ("desk180", "ack180", "retained210", "tx")), flush=True)


if __name__ == "__main__":
    main()
