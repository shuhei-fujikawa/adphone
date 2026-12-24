"""An opt-in unicast-only transport for mobile disaster map terminals.

Routers cannot see the simulator, the positions of other radios, or the street
graph. A directed exchange learns a neighbour, a short vector towards a mobile
desk and up to two candidate IDs. An answer can contain ONE requested, signed
map point. A new observation can advance the next scheduled exchange, subject
to density suppression. There is no fan-out of a received datagram.
"""
from __future__ import annotations

import hashlib
import logging
import math
import struct
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass, field

from . import mapwire as W
from .airtime import lora_airtime, lora_sensitivity
from .airtime_cap import AirtimeLog
from .core import Delivery, MessageKey, TxMeta
from .identity import CryptoError, Identity
from .mapledger import LedgerError

_CONTROL = struct.Struct("!HIHH")  # target desk, desk's original time, two contact suggestions
_FETCH = struct.Struct("!H4s")
INV_BYTES = 16
ROUTE_LIFE = 150
LINK_LIFE = 75
MAX_SENDS = 3
MAX_WAIT = 180
MAX_PENDING = 12
MAX_RECENT = 1024
MAX_EVENTS_PER_ORIGIN = 8
MAX_PEERS = 64


@dataclass
class _Outgoing:
    point: W.Point
    signed: bytes
    since: float
    retry: float
    attempts: dict = field(default_factory=dict)
    previous: tuple = ()


@dataclass
class _Neighbour:
    heard: float
    rssi: int
    routes: dict = field(default_factory=dict)
    distances: dict = field(default_factory=dict)


def _mark(raw: bytes, salt: int) -> int:
    # Approximate inventory only. Salt changes on each request so a false
    # positive need not hide a missing report at the next rendezvous.
    word = hashlib.blake2s(raw + salt.to_bytes(4, "big"), digest_size=4).digest()
    return (1 << (word[0] & 127)) | (1 << (word[1] & 127)) | (1 << (word[2] & 127))


def _keep(table, key, value, limit):
    table[key] = value
    table.move_to_end(key)
    while len(table) > limit:
        table.popitem(last=False)


class MapRouter:
    """An empty route is allowed. Sending to FFFF is never a fallback."""
    def __init__(self, ctx, *, identity, roster, wall=time.time, hop_limit=7, interval=240.,
                 sf=9, bw_hz=125000, airtime_budget=180., on_event=None, seeds=(), listen=False,
                 responsive=True, paced=True, quiet=True, shortlist=False, gradient=False, compact=False,
                 quick_fetch=False, bytes_per_minute=4096, economy=False, dense=False,
                 invited=False, priority=False, ledger=None, offer_signal=False):
        if not (0 <= hop_limit < W.MAX_LINKS and 5 <= interval <= 300 and
                7 <= sf <= 12 and bw_hz in (125000, 250000, 500000) and 0 < airtime_budget <= 360):
            raise ValueError("invalid map radio limits")
        if type(bytes_per_minute) is not int or not 512 <= bytes_per_minute <= 65536:
            raise ValueError("invalid per-radio byte budget")
        self.ctx, self.addr, self.identity, self.book = ctx, ctx.address, identity, roster
        self.desk = roster.check_self(self.addr, identity).desk
        self.hop_limit, self.interval = hop_limit, interval
        self.wall, self.sf, self.bw_hz, self.budget = wall, sf, bw_hz, airtime_budget
        self.on_event = on_event or (lambda event, info: None)
        self.air = AirtimeLog()
        self.byte_window = AirtimeLog(60.)
        self.byte_budget = bytes_per_minute
        if ledger is not None and ledger.addr != self.addr:
            raise ValueError("ledger and station disagree")
        self.ledger = ledger
        self.accounting_fault = False
        self.stats = Counter()
        self.peers = OrderedDict()
        self.tips = OrderedDict()
        self.asked = {}
        self.last_poll = OrderedDict()
        self.replay = OrderedDict()
        self.forwarded = OrderedDict()
        self.records = OrderedDict()
        self.pending = {}
        self._birth = {}
        self._last_post = -math.inf
        self._last_answer = OrderedDict()
        self._recent = OrderedDict()
        self._xid = self.ctx.random().randrange(1, 2**32)
        self._turn = 0
        self._next_tick = 0.
        self._poll_timer = None
        self._started = False
        self.listen = listen
        self.offer_signal = offer_signal
        self.responsive = responsive
        self.paced = paced and listen and responsive
        self.quiet = quiet and self.paced
        self.shortlist = shortlist and self.quiet
        self.gradient = gradient and self.quiet
        self.compact = compact and self.gradient and len(self.book.desks)<=256
        if priority and (not self.compact or invited or dense):
            raise ValueError("priority fetch requires compact paths and a single policy")
        self.priority = priority
        self._last_other_reply = -math.inf
        self.invited = invited and self.quiet and not dense
        self.quick_fetch = (quick_fetch or self.invited or priority) and self.quiet
        self.economy = (economy or self.invited or priority) and self.quick_fetch
        self.dense = dense and self.quiet
        self._dense_until = -math.inf
        self._skipped = 0
        self._fetch_due = False
        self._fetch_timer = None
        self._invite_after = -math.inf
        self._last_fetch = -math.inf
        self.sensitivity = lora_sensitivity(sf, bw_hz)
        self.scale = min(3., max(1., lora_airtime(128, sf, bw_hz) / .215))
        self._last_change = -math.inf
        self._last_request = -math.inf
        self._ad_desk = None
        self._last_vector = -math.inf
        self._wanted = OrderedDict()
        self._offer = OrderedDict()
        self.seeds = tuple(dict.fromkeys(seeds))
        if len(self.seeds) > 16 or any(s == self.addr or s not in roster.members for s in self.seeds):
            raise ValueError("invalid initial map contact")
        self._pool = list(roster.districts[self.desk])
        self._pool.remove(self.addr)
        self.ctx.random().shuffle(self._pool)
        self._cursor = 0

    def start(self):
        if not self._started:
            if self.ledger is not None:
                now = self.ctx.now()
                for at, cost, size in self.ledger.start(now):
                    self.air.add(at, cost, "restored")
                    self.byte_window.add(at, size, "restored")
                    self.stats["restored"] += 1
            self._started = True
            first = 8 if self.listen and self.addr == self.desk else self.interval
            self._schedule(self.ctx.random().uniform(.2, first))
            self.ctx.call_later(2, self._tick)

    def _schedule(self, delay):
        when = self.ctx.now() + delay
        if self._poll_timer is not None:
            if self._next_tick <= when:
                return
            self._poll_timer.cancel()
        self._next_tick = when
        self._poll_timer = self.ctx.call_later(delay, self._poll)

    def _id(self):
        self._xid = self._xid % 0xffffffff + 1
        return self._xid

    def _evict(self):
        now, clock = self.ctx.now(), int(self.wall())
        for key, (p, _) in list(self.records.items()):
            if not -W.CLOCK_SKEW <= clock - p.at < W.TTL or now-self._birth[key] >= W.TTL:
                self.records.pop(key)
                self._birth.pop(key)
        for table in (self.replay, self.forwarded, self.tips, self._recent, self._last_answer):
            for k, until in list(table.items()):
                if until <= now:
                    table.pop(k)
        for n, ref in list(self.peers.items()):
            if now-ref.heard > LINK_LIFE:
                del self.peers[n]
                self._offer.pop(n, None)
        for n, (_, until, _) in list(self.asked.items()):
            if until < now:
                self.asked.pop(n)
                self.stats["no_answer"] += 1

    def _tick(self):
        self._evict()
        now = self.ctx.now()
        for key, out in list(self.pending.items()):
            if now-out.since >= MAX_WAIT or key not in self.records:
                del self.pending[key]
                self._status("map_failed", out)
            elif now >= out.retry:
                self._try(out)
        self.ctx.call_later(2, self._tick)

    def _status(self, event, out, **detail):
        self.on_event(event, dict(msg_id=out.point.nonce, dest=out.point.dest,
                                  attempts=len(out.attempts), **detail))

    def _wire(self, peer, kind, xid, data, label, point=None):
        if self.accounting_fault:
            self.stats["accounting_blocked"] += 1
            return False
        raw = W.seal(self.identity, self.book, kind, self.addr, peer, int(self.wall()), xid, data)
        now = self.ctx.now()
        # Conservative accounting includes the 7-byte serial envelope and
        # 3-byte E220 header. Reserve time for reports and final receipts.
        cost = lora_airtime(len(raw)+10, sf=self.sf, bw_hz=self.bw_hz)
        hourly, burst = ((.60, 3.2) if kind in (W.ASK, W.ANSWER, W.VECTOR, W.FETCH)
                         else (.90, 5.1) if kind == W.REPORT else (1., 6.))
        if self.air.used(now)+cost > self.budget*hourly or self.air.since(now, 60)+cost > burst:
            self.stats["air_limited"] += 1
            return False
        # Independent of modulation. Charge the same complete serial bytes
        # as the radio model, including a write that only partially succeeds.
        size = len(raw)+10
        if size > 200:
            self.stats["frame_too_large"] += 1
            return False
        used = self.byte_window.used(now)+size
        if used > self.byte_budget*hourly:
            self.stats["byte_limited"] += 1
            return False
        if self.ledger is not None:
            try:
                self.ledger.reserve(now, cost, size)
            except LedgerError:
                self.accounting_fault = True
                self.stats["accounting_blocked"] += 1
                logging.getLogger(__name__).error("Map TX disabled: admission ledger unavailable")
                self.on_event("map_accounting_fault", {})
                return False
        self.byte_window.add(now, size, label)
        self.stats["max_bytes60"] = max(self.stats["max_bytes60"], used)
        self.air.add(now, cost, label)
        key = MessageKey(point.src, point.nonce) if point else None
        try:
            self.ctx.transmit(raw, TxMeta(label, key, next_hop=peer, route_observable=kind == W.VECTOR))
        except OSError:
            # A short UART write could already have used spectrum. Keep the
            # charge, preserve timers, and never signal a confirmed receipt.
            self.stats["send_error"] += 1
            return False
        self.stats[label] += 1
        self.stats["bytes"] += len(raw)
        return True

    def _paths(self, target, avoid=()):
        now, wall = self.ctx.now(), int(self.wall())
        if target == self.addr:
            return [((self.addr,), wall)]
        routes = []
        blocked = set(avoid) | {self.addr}
        for a, ref in self.peers.items():
            if a in blocked or now - ref.heard > LINK_LIFE:
                continue
            if a == target:
                path, stamp = (a,), wall-int(math.ceil(now-ref.heard))
            elif target in ref.routes:
                path, stamp, updated = ref.routes[target]
                if now-updated > LINK_LIFE:
                    continue
            else:
                continue
            if (len(path) > self.hop_limit+1 or blocked.intersection(path) or
                    not -W.CLOCK_SKEW <= wall-stamp < ROUTE_LIFE):
                continue
            # Shortest known loop-free path; then recent desk signal, local
            # reception and signal strength. No assumed global topology.
            # Keep the shortest hop count first, then prefer a usable local
            # link within the same recent observation window.
            quality = 0
            if self.paced:
                quality = (min(22, max(0, ref.rssi-self.sensitivity))
                           - int((now-ref.heard)/4) - int((wall-stamp)/8))
            routes.append((len(path), -quality, -stamp, -ref.heard, -ref.rssi, path))
        return [((self.addr, *p), -negative) for _, _, negative, _, _, p in sorted(routes)]

    def route_for(self, target):
        rows = self._paths(target)
        return rows[0][0] if rows else None

    def _known_desks(self):
        eligible = {self.desk}
        for addr, ref in self.peers.items():
            eligible.update(ref.routes)
            if addr in self.book.desk_id:
                eligible.add(addr)
        return sorted(eligible)

    def closest(self):
        """Shortest recently observed path to any enrolled reception point."""
        if self.desk == self.addr:
            return (self.addr,)
        now = self.ctx.now()
        def cost(item):
            path, stamp = item
            quality = 0
            if self.shortlist or self._crowded():
                ref = self.peers[path[1]]
                quality = min(22,max(0,ref.rssi-self.sensitivity)) - int((now-ref.heard)/3)
            if self.offer_signal:
                # Only break ties in the shortest observed paths. Use a
                # bounded receive margin, not guessed geographic distance.
                ref = self.peers[path[1]]
                margin = min(18, max(0, ref.rssi-self.sensitivity))
                quality = margin - (now-ref.heard)/3 - max(0,self.wall()-stamp)/8
                return len(path), -quality, path[-1] != self.desk, -stamp, path[-1]
            return len(path), -quality, -stamp, path[-1]
        best = min((row for d in self._known_desks() for row in self._paths(d)), default=None, key=cost)
        return best[0] if best else None

    def _extras(self, dest, peer):
        if self.gradient:
            return self._distances(dest,peer)
        # Two additional desk routes on an already scheduled control. Never
        # attach coordinates. Carry the root time unchanged over every hop.
        if not self.shortlist:
            return b""
        options = []
        for d in self._known_desks():
            if d == dest:
                continue
            paths = self._paths(d, (peer,))
            if not paths:
                continue
            path, stamp = paths[0]
            if len(path)<=self.hop_limit+1 and self.wall()-stamp<ROUTE_LIFE-5:
                options.append((len(path),-stamp,path))
        return b"".join((-t).to_bytes(4,"big")+W.pack_path(path)
                        for _,t,path in sorted(options)[:2])

    def _distances(self, primary, peer):
        # Age is rounded UP at every hop. An indirect route never refreshes
        # the root. A compact roster ordinal is tied to the pinned digest.
        if self.hop_limit < 1:
            return b""
        now, wall = self.ctx.now(), int(self.wall())
        options = {}
        for n,ref in self.peers.items():
            if n==peer or now-ref.heard>LINK_LIFE:
                continue
            candidates=[]
            if n in self.book.desk_id:
                candidates.append((n,1,wall-math.ceil(now-ref.heard)))
            for d,(path,stamp,at) in ref.routes.items():
                if now-at<=LINK_LIFE and peer not in path:
                    candidates.append((d,len(path),stamp))
            for d,(links,stamp,at) in ref.distances.items():
                if now-at<=LINK_LIFE:
                    candidates.append((d,links+1,stamp))
            for d,links,stamp in candidates:
                if d in (primary,self.addr,peer) or links>self.hop_limit:
                    continue
                age=max(0,math.ceil((wall-stamp)/(30 if self.compact else 15)))
                if age>=(14 if self.compact else ROUTE_LIFE//15):
                    continue
                if d not in options or (links+age/3,age)<(options[d][0]+options[d][1]/3,options[d][1]):
                    options[d]=(links,age)
        if self.compact and options:
            nearest=sorted((links+age/3,links,age,d) for d,(links,age) in options.items())
            chosen=nearest[:10]
            extra=nearest[10:]
            if extra:
                pos=(self._turn*10+self.addr)%len(extra)
                chosen+=(extra[pos:]+extra[:pos])[:10]
            return b"\xfe"+b"".join(bytes([self.book.desk_id[d],(links<<4)|age])
                                   for _,links,age,d in chosen)
        best=sorted((links+age/3,links,age,d) for d,(links,age) in options.items())[:9]
        if not best:
            return b""
        return b"\xff"+b"".join(struct.pack("!HB",d,(links<<4)|age) for _,links,age,d in best)

    def _read_distances(self, body, source_time, compact=False):
        rows={}
        size=2 if compact else 3
        if not size<=len(body)<=(40 if compact else 27) or len(body)%size:
            raise ValueError("bad distances size")
        for d,metric in struct.iter_unpack("!BB" if compact else "!HB",body):
            if compact:
                if len(self.book.desks)>256 or d>=len(self.book.desks):
                    raise ValueError("invalid roster index")
                d=self.book.desks[d]
            links,age=metric>>4,metric&15
            if d not in self.book.desk_id or d in rows or not 1<=links<W.MAX_LINKS or age>=(14 if compact else ROUTE_LIFE//15):
                raise ValueError("bad desk metric")
            rows[d]=(links,source_time-(30 if compact else 15)*age,self.ctx.now())
        return rows

    def _steer(self, dest, avoid, limit):
        # One named neighbour only. Never exceed the previous distance
        # estimate or use a radio already in the recorded prefix.
        if not self.gradient or limit<2:
            return None
        now,wall=self.ctx.now(),int(self.wall())
        options=[]
        for addr,ref in self.peers.items():
            if addr in avoid or addr==dest or dest not in ref.distances:
                continue
            rank,stamp,heard=ref.distances[dest]
            if (rank>=limit or now-heard>LINK_LIFE or now-ref.heard>LINK_LIFE or
                    not -W.CLOCK_SKEW<=wall-stamp<(420 if self.compact else ROUTE_LIFE)):
                continue
            score=(rank+(wall-stamp)/110+(now-ref.heard)/100+
                   max(0,self.sensitivity+6-ref.rssi)/6) if self.compact else rank
            if self.priority:
                # Keep strictly decreasing rank and the original hop bound.
                # Among eligible paths, discount weak or older first links.
                score = (rank + (wall-stamp)/90 + (now-ref.heard)/32 +
                         max(0, self.sensitivity+8-ref.rssi)/3)
            options.append((score,rank,-stamp,-ref.rssi,addr))
        if not options:
            return None
        _,rank,_,_,addr=min(options)
        return addr,rank

    def _parse_extras(self, prev, dest, body):
        found = {}
        while body:
            if len(found)>=2 or len(body)<7:
                raise ValueError("too many or incomplete route hints")
            stamp = int.from_bytes(body[:4],"big")
            path,body = W.split_path(body[4:],self.book)
            d = path[-1]
            if (d==dest or d in found or d not in self.book.desk_id or path[0]!=prev or
                    not -W.CLOCK_SKEW <= int(self.wall())-stamp < ROUTE_LIFE):
                raise ValueError("invalid extra route")
            found[d]=(path,stamp)
        return found

    def _control(self, dest, peer):
        paths = self._paths(dest, (peer,))
        route, stamp = paths[0] if paths else ((), 0)
        # The receiver still has to contact these IDs directly. A suggestion
        # never establishes a route, a key or a position on the map.
        candidates = [p for p in reversed(self.peers) if p not in (peer, self.addr)]
        self.ctx.random().shuffle(candidates)
        hints = (candidates+[0, 0])[:2]
        return _CONTROL.pack(dest, stamp, *hints) + (W.pack_path(route) if route else b"\0")

    def _learn_control(self, prev, payload):
        if len(payload) < _CONTROL.size + 1:
            raise ValueError("short control")
        dest, stamp, first, second = _CONTROL.unpack_from(payload)
        rest = payload[_CONTROL.size:]
        if dest not in self.book.desk_id:
            raise ValueError("unregistered destination")
        if rest[0]:
            path, rest = W.split_path(rest, self.book)
            if (not stamp or path[0] != prev or path[-1] != dest or self.addr in path or
                    not -W.CLOCK_SKEW <= int(self.wall())-stamp < ROUTE_LIFE):
                raise ValueError("stale or looping vector")
        else:
            if stamp:
                raise ValueError("bad empty vector")
            path, rest = (), rest[1:]
        return dest, path, stamp, (first, second), rest

    def _remember_peer(self, prev, rssi):
        ref = self.peers.get(prev) or _Neighbour(0, -150)
        ref.heard = self.ctx.now()
        ref.rssi = int(rssi) if rssi is not None else -150
        _keep(self.peers, prev, ref, MAX_PEERS)
        if self.dense and prev in self.book.desk_id:
            if sum(n in self.book.desk_id and self.ctx.now()-v.heard<=LINK_LIFE
                   for n,v in self.peers.items())>=5:
                self._dense_until=self.ctx.now()+90.
        self.tips.pop(prev, None)
        return ref

    def _crowded(self):
        return self.dense and self.ctx.now() < self._dense_until

    def _defer_background(self):
        # An active origin or a mobile desk still does its regular work.
        # This decision is local, never a count of people or GPS positions.
        return self.priority and self.addr != self.desk and not self.pending and len(self.peers) >= 18

    def _offer_records(self, prev, mask):
        offer = reversed(self.records.values())
        if self.compact:
            # A named request from the final recipient takes priority.
            return sorted(offer, key=lambda item: item[0].dest != prev)
        return offer

    def _exchange(self, kind, prev, xid, target, payload, rssi, source_time):
        now = self.ctx.now()
        dest, path, stamp, hints, extra = self._learn_control(prev, payload)
        extras = {}
        metrics = {}
        if kind in (W.ASK, W.VECTOR):
            if kind == W.VECTOR:
                if len(extra) < INV_BYTES+4:
                    raise ValueError("bad vector")
                hints_wire=extra[4+INV_BYTES:]
                if hints_wire.startswith((b"\xff",b"\xfe")):
                    metrics=self._read_distances(hints_wire[1:],source_time,hints_wire[0]==254)
                else:
                    extras = self._parse_extras(prev,dest,hints_wire)
                token, extra = extra[:4], extra[4:4+INV_BYTES]
                if token != bytes(4):
                    _keep(self._offer, prev, token, MAX_PEERS)
                else:
                    self._offer.pop(prev, None)
            if len(extra) != INV_BYTES or (target == self.addr and self._last_answer.get(prev, 0) > now):
                raise ValueError("invalid or excessive request")
        else:
            asked = self.asked.get(prev)
            if not asked or asked[0] != xid or asked[1] < now or asked[2] != dest:
                raise ValueError("reply is not for an open exchange")
            if extra:
                record = W.Point.verified(extra, self.book, int(self.wall()))
            self.asked.pop(prev)
        ref = self._remember_peer(prev, rssi)
        if self.gradient and kind==W.VECTOR:
            ref.distances=metrics
        for desk,(other,root) in extras.items():
            if self.addr not in other and len(other)<=self.hop_limit+1:
                ref.routes[desk] = (other,root,now)
        if path and len(path) <= self.hop_limit+1:
            ref.routes[dest] = (path, stamp, now)
        else:
            ref.routes.pop(dest, None)
        while len(ref.routes)>16:
            del ref.routes[next(iter(ref.routes))]
        for n in hints:
            if n in self.book.members and n != self.addr and n not in self.peers:
                _keep(self.tips, n, now + LINK_LIFE, MAX_PEERS)
        if kind == W.VECTOR and self.listen:
            self._consider_path(dest, path)
            if self._crowded() and self._missing(prev):
                self._schedule_fetch()
            elif self.quick_fetch and not self.records and self._missing(prev):
                self._schedule_fetch(addressed=target == self.addr)
            elif self.responsive and self._missing(prev):
                self._request_later()
        if target != self.addr:
            # Bystanders can use signed routing metadata locally. Only
            # the named peer may answer. Nobody forwards this request.
            self._wake()
            return
        if kind == W.ANSWER:
            if extra:
                self._accept(record, extra, None)
        else:
            _keep(self._last_answer, prev, now+3., MAX_RECENT)
            mask = int.from_bytes(extra, "big")
            data = b""
            background = False
            # Explicit pull. One missing record, never a response to a response.
            for record,raw in self._offer_records(prev, mask):
                if record.src == prev or not 0 <= int(self.wall())-record.at < W.TTL:
                    continue
                bits = _mark(raw, xid)
                if bits & mask != bits:
                    # The compact ordering puts all of this requester's own
                    # desk deliveries first. Leave room for those, first
                    # contacts and explicit FETCH replies. Other inventory
                    # deltas share one per-radio interval, not one per peer.
                    background = self.priority and bool(mask) and record.dest != prev
                    if background and now-self._last_other_reply < 240:
                        self.stats["deferred_delta"] += 1
                        break
                    data = raw
                    break
            if data or kind == W.ASK:
                ctrl = self._control(dest, prev)
                sent = self._wire(prev, W.ANSWER, xid, ctrl+data, "map_delta" if data else "map_reply")
                if sent and data and background:
                    self._last_other_reply = now
                elif not sent and data and kind == W.ASK:
                    self._wire(prev, W.ANSWER, xid, ctrl, "map_reply")
        self._wake()

    def _consider_path(self, desk, path):
        if not path or len(path) > self.hop_limit or self.addr == desk or self._crowded() or self._defer_background():
            return
        now = self.ctx.now()
        # Allow a small number of neighbours of the original desk to
        # advertise a new local choice. A timer checks again before acting.
        if now - self._last_vector < self._route_gap() or (desk != self.desk and not self.pending and
                                           (not self.responsive or self._paths(self.desk))):
            return
        if desk in self._wanted and self._wanted[desk] > now:
            return
        delay = self.ctx.random().uniform(2.5, 12. if not self.paced else 18.)
        _keep(self._wanted, desk, now+delay+1, 16)
        self.ctx.call_later(delay, lambda: self._offer_route(desk))

    def _route_gap(self):
        if not self.paced:
            return 45
        if self.quiet:
            return min(self.interval, 105+min(140, 10*len(self.peers)))
        return min(self.interval, (55 + min(70, 4*len(self.peers))) * self.scale)

    def _offer_route(self, desk):
        now = self.ctx.now()
        paths = self._paths(desk)
        if not paths or now-self._last_vector < self._route_gap():
            return
        best = len(paths[0][0])
        other = sum(len(path) <= best+1 and now-self.peers[path[1]].heard <= 40
                    for path, _ in paths)
        if other <= (1 if self.paced and self.scale > 1.5 else 2):
            self._ad_desk = desk
            self._schedule(self.ctx.random().uniform(0.01, .3))

    def _missing(self, peer):
        token = self._offer.get(peer)
        return token and all(raw[-4:] != token for _, raw in self.records.values())

    def _schedule_fetch(self, *, addressed=False):
        # A first report can use a short encrypted pull. Merge simultaneous
        # offers. One timer per radio, regardless of how many offers arrive.
        now = self.ctx.now()
        # Only the addressee of a verified vector may bring an outstanding
        # first pull forward. Keep a single timer and the same send budget.
        expedited = self.invited and addressed and now > self._invite_after
        if (self._fetch_due and not expedited) or (self.records and not self._crowded()):
            return
        if self._fetch_due and self._fetch_timer is not None:
            self._fetch_timer.cancel()
        self._fetch_due = True
        if self.invited:
            pressure = min(2., max(1., len(self.peers)/20))
            jitter = self.ctx.random().uniform(1.6, 6. + min(5, len(self.peers)/4))*pressure
            if expedited:
                self._invite_after = now+18.
                jitter = self.ctx.random().uniform(.11, .48)
        else:
            pressure = min(3.,max(1.,len(self.peers)/14)) if self.economy else 1.
            jitter = self.ctx.random().uniform(.8, 4. + min(6, len(self.peers)/4))*pressure
        hold = self._last_fetch + 16*self.scale*pressure - now
        if self._crowded():
            # After the first record, bound pulls by the same long period
            # as an ordinary query. Do not turn reduced data traffic into a
            # high-rate stream of small requests.
            hold = self._last_fetch+(max(240,self.interval) if self.records else 40)*self.scale-now
            jitter = self.ctx.random().uniform(2.,28.)
        self._fetch_timer = self.ctx.call_later(max(0., hold) + jitter*self.scale, self._fetch)

    def _fetch(self):
        self._fetch_timer = None
        self._fetch_due = False
        now = self.ctx.now()
        if self.records and not self._crowded():
            return
        possible = [a for a in self._offer if a in self.peers and a not in self.asked
                    and now-self.peers[a].heard <= 32 and self._missing(a)]
        if not possible:
            return
        peer = max(possible, key=lambda a: self.peers[a].rssi - (now-self.peers[a].heard)/2
                   - (15 if now-self.last_poll.get(a,-math.inf)<30 else 0))
        self._last_fetch = now
        xid = self._id()
        if self._wire(peer, W.FETCH, xid, _FETCH.pack(self.desk, self._offer[peer]), "map_fetch"):
            self.asked[peer] = (xid, now+8., self.desk)
            _keep(self.last_poll, peer, now, 256)
        self._schedule_fetch()

    def _answer_fetch(self, prev, xid, payload, rssi):
        # The token is just a lookup hint. The entire returned point still
        # needs the origin signature, freshness and the usual exchange ID.
        if len(payload) != _FETCH.size:
            raise ValueError("invalid fetch length")
        desk, token = _FETCH.unpack(payload)
        now = self.ctx.now()
        if desk not in self.book.desk_id or not any(token) or self._last_answer.get(prev,0) > now:
            raise ValueError("invalid or excessive fetch")
        _keep(self._last_answer, prev, now+3., MAX_RECENT)
        self._remember_peer(prev, rssi)
        for p, raw in reversed(self.records.values()):
            if p.src != prev and raw[-4:] == token and 0 <= int(self.wall())-p.at < W.TTL:
                self._wire(prev, W.ANSWER, xid, self._control(desk, prev)+raw, "map_delta")
                return

    def _request_later(self):
        # A burst of offers cannot solicit one reply per event. Coalesce
        # requests and add a hold-down, including if a peer is no longer there.
        if self.records and self._defer_background():
            return
        now = self.ctx.now()
        gap = 35 if not self.records else 120
        if self.paced:
            gap = min(240, (40 if not self.records else 155) * self.scale)
        if self.quiet:
            # The first record matters more than another record during
            # congestion. Fall back to the scheduled inventory exchanges.
            if len(self.records)>=2:
                return
            gap = 59 if not self.records else 240
        if now-self._last_request < gap or now-self._last_vector < (6 if not self.records else 50):
            return
        self._last_request = now
        self._schedule(self.ctx.random().uniform(1.5, 11.+min(len(self.peers), 18)))

    def _publicize(self, token):
        # A new observation changes the next directed query, never sends
        # the point unsolicited. Suppress redundant turns in dense groups.
        now = self.ctx.now()
        if self._crowded() and self.addr != self.desk and not self.pending:
            return
        if self._defer_background() and len(self._offer) >= 2:
            return
        if self.quiet and len(self.records)>1 and not self.pending:
            return
        if (now-self._last_change < (245 if self.paced else 120) or
                sum(t == token for t in self._offer.values()) > (1 if self.paced else 2)):
            return
        self._last_change = now
        if self.invited and len(self.records)==1:
            self._schedule(max(self.ctx.random().uniform(.2, 1.2), 2.+self._last_vector-now))
            return
        delay = (self.ctx.random().uniform(.8, 4.5) if self.quick_fetch and len(self.records)==1
                 else self.ctx.random().uniform(2., 12.))
        floor = min(self.interval, 65*self.scale) if self.paced and len(self.records)>1 else 6.
        self._schedule(max(delay, floor+self._last_vector-now))

    def _choose(self, focus):
        now = self.ctx.now()
        rng = self.ctx.random()
        eligible = lambda n: (n != self.addr and n not in self.asked and
                              now-self.last_poll.get(n, -math.inf) >= 4.)
        # Rare cross-district rendezvous allow people who have moved to
        # encounter a different cluster. No call to neighbours() or GPS here.
        if self._turn <= len(self.seeds) and eligible(self.seeds[self._turn-1]):
            return self.seeds[self._turn-1]
        if self.invited and len(self.records)==1:
            # Ask a single recently heard neighbour that has not advertised a
            # report. Favour moderate link margin and a recent reception.
            candidates = [n for n, ref in self.peers.items() if n not in self._offer
                          and now-ref.heard <= 45. and eligible(n)]
            if candidates:
                def cost(n):
                    ref = self.peers[n]
                    return abs(ref.rssi-self.sensitivity-9) + (now-ref.heard)/6
                return min(candidates, key=cost)
        if self.listen:
            tags = {raw[-4:] for _, raw in self.records.values()}
            interested = [a for a, t in self._offer.items()
                          if t not in tags and a in self.peers and eligible(a)]
            if interested:
                if self.paced:
                    return max(interested, key=lambda a: self.peers[a].rssi - (now-self.peers[a].heard)/3)
                return max(interested, key=lambda a: self.peers[a].heard)
            if not self.responsive and self._turn % 2 and eligible(focus):
                return focus
            active = [a for a in self.peers if eligible(a)]
            if active:
                return rng.choice(active)
        if (self._turn == 1 or self._turn % (4 if self.pending else 9) == 0) and eligible(focus):
            return focus
        if self._turn % 5 == 0 and len(self._pool)+1 < len(self.book.members):
            n = rng.choice(self.book.addresses)
            if eligible(n):
                return n
        if self._turn % 3 != 0:
            fresh = [a for a in self.tips if eligible(a)]
            if fresh:
                return rng.choice(fresh)
        if self._turn % 3 == 0:
            active = [a for a in self.peers if eligible(a)]
            if active:
                return min(active, key=lambda a: self.last_poll.get(a, -math.inf))
        for _ in range(min(32, len(self._pool))):
            a = self._pool[self._cursor]
            self._cursor = (self._cursor+1) % len(self._pool)
            if eligible(a):
                return a
        if len(self._pool) < 2:
            n = rng.choice(self.book.addresses)
            if eligible(n):
                return n
        return None

    def _poll(self):
        self._poll_timer = None
        self._evict()
        if self._crowded() and self.desk!=self.addr and not self.pending:
            # Many directly reachable desks already provide local routing
            # beacons. Use an encrypted pull instead of a fresh public vector.
            self._schedule(self.ctx.random().uniform(75.,115.))
            return
        if self.economy and self.desk != self.addr and not self.pending:
            if self._skipped < 2 and self._defer_background() and self.ctx.now()-self._last_change > 30:
                self._skipped += 1
                self._schedule(self.interval*self.ctx.random().uniform(.75, 1.05))
                return
            # Other stations with the same report keep advertising it.
            # Skip at most two regular turns. Never suppress the first
            # local offer or a pending delivery. Wake on new information.
            same = sum(not self._missing(n) for n in self._offer if n in self.peers)
            unchanged = (len(self.records)==1 and same>=3 and same==len(self._offer)
                         and self.ctx.now()-self._last_change>45.)
            congested = len(self.peers)>24 and self.ctx.now()-self._last_change>45.
            if self._skipped < 2 and (unchanged or congested):
                self._skipped += 1
                self._schedule(self.interval*self.ctx.random().uniform(.83,1.17))
                return
        self._skipped = 0
        self._turn += 1
        focus = next((o.point.dest for o in self.pending.values()), self._ad_desk or self.desk)
        self._ad_desk = None
        if self.addr == self.desk:
            focus = self.desk
        peer = self._choose(focus)
        if peer is not None:
            xid = self._id()
            bits = 0
            for _, raw in self.records.values():
                bits |= _mark(raw, xid)
            body = self._control(focus, peer) + bits.to_bytes(INV_BYTES, "big")
            if self.listen:
                token = next(reversed(self.records.values()))[1][-4:] if self.records else bytes(4)
                body = body[:-INV_BYTES]+token+body[-INV_BYTES:]+self._extras(focus,peer)
            kind = W.VECTOR if self.listen else W.ASK
            if self._wire(peer, kind, xid, body, "map_vector" if self.listen else "map_poll"):
                now = self.ctx.now()
                self._last_vector = now
                self.asked[peer] = (xid, now+8., focus)
                _keep(self.last_poll, peer, now, 256)
        if self.listen:
            base = min(24.*(self.scale if self.paced else 1.), self.interval) if self.desk == self.addr else self.interval
            if self.quiet and self.desk==self.addr:
                base=min(self.interval, 24.+min(len(self.peers),26))
                if self._crowded():
                    base=min(self.interval,55.)
        else:
            base = min(30., self.interval) if self.pending else self.interval
        self._schedule(base*self.ctx.random().uniform(.83, 1.17))

    def _accept(self, point, raw, hops):
        key = point.key
        if key in self.records:
            if self.records[key][1] != raw:
                raise ValueError("conflicting report")
            return False
        if sum(p.src == point.src for p, _ in self.records.values()) >= MAX_EVENTS_PER_ORIGIN:
            victim = next((k for k, (p, _) in self.records.items()
                           if p.src == point.src and k not in self.pending and p.at < point.at), None)
            if not victim:
                raise ValueError("map source quota")
            del self.records[victim]
            self._birth.pop(victim)
        if len(self.records) >= W.MAX_ROWS:
            victim = min((k for k in self.records if k not in self.pending),
                         key=lambda k: self.records[k][0].at)
            if self.records[victim][0].at > point.at and point.src != self.addr:
                raise ValueError("older than the map window")
            del self.records[victim]
            self._birth.pop(victim)
        self.records[key] = point, raw
        self._birth[key] = self.ctx.now()
        if self.listen and self.responsive:
            self._publicize(raw[-4:])
        if point.src != self.addr:
            self.ctx.deliver(Delivery(point.src, self.addr, point.nonce, point.text(), hops))
        self.stats["unique"] += 1
        return True

    def snapshot(self):
        self._evict()
        return sorted((p for p, _ in self.records.values()), key=lambda p: -p.at)

    def submit(self, p: W.Point):
        now = self.ctx.now()
        self._evict()
        if self.accounting_fault:
            raise ValueError("map transmissions disabled after accounting fault")
        p.validate(self.book, int(self.wall()), lifetime=30)
        if (p.src != self.addr or p.key in self.records or p.nonce in self._recent or
                len(self.pending) >= MAX_PENDING or now-self._last_post < 20):
            raise ValueError("invalid, repeated or excessive map submission")
        raw = p.signed(self.identity, self.book)
        self._accept(p, raw, 0)
        self._last_post = now
        _keep(self._recent, p.nonce, now+W.TTL, MAX_RECENT)
        if p.dest == self.addr:
            return "local"
        self.pending[p.key] = _Outgoing(p, raw, now, now)
        self.ctx.call_later(self.ctx.random().uniform(.05, .55), self._wake)
        if not self.listen:
            self._schedule(self.ctx.random().uniform(5., 12.))
        return "queued"

    def send(self, dest, payload):
        # No implicit compatibility path for group data, retries or chat.
        raise ValueError("map mode accepts only authenticated map reports")

    def _wake(self):
        for out in list(self.pending.values()):
            if self.ctx.now() >= out.retry:
                self._try(out)

    def _select_attempt(self, out):
        """Select an eligible route or defer this attempt without charging it."""
        now = self.ctx.now()
        attempts = len(out.attempts)
        p = out.point
        paths = [path for path, _ in self._paths(p.dest)]
        # Try the registered destination on-air once even with an empty
        # table. Keep a copy and keep looking if the network is partitioned.
        path = next((r for r in paths if r != out.previous), paths[0] if paths else None)
        rank = 0
        if path is None:
            option = self._steer(p.dest, (), self.hop_limit+1)
            if option:
                next_radio, rank = option
                path = (self.addr, next_radio, p.dest)
                if path == out.previous and now-out.since < (30 if attempts == 1 else 95):
                    return None
            else:
                if attempts and now-out.since < (60 if attempts == 1 else 145):
                    return None
                path = (self.addr, p.dest)
        elif path == out.previous and now-out.since < (30 if attempts == 1 else 95):
            return None
        return path, rank

    def _try(self, out):
        now = self.ctx.now()
        attempts = len(out.attempts)
        if attempts >= MAX_SENDS or now-out.since >= MAX_WAIT:
            return
        p = out.point
        selected = self._select_attempt(out)
        if selected is None:
            return
        path, rank = selected
        xid = self._id()
        body = bytes([rank<<4 | attempts]) + W.pack_path(path) + out.signed
        errors=self.stats["send_error"]
        if not self._wire(path[1], W.REPORT, xid, body, "map_send" if not attempts else "map_retry", p):
            if self.stats["send_error"]!=errors:
                out.attempts[xid]=path
                out.previous=path
            out.retry = now+7.
            return
        out.attempts[xid] = path
        out.previous = path
        expected=rank+1 if rank else len(path)-1
        out.retry = now + max(5., 2.5*expected) + self.ctx.random().uniform(0, 3.)
        self._status("map_sent", out, hops=expected)

    def _routed(self, kind, prev, xid, body, rssi):
        if not body or (body[0]&15) >= MAX_SENDS:
            raise ValueError("invalid attempt")
        attempt,rank = body[0]&15,body[0]>>4
        path, payload = W.split_path(body[1:], self.book)
        if not 2 <= len(path) <= self.hop_limit+2 or self.addr not in path or path[-1] not in self.book.desk_id:
            raise ValueError("invalid route")
        idx = path.index(self.addr)
        if rank and (not self.gradient or kind!=W.REPORT or idx!=len(path)-2 or
                     idx+rank>self.hop_limit+1):
            raise ValueError("invalid decreasing route")
        direction = 1 if kind == W.REPORT else -1
        at = idx-direction
        if not 0 <= at < len(path) or path[at] != prev:
            raise ValueError("wrong previous hop")
        context = self.book.domain + xid.to_bytes(4,"big") + body[:len(body)-len(payload)]
        if kind == W.REPORT:
            point = W.Point.verified(payload, self.book, int(self.wall()))
            if (point.src, point.dest) != (path[0], path[-1]):
                raise ValueError("wrong source or desk")
            tag = hashlib.sha256(payload).digest()[:16]
            if (tag, attempt, kind) in self.forwarded:
                return
            self._accept(point, payload, idx)
        else:
            if len(payload) != 80:
                raise ValueError("receipt length")
            tag = payload[:16]
            Identity.verify_map(self.book.members[path[-1]].ed, b"receipt", context+tag, payload[16:])
            if (tag, attempt, kind) in self.forwarded:
                return
        self._remember_peer(prev, rssi)
        _keep(self.forwarded, (tag, attempt, kind), self.ctx.now()+W.TTL, MAX_RECENT)
        if kind == W.REPORT and idx == len(path)-1:
            self.on_event("map_desk", dict(msg_id=point.nonce, src=point.src, hops=idx))
            signature = self.identity.sign_map(b"receipt", context+tag)
            self._wire(prev, W.RECEIPT, xid, body[:-len(payload)]+tag+signature, "map_ack")
            self.stats["at_desk"] += 1
        elif kind == W.RECEIPT and idx == 0:
            for key, out in list(self.pending.items()):
                initial = out.attempts.get(xid)
                if (initial and initial[:2] == path[:2] and initial[-1] == path[-1] and
                        self.ctx.now()-out.since < MAX_WAIT and
                        hashlib.sha256(out.signed).digest()[:16] == tag):
                    del self.pending[key]
                    self._status("map_delivered", out, hops=len(path)-1)
                    self.stats["confirmed"] += 1
                    break
        elif kind == W.REPORT and self._relay_report(path, idx, attempt, rank, xid, point, payload):
            pass
        else:
            if rank:
                paths=self._paths(path[-1],path[:idx])
                if paths and len(paths[0][0])-1<=rank:
                    path=path[:idx]+paths[0][0]
                    rank=0
                else:
                    option=self._steer(path[-1],path[:idx+1],rank)
                    if not option:
                        self.stats["gradient_stale"]+=1
                        return
                    peer,rank=option
                    path=path[:idx+1]+(peer,path[-1])
                body=bytes([rank<<4 | attempt])+W.pack_path(path)+payload
                self.stats["gradient_forward"]+=1
            elif kind == W.REPORT and self.responsive:
                # Repair a stale suffix without replicating the report. A
                # destination signs the actual route for the reverse receipt.
                old = self.peers.get(path[idx+1])
                options = self._paths(path[-1], path[:idx])
                if options:
                    tail, _ = options[0]
                    fresh = self.peers[tail[1]]
                    if (len(tail) <= len(path)-idx and
                            (len(tail) < len(path)-idx or old is None or fresh.heard > old.heard+10)):
                        path = path[:idx]+tail
                        body = bytes([attempt])+W.pack_path(path)+payload
                        self.stats["repairs"] += 1
            self._wire(path[idx+direction], kind, xid, body,
                       "map_forward" if kind == W.REPORT else "map_ack_return",
                       point if kind == W.REPORT else None)
        self._wake()

    def _relay_report(self, path, idx, attempt, rank, xid, point, payload):
        """An optional forwarding policy can take ownership after verification."""
        return False

    def on_receive(self, raw, rssi):
        try:
            kind, prev, stamp, xid, target, body = W.unseal(
                raw, self.identity, self.book, self.addr, int(self.wall()), self.listen)
            key = kind, prev, stamp, xid
            if key in self.replay:
                self.stats["duplicate"] += 1
                return
            _keep(self.replay, key, self.ctx.now()+W.WIRE_TTL+W.CLOCK_SKEW, MAX_RECENT)
            if kind == W.FETCH:
                self._answer_fetch(prev, xid, body, rssi)
            elif kind in (W.ASK, W.ANSWER, W.VECTOR):
                self._exchange(kind, prev, xid, target, body, rssi, stamp)
            else:
                self._routed(kind, prev, xid, body, rssi)
        except CryptoError:
            self.stats["rejected"] += 1
