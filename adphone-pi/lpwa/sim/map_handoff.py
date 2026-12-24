"""Simulator-only: spend the *second* blind retry on one recent contact.

No destination substitution or new packet type. Only tested between peers
which support the bounded distance/hold mode. Never selectable on hardware.
"""
from __future__ import annotations

from mesh.mapdispatch import DispatchRouter


class RelaySearch(DispatchRouter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.gradient or self.compact:
            raise ValueError("search needs the full distance profile")
        self._candidate = None
        self.handoffs = set()

    def _select_attempt(self, out):
        self._candidate = None
        choice = super()._select_attempt(out)
        dest = out.point.dest
        # A known direct route, an advertised route or a gradient always wins.
        # Preserve both the first and the final fallback and all admission gates.
        if (choice != ((self.addr, dest), 0) or len(out.attempts) != 1 or
                self.addr == self.desk or self.hop_limit < 1 or self._paths(dest)):
            return choice
        excluded = {a for prior in out.attempts.values() for a in prior}
        now = self.ctx.now()
        candidates = []
        for peer, ref in self.peers.items():
            age = now - ref.heard
            margin = ref.rssi - self.sensitivity
            if peer in excluded or peer in (self.addr, dest) or not 0 <= age <= 35 or margin < 3:
                continue
            # A fresh, diverse contact, not a claim that it knows the target.
            score = min(15, margin) - age / 3 + min(6, len(ref.distances))
            candidates.append((-score, age, peer))
        if not candidates:
            return choice
        peer = min(candidates)[2]
        self._candidate = out.point.key, peer
        # The existing rank field bounds the remaining hops. A receiver
        # without its own path holds briefly. No further blind relaying.
        return (self.addr, peer, dest), self.hop_limit

    def _wire(self, peer, kind, xid, data, label, point=None):
        ok = super()._wire(peer, kind, xid, data, label, point)
        if ok and label == "map_retry" and self._candidate == (point.key, peer):
            self.handoffs.add(point.key)
            self.stats["handoff_tx"] += 1
        return ok
