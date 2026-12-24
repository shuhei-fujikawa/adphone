"""An optional first-notice policy for a pinned roster.

One addressed offer can elicit at most one immediate request. The sender does
not transmit coordinates until the selected peer has made an encrypted pull.
Bystanders retain the regular, slower exchange and a single delayed opportunity.
"""
from __future__ import annotations

import math

from . import mapwire as W
from .mapdispatch import CommunityRouter, DispatchRouter
from .maproute import INV_BYTES, _FETCH, _keep, _mark


class NoticeRouter(CommunityRouter):
    """Distribute first reports with individually addressed invitations."""
    windows = ((1.8,5.),(39.,53.))
    max_offer_age = 180
    series_gap = 180.
    offer_gap = 30.
    pull_gap = 105.

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._offer_at = -math.inf
        self._incoming = self._invitee = None
        self._invite_timer = None
        self._next_round = -math.inf
        self._last_puller = -math.inf

    def _publicize(self, token):
        now = self.ctx.now()
        # At most one bounded series per station per 180 s. A new
        # report cannot restart it. Re-check the local inventory at send time.
        if len(self.records) != 1 or now < self._next_round:
            DispatchRouter._publicize(self, token)
            return
        self._next_round = now+self.series_gap
        key = next(iter(self.records))
        for low, high in self.windows:
            self.ctx.call_later(self.ctx.random().uniform(low,high), lambda:self._invite(key))

    def _invite(self, key):
        now = self.ctx.now()
        if (self.acks or self.accounting_fault or now-self._offer_at<self.offer_gap or
                now-self._last_vector<4. or key not in self.records or len(self.records)!=1):
            return
        point,raw = self.records[key]
        if not -W.CLOCK_SKEW <= int(self.wall())-point.at < self.max_offer_age:
            return
        candidates = [n for n,ref in self.peers.items()
                      if n not in self.asked and n not in self._offer and
                      now-ref.heard<=40. and now-self.last_poll.get(n,-math.inf)>=45.]
        if not candidates:
            self.stats["no_invitee"] += 1
            return
        def score(n):
            ref = self.peers[n]
            return abs(ref.rssi-self.sensitivity-11)+(now-ref.heard)/4.
        peer = min(candidates,key=score)
        xid = self._id()
        focus = self.desk if self.addr==self.desk else point.dest
        data = self._control(focus,peer)+raw[-4:]+_mark(raw,xid).to_bytes(INV_BYTES,"big")
        if self._wire(peer,W.VECTOR,xid,data,"map_vector"):
            self._offer_at = self._last_vector = now
            self.asked[peer] = (xid,now+8.,focus)
            _keep(self.last_poll,peer,now,256)
            self.stats["notice_offer"] += 1

    def _exchange(self, kind, prev, xid, target, payload, rssi, source_time):
        # _schedule_fetch is called only after normal vector validation.
        self._incoming = prev
        try:
            super()._exchange(kind,prev,xid,target,payload,rssi,source_time)
        finally:
            self._incoming = None

    def _schedule_fetch(self, *, addressed=False):
        if self.records or self.acks or self.pending:
            return
        now = self.ctx.now()
        if addressed and self._incoming is not None and now-self._last_fetch>=12.:
            if self._invite_timer is not None:
                return
            self._invitee = self._incoming
            self._invite_timer = self.ctx.call_later(self.ctx.random().uniform(.22,.75),self._pull_invitation)
        elif not self._fetch_due and now-self._last_puller>=self.pull_gap:
            # Passive listeners do not all call back on the same vector.
            delay = self._passive_delay()
            if delay is not None:
                self._fetch_due = True
                self._fetch_timer = self.ctx.call_later(delay,self._fetch)

    def _passive_delay(self):
        return self.ctx.random().uniform(18.,51.)

    def _pull_invitation(self):
        peer, self._invitee, self._invite_timer = self._invitee, None, None
        now = self.ctx.now()
        if (self.records or self.pending or self.acks or now-self._last_fetch<12.
                or peer not in self.peers or not self._missing(peer) or peer in self.asked):
            return
        xid = self._id()
        if self._wire(peer,W.FETCH,xid,_FETCH.pack(self.desk,self._offer[peer]),"map_fetch"):
            self.asked[peer] = (xid,now+8.,self.desk)
            _keep(self.last_poll,peer,now,256)
            self._last_fetch = now
            self.stats["notice_pull"] += 1

    def _fetch(self):
        self._fetch_due = False
        self._fetch_timer = None
        now = self.ctx.now()
        if (self.records or self.pending or self.acks or self._invite_timer is not None
                or now-self._last_fetch<20. or now-self._last_puller<self.pull_gap):
            return
        self._last_puller = now
        super()._fetch()
