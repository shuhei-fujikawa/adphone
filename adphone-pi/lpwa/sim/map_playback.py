"""Small deterministic demonstrations. The Web viewer replays observed events only."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from mesh import mapwire as W
from mesh.maproute import MapRouter
from mesh.mapdispatch import CommunityRouter, ContactRouter, DispatchRouter
from mesh.mapnotice import NoticeRouter
from .map_trial import make_book
from .engine import Simulator
from .radio import RadioParams

EPOCH = 1797902400
WARMUP = 90
SCENES = ("direct","relay","change","offline","return")
POLICIES = ("off", "invited", "priority")
SERVICES = ("standard", "dispatch", "dispatch_compact", "community", "contact", "notice")


def links(*pairs):
    return {frozenset(p) for p in pairs}


class Demo:
    def __init__(self, scene="relay", extra=None, *, policy="off", service="standard", sf=7):
        if scene not in SCENES:
            raise ValueError("invalid demo")
        if policy not in POLICIES:
            raise ValueError("invalid demo retrieval policy")
        if service not in SERVICES or (service != "standard" and policy != "off") or sf not in (7,9):
            raise ValueError("invalid demo service or modulation")
        priority = policy == "priority"
        router = {"standard":MapRouter, "community":CommunityRouter,
                  "contact":ContactRouter, "notice":NoticeRouter}.get(service,DispatchRouter)
        compact = priority or service == "dispatch_compact"
        self.extra = extra or (lambda a, e, i: None)
        self.scene, self.events = scene, []
        ids, roster = make_book({1:3,2:3,3:3,4:3}, 711)

        def create(ctx):
            return router(ctx, identity=ids[ctx.address], roster=roster, sf=sf,
                             interval=12, listen=True, wall=lambda: EPOCH+int(self.sim.now)-WARMUP,
                             gradient=compact,compact=compact,priority=priority,invited=policy=="invited",
                             on_event=lambda e,i: self._event(ctx.address, e, i))

        # All radios walk. This controlled trace has explicit link masks,
        # no random propagation losses. It is not the scale benchmark.
        radio = RadioParams(sf=sf, shadowing_sigma_db=0, fading_sigma_db=0, packet_error_rate=0)
        initial = {1:(0,0), 2:(88,30), 3:(185,0), 4:(92,-45)}
        mask = links((1,2),(2,3))
        if scene=="direct":
            mask.add(frozenset((1,3)))
        self.sim = Simulator(initial, create, radio, mask=mask, seed=712)
        self.sim.air_hooks.append(self._air)
        self.sim.deliver_hooks.append(self._receive)
        for a,(x,y) in initial.items():
            self.sim.medium.set_track(a, [(0,x,y),(90,x+14,y-5),(300,x+100,y+25)])
        self.sim.run(WARMUP)
        self.events.clear()
        if scene in ("change","offline","return"):
            self.sim.medium.mask = links((1,4),(4,3)) if scene=="change" else set()
            if scene=="return":
                self.sim.schedule(WARMUP+85, self.restore)

    def restore(self):
        self.sim.medium.mask = links((1,4),(4,3))
        self._record("restore")

    def _record(self, what, **data):
        self.events.append(dict(t=round(self.sim.now-WARMUP,3), event=what, **data))

    def _event(self, a, event, info):
        self._record(event, addr=a, hops=info.get("hops",0))
        self.extra(a, event, info)

    def _air(self, tx):
        assert tx.meta.next_hop and tx.meta.next_hop != 65535
        self._record(tx.meta.kind, addr=tx.sender, dest=tx.meta.next_hop, size=len(tx.pkt)+10,
                     cost=round(tx.end-tx.start,4))

    def _receive(self, a, d):
        point = W.Point.from_phone(d.payload)
        self._record("point",addr=a,src=point.src,via=d.hops)

    def run(self):
        r = self.sim.nodes[1].router
        initial = r.route_for(3)
        p = W.Point(1,3,0xabcdef01,EPOCH,1,265905,1279795)
        r.submit(p)
        self.sim.run(WARMUP+181)
        return {"scene":self.scene, "route":initial, "events":self.events}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--fetch", choices=POLICIES, default="off")
    cli.add_argument("--service", choices=SERVICES, default="standard")
    cli.add_argument("--sf", type=int, choices=(7,9), default=7)
    args = cli.parse_args()
    rows = [Demo(scene,policy=args.fetch,service=args.service,sf=args.sf).run() for scene in SCENES]
    if args.fetch == "off" and args.service == "standard" and args.sf == 7:
        # The receiver obtains a copy by pull. A directed delivery never
        # reaches it, so the sender has no signed delivery receipt.
        rows.append({**Demo("return",policy="invited").run(), "scene":"noack", "policy":"invited"})
    args.out.write_text(json.dumps(rows,separators=(",",":"))+"\n",encoding="utf-8")
