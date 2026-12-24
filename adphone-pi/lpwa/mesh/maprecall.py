"""Bounded recovery at a rebooted desk using the existing one-hop query.

The optional service only runs on a desk with a restored airtime ledger.
Nothing in the ledger identifies a report, a peer, a location or a sender.
Replies are ordinary inventory deltas, never fresh receipt confirmations.
"""
from __future__ import annotations

import math
from collections import OrderedDict

from . import mapwire as W
from .mapdispatch import DispatchRouter
from .maproute import INV_BYTES, MAX_PEERS, _keep, _mark

WINDOW = 180.
LIMIT = 4


class RecallRouter(DispatchRouter):
    """Use at most four private pulls within three minutes of a warm start."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.gradient or self.ledger is None or self.desk != self.addr:
            raise ValueError("recall requires a local desk, standard paths and durable accounting")
        self._recall_until = -math.inf
        self._recall_due = math.inf
        self._recall_peers = {}
        self._fresh_offers = OrderedDict()

    def start(self):
        if self._started:
            return
        super().start()
        if self.stats["restored"]:
            # A restart after a long power outage may also encounter charges:
            # no assumption is made that the wall clock advanced correctly.
            start = self.ctx.now()
            self._recall_until = start + WINDOW
            self._recall_due = start + self._first_delay()

    def _first_delay(self):
        # Reuse jitter from the random initial transaction ID without
        # changing the regular poll schedule when there is no evidence.
        return 10. + self._xid % 13

    def _exchange(self, kind, prev, xid, target, payload, rssi, source_time):
        super()._exchange(kind, prev, xid, target, payload, rssi, source_time)
        now = self.ctx.now()
        if kind == W.VECTOR and now < self._recall_until and self._missing(prev):
            _keep(self._fresh_offers,prev,now,MAX_PEERS)

    def _select_recovery_peer(self, now):
        # A signed VECTOR with an unfamiliar token is only a hint.
        # Never issue an extra request to a silent or unobserved station.
        candidates = (n for n,ref in self.peers.items()
                      if n != self.addr and n not in self.asked and self._missing(n)
                      and now-self._fresh_offers.get(n, -math.inf) <= 45.
                      and now-self.last_poll.get(n, -math.inf) >= 8.
                      and now-self._recall_peers.get(n, -math.inf) >= 65.)
        return min(candidates, default=None, key=lambda n: (
            n in self._recall_peers, (now-self.peers[n].heard)/3.-self.peers[n].rssi))

    def _tick(self):
        super()._tick()
        now = self.ctx.now()
        if (not self._recall_due <= now < self._recall_until or
                self.stats["recall_requests"] >= LIMIT or self.accounting_fault or self.acks or
                self.pending or now < self._quiet_until or len(self.peers) >= 24 or
                now-self._last_vector < 4. or now-self._last_delta < 4.):
            return
        if any(p.dest==self.addr and p.src!=self.addr for p,_ in self.records.values()):
            # Only accelerate a first named copy. Usual exchanges continue.
            self._recall_until = now
            return
        peer = self._select_recovery_peer(now)
        if peer is None:
            return
        self.stats["recall_requests"] += 1
        self._recall_due = now+self.ctx.random().uniform(33., 43.)
        self._recall_peers[peer] = now
        xid = self._id()
        mask = 0
        for _, raw in self.records.values():
            mask |= _mark(raw, xid)
        body = self._control(self.addr, peer)+mask.to_bytes(INV_BYTES, "big")
        if self._wire(peer, W.ASK, xid, body, "map_recall"):
            self.asked[peer] = (xid,now+8.,self.addr)
            _keep(self.last_poll, peer, now, 256)
            self.stats["recall_sent"] += 1
