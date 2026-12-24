"""BLE transport for the incident-only mode. No ordinary outbox, chat or RF fallback."""
from __future__ import annotations

import json
import os
import re
from collections import OrderedDict

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import bleproto as B, mapwire as W
from .directory import node_frames
from .identity import CryptoError
from .maproute import LINK_LIFE


def phone_aad(addr: int, boot: str, role: str):
    return f"ADPHONE-BLE1|{addr}|{boot}|{role}".encode("ascii")


def lock_phone(key, aad, data):
    iv = os.urandom(12)
    return W.PHONE + (iv+AESGCM(key).encrypt(iv, data, aad)).hex().encode("ascii")


def unlock_phone(key, aad, data):
    if not data.startswith(W.PHONE) or not 62 <= len(data) <= 384:
        raise ValueError("invalid phone message")
    raw = bytes.fromhex(data[len(W.PHONE):].decode("ascii"))
    if W.PHONE + raw.hex().encode("ascii") != data:
        raise ValueError("noncanonical message")
    return AESGCM(key).decrypt(raw[:12], raw[12:], aad)


class MapGateway:
    """All connected clients need the station-specific, off-radio pairing secret."""
    def __init__(self, ctx, router, key, notify, boot=None):
        if len(key) != 32 or not any(key):
            raise ValueError("invalid local map key")
        self.ctx, self.router, self.key, self.notify = ctx, router, key, notify
        self.addr = ctx.address
        self.boot = boot or os.urandom(12).hex()
        self._up = phone_aad(self.addr, self.boot, "up")
        self._down = phone_aad(self.addr, self.boot, "down")
        self._reasm = B.Reassembler()
        self._last_hello = self._last_nodes = self._last_error = -1e9
        self.status = OrderedDict()
        self._syncs = OrderedDict()
        self._last_sync = -1e9
        self._last_routes = -1e9
        self._lookups = OrderedDict()
        self._last_lookup = -1e9

    def start(self):
        pass

    def _send(self, frame):
        for chunk in B.chunk(frame.encode()):
            self.notify(chunk)

    def _locked(self, data):
        self._send(B.Frame(B.KIND_MSG, 0, self.addr, self.addr, lock_phone(self.key, self._down, data)))

    def _nodes(self, request):
        now = self.ctx.now()
        r = self.router
        if now-self._last_nodes < 1:
            return
        self._last_nodes = now
        contacts = (r.desk,) if r.desk != self.addr else ()
        rows = []
        for addr in sorted(set(contacts) | set(r.peers)):
            peer = r.peers.get(addr)
            age = int(now-peer.heard) if peer else None
            # Generic directory frames predate pairing. Keep roster labels
            # in encrypted lookups only, even on a shared BLE peripheral.
            rows.append(dict(addr=addr, name="", known=True, heard_sec=age,
                             seen_sec=age, direct_sec=age, t_ok=75))
        for frame in node_frames(self.addr, rows, contacts, request):
            self._send(frame)
        self._choice()

    def _choice(self):
        r = self.router
        route = r.closest()
        dest, links = (route[-1], len(route)-1) if route else (0, 0)
        self._locked(f"CHOICE|{dest}|{links}|{int(r.wall())}".encode())
        self._meter()

    def _tx_stop(self):
        # No ledger path, exception text or location is exposed. The existing
        # phone envelope binds the authenticated notice to this station/boot.
        if getattr(self.router, "accounting_fault", False):
            self._locked(f"TXSTOP|1|{self.addr}|ledger".encode())

    def _meter(self):
        # Local counters only. Reading them never transmits a radio packet
        # and reveals no list of neighbours or locations to the phone.
        r, now = self.router, self.ctx.now()
        self._tx_stop()  # repeat after SYNC or a local read if the event was missed
        used = int(r.byte_window.used(now))
        contacts = sum(now-ref.heard <= LINK_LIFE for ref in r.peers.values())
        count = sum(p.src != self.addr for p in r.snapshot())
        self._locked((f"MSUM|{int(r.wall())}|{used}|{r.byte_budget}|{contacts}|"
                      f"{len(r.pending)}|{count}").encode())

    def _cache(self, proof, cursor):
        # Sort by the immutable report identity, not offsets that change
        # when a new report arrives. Only authenticated local BLE traffic.
        if not self._new_request(proof):
            return
        def sort_key(p):
            return p.at, p.src, p.nonce
        cutoff = None
        if cursor != b"0":
            stamp,src,nonce = cursor.split(b".")
            cutoff = (int(stamp),int(src),int(nonce,16))
        items = sorted((p for p in self.router.snapshot() if p.src != self.addr and
                        (cutoff is None or sort_key(p)<cutoff)), key=sort_key, reverse=True)
        page = items[:12]
        for p in page:
            self._locked(p.text())
        next_key = "0"
        if len(items)>len(page):
            end = page[-1]
            next_key = f"{end.at}.{end.src}.{end.nonce:08x}"
        self._meter()
        self._locked(b"PAGE|"+proof+f"|{int(self.router.wall())}|{len(page)}|{next_key}".encode())

    def _lookup(self, dest, token):
        # Only the paired phone can request an entry. This never probes the
        # air or changes the assigned desk. Bind a manual choice to its own
        # short-lived phone challenge, distinct from the suggested alternate.
        now, r = self.ctx.now(), self.router
        if not W.address(dest) or now-self._last_lookup < .5 or token in self._lookups:
            return
        self._last_lookup = now
        exists = dest in r.book.desk_id
        route = r.route_for(dest) if exists else None
        links = len(route)-1 if route else (-1 if exists else -2)
        name = r.book.members[dest].name.replace("|", " ") if exists else ""
        self._lookups[token] = (dest if exists else None, now+60)
        while len(self._lookups)>16:
            self._lookups.popitem(last=False)
        header = f"DESK|{dest}|{links}|{int(r.wall())}|".encode()
        self._locked(header+token+b"|"+name.encode("utf8"))

    def _hello(self):
        now, r = self.ctx.now(), self.router
        if now-self._last_hello < 1:
            return
        self._last_hello = now
        info = dict(addr=self.addr, name="",
                    routing="map", node_pages=1, group=False, last_seq=0, hop_limit=r.hop_limit,
                    map_desk=r.desk, map_boot=self.boot, map_listen=r.listen,
                    contact_stations=[r.desk] if r.desk != self.addr else [])
        self._send(B.Frame(B.KIND_INFO, src=self.addr,
                           payload=json.dumps(info, ensure_ascii=False).encode("utf8")))
        self._last_nodes = -1e9
        self._nodes(0)

    def _new_request(self, proof, *, routes=False):
        now = self.ctx.now()
        if now-(self._last_routes if routes else self._last_sync) < 2 or proof in self._syncs:
            return False
        if routes:
            self._last_routes = now
        else:
            self._last_sync = now
        self._syncs[proof] = now
        while len(self._syncs) > 64:
            self._syncs.popitem(last=False)
        return True

    def _routes(self, proof):
        """Read the assigned desk and shortest known alternative at one instant.

        This transaction neither searches over the air nor changes an address.
        No coordinates, complete routing table or intermediate IDs are returned.
        """
        if not self._new_request(proof, routes=True):
            return
        r = self.router
        primary = r.route_for(r.desk)
        assigned = len(primary)-1 if primary else -1
        closest = r.closest()
        dest, links = (closest[-1], len(closest)-1) if closest else (0, 0)
        self._locked(b"ROUTES|"+proof+f"|{int(r.wall())}|{r.desk}|{assigned}|{dest}|{links}".encode())
        self._meter()

    def _sync(self, proof):
        # Answer an authenticated, unpredictable phone challenge. Do not send
        # the history on every unauthenticated GATT connection or HELLO.
        if not self._new_request(proof):
            return
        now, r = self.ctx.now(), self.router
        self._locked(f"READY|{self.addr}|{r.desk}|{int(r.wall())}|".encode()+proof)
        self._choice()
        for point in reversed([p for p in r.snapshot() if p.src != self.addr][:24]):
            self._locked(point.text())
        for value, until in list(self.status.values()):
            if now < until:
                self._locked(value)

    def _status(self, nonce, state, hops=0):
        data = f"ADMS|1|{nonce:08x}|{state}|{hops}|{int(self.router.wall())}".encode()
        if state != "refused":
            self.status[nonce] = (data, self.ctx.now()+W.TTL)
            self.status.move_to_end(nonce)
            while len(self.status) > 16:
                self.status.popitem(last=False)
        self._locked(data)

    def on_ble_write(self, data):
        if not B.is_chunk(data) or len(data) > 244:
            return
        try:
            got = self._reasm.add(bytes(data), self.ctx.now())
            if not got:
                return
            _, raw = got
            frame = B.Frame.decode(raw)
            if frame.kind == B.KIND_HELLO:
                B.parse_hello(frame)
                self._hello()
            elif frame.kind == B.KIND_NODES_REQ:
                self._nodes(frame.msg_id if frame.payload == b"\1" else 0)
            elif frame.kind == B.KIND_MSG and frame.dest == self.addr and frame.msg_id:
                plain = unlock_phone(self.key, self._up, frame.payload)
                if re.fullmatch(rb"SYNC\|[0-9a-f]{32}", plain):
                    self._sync(plain[5:])
                    return
                if re.fullmatch(rb"ROUTES\|[0-9a-f]{32}", plain):
                    self._routes(plain[7:])
                    return
                cached = re.fullmatch(rb"CACHE\|([0-9a-f]{32})\|(0|[1-9][0-9]{9}\.[1-9][0-9]{0,4}\.[0-9a-f]{8})",plain)
                if cached:
                    self._cache(cached[1],cached[2])
                    return
                query = re.fullmatch(rb"LOOKUP\|([1-9][0-9]{0,4})\|([0-9a-f]{32})",plain)
                if query:
                    self._lookup(int(query[1]),query[2])
                    return
                selected = re.fullmatch(rb"MAPTO\|([0-9a-f]{32})\|(.{1,80})",plain)
                if selected:
                    plain = selected[2]
                row = W.Point.from_phone(plain)
                if row.src != self.addr or not 0 < row.nonce < 2**32:
                    return
                try:
                    if selected:
                        desk, until = self._lookups.get(selected[1],(None,0))
                        if row.dest != desk or self.ctx.now() >= until:
                            raise ValueError("desk selection expired")
                    elif row.dest != self.router.desk:
                        # The sender must explicitly select the offered desk.
                        # Never silently switch a signed report to another.
                        route = self.router.closest()
                        if not route or route[-1] != row.dest:
                            raise ValueError("the choice is no longer current")
                    result = self.router.submit(row)
                    if selected:
                        self._lookups[selected[1]] = (None,0)
                except ValueError:
                    now = self.ctx.now()
                    # A replay must not replace an existing receipt.
                    if row.nonce in self.status:
                        return
                    if now-self._last_error >= 2:
                        self._last_error = now
                        self._status(row.nonce, "refused")
                    return
                self._status(row.nonce, result)
        except (B.ProtocolError, *CryptoError):
            # Never reply with the supplied text, coordinates or a detailed authentication error.
            return

    def on_deliver(self, d):
        if d.dest == self.addr and d.src != self.addr and d.payload.startswith(W.APP):
            self._locked(d.payload)

    def on_event(self, kind, info):
        if kind == "map_accounting_fault":
            self._tx_stop()
            return
        state = {"map_sent": "sent", "map_delivered": "received", "map_failed": "expired"}.get(kind)
        if state:
            self._status(info["msg_id"], state, info.get("hops", 0))
