"""Opt-in service for busy, moving incident desks. No new wire format.

Only authenticated local contact history drives the timers. Route claims never
stand in for a signed receipt. A hold transfers ownership of ONE unsent leg,
not another copy of that leg. All state here is volatile.
"""
from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass

from . import mapwire as W
from .maproute import INV_BYTES, LINK_LIFE, MAX_SENDS, MAX_WAIT, MapRouter, _keep

MAX_HELD = 12
HOLD_SEC = 45.
ACK_SEC = 25.


@dataclass
class Leg:
    prefix: tuple
    suffix: tuple
    rank: int
    attempt: int
    xid: int
    point: W.Point
    signed: bytes
    until: float


class DispatchRouter(MapRouter):
    """Give named reports and their return path priority over inventories."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.quiet or self.quick_fetch or self.dense or self.shortlist:
            raise ValueError("dispatch requires monitor listening without alternate paths or quick fetch")
        self.held = OrderedDict()
        self.acks = OrderedDict()
        self._last_delta = -math.inf
        self._quiet_until = -math.inf

    def _publicize(self, token):
        # Keep slow, scheduled exchanges even in a partition. A copy learned
        # from inventory does not trigger another round of public offers.
        point = next(reversed(self.records.values()))[0]
        if point.src == self.addr and not self.route_for(point.dest) and point.dest != self.addr:
            self._ad_desk = point.dest
            self._schedule(self.ctx.random().uniform(1.5, 6.))
        else:
            self.stats["suppressed"] += 1

    def _request_later(self):
        # A burst of different offers results in at most one earlier poll.
        now = self.ctx.now()
        if (self.records or self.pending or self.addr == self.desk or
                now-self._last_vector < 45. or now-self._last_request < 150.):
            return
        self._last_request = now
        self._schedule(self.ctx.random().uniform(6., 30.+min(25, len(self.peers))))

    def _consider_path(self, desk, path):
        if self.addr != self.desk and (self.gradient or desk == self.desk or any(
                out.point.dest == desk for out in self.pending.values())):
            super()._consider_path(desk, path)

    def _poll(self):
        now = self.ctx.now()
        # Coalesce recently scheduled inventory work with a named exchange.
        # Keep a finite next deadline and never cancel active delivery timers.
        if now < self._quiet_until:
            self._poll_timer = None
            self._schedule(self._quiet_until-now+self.ctx.random().uniform(.1, 2.))
            self.stats["paced_polls"] += 1
            return
        super()._poll()

    def _offer_records(self, prev, mask):
        # A desk requesting its own missing report has a reserved opportunity.
        # Other replies share one timer across all requesting neighbours.
        rows = sorted(reversed(self.records.values()), key=lambda x: x[0].dest != prev)
        gap = 60.+min(120., 6.*len(self.peers))
        for p, raw in rows:
            if p.dest != prev and (self.ctx.now()-self._last_delta < gap or self.acks):
                self.stats["deferred_delta"] += 1
                return
            yield p, raw

    def _wire(self, peer, kind, xid, data, label, point=None):
        errors = self.stats["send_error"]
        ok = super()._wire(peer, kind, xid, data, label, point)
        now = self.ctx.now()
        if ok:
            if label == "map_delta":
                self._last_delta = now
            if kind in (W.REPORT, W.RECEIPT):
                self._quiet_until = max(self._quiet_until, now+min(10., 3.*self.scale))
        elif kind == W.RECEIPT and not self.accounting_fault and errors == self.stats["send_error"]:
            # Only an admission refusal is safe to retry. A short UART
            # write is an uncertain transmission, never another free copy.
            if len(self.acks) < MAX_HELD:
                self.acks[(peer, xid, data)] = (now+ACK_SEC, label)
                self.stats["ack_wait"] += 1
            else:
                self.stats["ack_full"] += 1
        return ok

    def _select_attempt(self, out):
        now = self.ctx.now()
        age = now-out.since
        attempts = len(out.attempts)
        # Leave room for the return along the whole previous path, then
        # distribute the two remaining chances over a moving contact window.
        if attempts and age < (22. if attempts == 1 else 78.):
            return None
        rows = self._paths(out.point.dest)
        if not rows:
            step = self._steer(out.point.dest, (), self.hop_limit+1)
            if step:
                peer, rank = step
                return (self.addr, peer, out.point.dest), rank
            # With no evidence of a route, hold briefly for a signed contact.
            # A direct, named attempt remains possible in a sparse network.
            if age < (15., 75., 148.)[attempts] and self.hop_limit:
                return None
            return (self.addr, out.point.dest), 0
        def score(row):
            path, stamp = row
            ref = self.peers[path[1]]
            stale = max(0., now-ref.heard-10.)/34.
            margin = max(0., self.sensitivity+7-ref.rssi)/6.
            repeated = .75 if path == out.previous else 0.
            return len(path)+stale+margin+repeated, -stamp, path
        return min(rows, key=score)[0], 0

    def _relay_report(self, path, idx, attempt, rank, xid, point, payload):
        # MapRouter has verified the signature, source, destination, incoming
        # neighbour, replay key, decreasing rank and hop limit.
        now = self.ctx.now()
        left = point.at+MAX_WAIT-int(self.wall())
        key = point.key
        old = self.held.get(key)
        if old and attempt <= old.attempt:
            self.stats["superseded"] += 1
            return True
        if old:
            del self.held[key]
            self.stats["superseded"] += 1
        leg = Leg(path[:idx+1], path[idx+1:], rank, attempt, xid, point, payload,
                  now+min(HOLD_SEC, left))
        if not self._advance(leg):
            if len(self.held) < MAX_HELD:
                self.held[key] = leg
                self.stats["held"] += 1
            else:
                self.stats["hold_full"] += 1
        return True

    def _advance(self, leg):
        now = self.ctx.now()
        record = self.records.get(leg.point.key)
        if (now >= leg.until or not record or record[1] != leg.signed or
                not -W.CLOCK_SKEW <= int(self.wall())-leg.point.at < MAX_WAIT):
            self.stats["hold_expired"] += 1
            return True
        # Do not spend another hop, use the prefix twice or change the desk.
        limit = leg.rank or len(leg.suffix)
        paths = self._paths(leg.point.dest, leg.prefix[:-1])
        tail = next((p[1:] for p, _ in paths if len(p)-1 <= limit), None)
        rank = 0
        if not tail and self.gradient:
            step = self._steer(leg.point.dest, leg.prefix, limit)
            if step:
                peer, rank = step
                tail = (peer, leg.point.dest)
        if not tail:
            if leg.rank:
                return False
            ref = self.peers.get(leg.suffix[0])
            if not ref or now-ref.heard > LINK_LIFE:
                return False
            tail = leg.suffix
        body = bytes([(rank << 4) | leg.attempt])+W.pack_path(leg.prefix+tail)+leg.signed
        errors = self.stats["send_error"]
        if not self._wire(tail[0], W.REPORT, leg.xid, body, "map_forward", leg.point):
            return errors != self.stats["send_error"]
        if tail != leg.suffix:
            self.stats["repairs"] += 1
        if leg.rank or rank:
            self.stats["gradient_forward"] += 1
        if leg.point.key in self.held:
            self.stats["resumed"] += 1
        return True

    def _tick(self):
        now = self.ctx.now()
        for key, (until, label) in list(self.acks.items()):
            peer, xid, data = key
            if now >= until:
                self.stats["ack_expired"] += 1
                del self.acks[key]
                continue
            errors = self.stats["send_error"]
            sent = super()._wire(peer, W.RECEIPT, xid, data, label)
            if sent or errors != self.stats["send_error"]:
                del self.acks[key]
                self.stats["ack_resumed"] += int(sent)
                break
        for key, leg in list(self.held.items()):
            sent = self.stats["resumed"] + self.stats["send_error"]
            if self._advance(leg):
                del self.held[key]
            if self.stats["resumed"] + self.stats["send_error"] != sent:
                break
        super()._tick()


class CarryRouter(DispatchRouter):
    """Use one otherwise blind attempt to place a copy at a mobile desk.

    The nearby desk is just a relay. The wire destination, signed content,
    receipt authority and three-attempt limit do not change. The final
    attempt is reserved for an actual route or direct transmission.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.gradient:
            raise ValueError("carry requires standard paths")

    def _select_attempt(self, out):
        selected = super()._select_attempt(out)
        if (selected is None or self.hop_limit < 1 or self.addr==self.desk or
                len(out.attempts)>=MAX_SENDS-1 or len(selected[0])!=2):
            return selected
        dest, now = out.point.dest, self.ctx.now()
        if self._paths(dest) or any(len(p)>2 and p[1] in self.book.desk_id
                                    for p in out.attempts.values()):
            return selected
        options = []
        for n,ref in self.peers.items():
            margin = ref.rssi-self.sensitivity
            if (n in self.book.desk_id and n not in (dest,self.addr) and
                    now-ref.heard <= 40. and margin >= 2):
                options.append(((now-ref.heard)/3.-min(18,margin),n))
        if not options:
            return selected
        peer = min(options)[1]
        # One remaining link is reserved for the original desk. This
        # cannot authorize the carrier to forward to a second carrier.
        return (self.addr, peer, dest), 0


class ContactRouter(DispatchRouter):
    """Request a route, privately, from just one candidate at a time.

    Only the reporting station asks. No bystander answers, no solicitation
    travels more than one link. An all-ones inventory declines every map
    delta. The existing ASK/ANSWER exchange therefore works with old peers.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.gradient:
            raise ValueError("contact requires standard paths")
        self._probe_after = -math.inf
        self._probed = OrderedDict()

    def _contact(self):
        now = self.ctx.now()
        if (now < self._probe_after or self.accounting_fault or self.acks or
                not self.pending or len(self.peers) >= 24):
            return
        # Aggregate competing reports behind the same station-wide timer.
        for key, out in self.pending.items():
            dest = out.point.dest
            if not (6 <= now-out.since < 146 and len(out.attempts) < MAX_SENDS and
                    key in self.records and not self._paths(dest)):
                continue
            def viable(a):
                return (a not in (dest, self.addr) and a not in self.asked
                        and now-self.last_poll.get(a, -math.inf) >= 5.)
            def score(a):
                ref = self.peers.get(a)
                good = ref is not None and now-ref.heard < 40
                margin = max(0, min(18,ref.rssi-self.sensitivity)) if good else 0
                # Prefer a fresh local observation. Avoid sticking to one
                # silent contact on the next attempt after a hand-off.
                return (now-self._probed.get(a, -math.inf) < 65,
                        not good, -margin, self._probed.get(a, -math.inf))
            # The shuffled roster may contain many thousands of entries.
            # Examine at most eight names beyond the bounded contact lists.
            sample = []
            for _ in range(min(8, len(self._pool))):
                sample.append(self._pool[self._cursor])
                self._cursor = (self._cursor+1) % len(self._pool)
            candidates = dict.fromkeys([*self.peers, *self.tips, *sample])
            peer = min((a for a in candidates if viable(a)), key=score, default=None)
            if peer is None:
                continue
            # Even an uncertain write consumes this opportunity. Keep
            # four attempts at most in a single pending report's window.
            self._probe_after = now+self.ctx.random().uniform(36., 43.)
            _keep(self._probed, peer, now, 16)
            xid = self._id()
            body = self._control(dest, peer)+b"\xff"*INV_BYTES
            if self._wire(peer, W.ASK, xid, body, "map_probe"):
                self.asked[peer] = (xid, now+8., dest)
                _keep(self.last_poll, peer, now, 256)
            return

    def _tick(self):
        super()._tick()
        self._contact()


class CommunityRouter(DispatchRouter):
    """Protect the first map point as well as the path to the named desk.

    An empty receiver can use one encrypted FETCH, then it falls back to
    ordinary inventory exchanges. A full receiver does not start a chain
    of new pulls for every advertised point.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.gradient:
            raise ValueError("community requires standard paths")
        self.quick_fetch = self.economy = self.invited = True

    def _busy_area(self):
        now = self.ctx.now()
        return len(self.peers) >= 22 or sum(
            peer in self.book.desk_id and now-ref.heard <= 45. for peer,ref in self.peers.items()
        ) >= 4

    def _defer_background(self):
        return self.addr != self.desk and not self.pending and self._busy_area()

    def _publicize(self, token):
        if len(self.records) == 1:
            now = self.ctx.now()
            # A first valid observation permits one earlier offer to one
            # recently heard station. Suppress repeats of a common offer.
            if sum(t == token for t in self._offer.values()) < 3 and not self._defer_background():
                self._last_change = now
                delay = self.ctx.random().uniform(.6, 3.)
                self._schedule(max(delay, self._last_vector+5.-now))
                return
        super()._publicize(token)

    def _schedule_fetch(self, *, addressed=False):
        # A directed offer is the fast path. Overhearing only authorizes
        # a slower, coalesced pull if the local view is still empty.
        if self.records or self.acks or self.pending:
            return
        now = self.ctx.now()
        if self._fetch_due and (not addressed or now <= self._invite_after):
            return
        if self._fetch_timer is not None:
            self._fetch_timer.cancel()
        self._fetch_due = True
        busy = self._busy_area()
        if addressed:
            self._invite_after = now+18.
            delay = self.ctx.random().uniform(.3, 1.4)
        else:
            delay = (self.ctx.random().uniform(12., 29.) if busy else
                     self.ctx.random().uniform(2., min(18., 7.+len(self.peers))))
        gap = 150. if busy else min(90., 35.+2.*len(self.peers))
        self._fetch_timer = self.ctx.call_later(max(0., self._last_fetch+gap-now)+delay, self._fetch)

    def _offer_records(self, prev, mask):
        if not mask and self.ctx.now()-self._last_delta >= 9. and not self.acks:
            return sorted(reversed(self.records.values()), key=lambda item:item[0].dest != prev)
        return super()._offer_records(prev, mask)
