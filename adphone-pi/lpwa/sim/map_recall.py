"""Reacquiring a volatile incident after a desk reboot. Local SQLite + virtual LPWA only."""
from __future__ import annotations

import argparse
import csv
import math
import tempfile
from dataclasses import replace
from pathlib import Path

from mesh import mapwire as W
from mesh.mapdispatch import DispatchRouter
from mesh.mapledger import RadioLedger
from mesh.maprecall import RecallRouter
from .engine import Simulator
from .map_playback import links
from .map_trial import EPOCH, make_book
from .mobility import radio_for
from .municipal import WORKLOADS

CASES = ("same", "gap85", "changed", "isolated", "all_reboot")


class RosterPilot(RecallRouter):
    """First experiment with blind requests. Unavailable via configuration."""
    def _first_delay(self):
        return self.ctx.random().uniform(10.,22.)

    def _select_recovery_peer(self, now):
        # Try stations heard carrying an unfamiliar token first. Fall back to
        # a bounded subset of the preassigned district, not the full town.
        pool = []
        for _ in range(min(8, len(self._pool))):
            pool.append(self._pool[self._cursor])
            self._cursor = (self._cursor+1) % len(self._pool)
        candidates = dict.fromkeys([*self.peers, *self.tips, *pool])
        def eligible(n):
            return (n != self.addr and n not in self.asked and
                    now-self.last_poll.get(n, -math.inf) >= 8. and
                    now-self._recall_peers.get(n, -math.inf) >= 65.)
        def score(n):
            ref = self.peers.get(n)
            heard = ref is not None and now-ref.heard <= 45.
            return (not (heard and self._missing(n)), n in self._recall_peers,
                    not heard, -ref.rssi if heard else 0, self.last_poll.get(n, -math.inf))
        return min((n for n in candidates if eligible(n)), key=score, default=None)


MODES = {"dispatch": DispatchRouter, "roster": RosterPilot, "recall": RecallRouter}
WARM = 240
STOP = WARM + 181
UP = STOP + 5
END = UP + 180


def run(scenario, mode, seed):
    if scenario not in CASES or mode not in MODES:
        raise ValueError("unknown desk reboot test")
    with tempfile.TemporaryDirectory() as tmp:
        return _exercise(scenario, mode, seed, tmp)


def _exercise(scenario, mode, seed, tmp):
    ids, book = make_book({1:3,2:3,3:3,4:3}, seed)
    location = W.Point(1, 3, 41, EPOCH, 2, 265500, 1279200)
    ledger = RadioLedger(tmp,3)
    ledger.initialize()
    ack = []
    reached = []
    frames = []

    def event(kind, info):
        if kind == "map_delivered":
            if sim.now > WARM+180 or info["msg_id"] != location.nonce:
                raise ValueError("late or unrelated receipt")
            ack.append(sim.now)

    def factory(node):
        desk = node.address == 3
        cls = MODES[mode] if desk else DispatchRouter
        return cls(node, identity=ids[node.address], roster=book, sf=9, interval=240, listen=True,
                   wall=lambda:EPOCH+int(sim.now)-WARM, ledger=RadioLedger(tmp,3) if desk else None,
                   on_event=event)

    def receive(addr, delivery):
        if W.Point.from_phone(delivery.payload) != location:
            raise ValueError("unexpected point")
        if addr == 3:
            reached.append(sim.now)

    def trace(tx):
        if tx.meta.next_hop not in ids or len(tx.pkt)+10>200:
            raise ValueError("invalid frame")
        frames.append(tx.meta.kind)

    coords = {1:(0,0), 2:(88,30), 3:(185,0), 4:(92,-45)}
    old = links((1,2),(2,3))
    changed = links((1,4),(4,3))
    radio = radio_for(replace(WORKLOADS["city_local"], radius=200))
    sim = Simulator(coords,factory,radio,mask=old,seed=seed)
    for addr,(x,y) in coords.items():
        sim.medium.set_track(addr, [(0,x,y),(END,x+END,y)])
    sim.deliver_hooks.append(receive)
    sim.air_hooks.append(trace)
    sim.run(WARM)
    sim.nodes[1].router.submit(location)
    sim.run(WARM+180)
    before = int(location in sim.nodes[3].router.snapshot())
    if len(reached)!=before or len(ack)>before:
        raise ValueError("inconsistent original delivery")
    # At +181 the station(s) lose RAM. At +186 the desk returns with
    # the same signing identity, wall clock and a real on-disk TX ledger.
    for addr in (ids if scenario=="all_reboot" else (3,)):
        sim.stop_node(addr,STOP,5)
    if scenario in ("gap85","isolated","changed"):
        sim.schedule(STOP,lambda:setattr(sim.medium,"mask",set()))
    if scenario=="gap85":
        sim.schedule(UP+85,lambda:setattr(sim.medium,"mask",old))
    if scenario=="changed":
        sim.schedule(UP,lambda:setattr(sim.medium,"mask",changed))
    sim.run(UP)
    desk = sim.nodes[3].router
    if desk.snapshot() or not desk.stats["restored"] or desk.pending:
        raise ValueError("ledger must restore TX accounting, not the report")
    frames.clear()
    sim.run(END)
    first = [t-UP for t in reached if t>=UP]
    present = int(location in desk.snapshot())
    if (len(first)!=present or len(ack)>before or desk.stats["recall_requests"]>4 or
            (mode=="recall" and scenario in ("isolated","all_reboot") and desk.stats["recall_requests"]) or
            desk.stats["recall_sent"]!=frames.count("map_recall") or
            (scenario in ("isolated","all_reboot") and present) or
            any(k in ("map_send","map_retry","map_ack","map_ack_return") for k in frames)):
        raise ValueError("false or excessive recovery")
    ledger.check()
    stored = ledger.path.read_bytes()
    if location.pack() in stored or location.text() in stored:
        raise ValueError("private report in ledger")
    return dict(scenario=scenario,mode=mode,seed=seed,before=before,confirmed=len(ack),
                visible=present,return_s=round(first[0],5) if first else "",
                requests=desk.stats["recall_requests"],sent=desk.stats["recall_sent"],
                restored_charges=desk.stats["restored"],tx_after=len(frames))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--seeds",type=int,default=50)
    cli.add_argument("--out",type=Path,required=True)
    args = cli.parse_args()
    if not 1<=args.seeds<=10000:
        cli.error("choose between 1 and 10000 seeds")
    writer = None
    with args.out.open("x",encoding="utf8",newline="") as f:
        for scenario in CASES:
            for mode in MODES:
                rows = [run(scenario,mode,i) for i in range(1,args.seeds+1)]
                if writer is None:
                    writer = csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
                    writer.writeheader()
                writer.writerows(rows)
                f.flush()
                print(scenario,mode, *(sum(r[field] for r in rows)
                      for field in ("before","confirmed","visible","sent","tx_after")),flush=True)


if __name__=="__main__":
    main()
