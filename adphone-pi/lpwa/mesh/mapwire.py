"""Dedicated addressed incident frames. No automatic enrollment or key discovery."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from .identity import Identity
from .packet import MAX_PACKET

MAGIC = b"\xadM"
ASK, ANSWER, REPORT, RECEIPT = range(1, 5)
VECTOR = 5
FETCH = 6
HEADER = struct.Struct("!2sBHHII")  # discriminator, operation, last, next, time, exchange ID
POINT = struct.Struct("!HHIIBii")    # origin, mobile desk, ID, observation sec, kind, lat/lng E-4
SIGNED = POINT.size + 64
TTL = 900
CLOCK_SKEW = 5
WIRE_TTL = 45
MAX_LINKS = 11
MAX_ROWS = 128
MAX_ROSTER_BYTES = 20_000_000
KINDS = (1, 2, 3, 4, 5)  # flood, blocked road, fire, landslide, water supply
PHONE = b"ADMX1|"
APP = b"ADMP|1|"


def address(n):
    return type(n) is int and 0 < n < 65535


@dataclass(frozen=True)
class Member:
    addr: int
    desk: int
    ed: bytes
    dh: bytes
    name: str = ""


class Roster:
    """Offline roster. The expected digest must come from a trusted, separate source."""
    def __init__(self, members, domain: bytes):
        rows = {m.addr: m for m in members}
        if not (2 <= len(rows) <= 65534 and len(rows) == len(members) and len(domain) == 32):
            raise ValueError("invalid map roster size or duplicate address")
        desks = set()
        by_desk = {}
        for m in rows.values():
            if (not address(m.addr) or not address(m.desk) or m.desk not in rows or
                    rows[m.desk].desk != m.desk or not isinstance(m.name, str) or
                    len(m.name.encode()) > 48 or any(not c.isprintable() for c in m.name) or
                    len(m.ed) != 32 or len(m.dh) != 32 or not any(m.ed) or not any(m.dh)):
                raise ValueError("invalid map member or desk")
            desks.add(m.desk)
            by_desk.setdefault(m.desk, []).append(m.addr)
        if len({m.ed for m in members}) != len(rows) or len({m.dh for m in members}) != len(rows):
            raise ValueError("map identities must be unique")
        self.members = MappingProxyType(rows)
        self.desks = tuple(sorted(desks))
        self.desk_id = MappingProxyType({d:i for i,d in enumerate(self.desks)})
        self.districts = MappingProxyType({d: tuple(sorted(a)) for d, a in by_desk.items()})
        self.addresses = tuple(sorted(rows))
        self.domain = domain

    @classmethod
    def load(cls, path: str, expected: str):
        if not re.fullmatch("[0-9a-f]{64}", expected) or Path(path).stat().st_size > MAX_ROSTER_BYTES:
            raise ValueError("a pinned SHA-256 digest of the verified map roster is required")
        raw = Path(path).read_bytes()
        digest = hashlib.sha256(raw).digest()
        if not hmac.compare_digest(digest.hex(), expected):
            raise ValueError("map roster differs from the pinned file")
        records = json.loads(raw.decode("utf8"))
        if (not isinstance(records,dict) or records.get("version") != 1 or
                not isinstance(records.get("members"),list)):
            raise ValueError("unsupported map roster")
        try:
            return cls([Member(m["addr"], m["desk"], bytes.fromhex(m["ed"]),
                               bytes.fromhex(m["dh"]), m.get("name", "")) for m in records["members"]], digest)
        except (AttributeError,KeyError,TypeError) as exc:
            raise ValueError("malformed map roster") from exc

    def check_self(self, addr: int, identity: Identity):
        member = self.members.get(addr)
        if not member or (member.ed, member.dh) != (identity.ed_pub, identity.dh_pub):
            raise ValueError("radio address or key does not match the installed map roster")
        return member


@dataclass(frozen=True)
class Point:
    src: int
    dest: int
    nonce: int
    at: int
    kind: int
    lat: int
    lng: int

    @property
    def key(self):
        return self.src, self.nonce, self.at

    def pack(self):
        return POINT.pack(self.src, self.dest, self.nonce, self.at, self.kind, self.lat, self.lng)

    def validate(self, book: Roster, now: int, lifetime=TTL):
        if (self.src not in book.members or self.dest not in book.desk_id or
                not 0 < self.nonce < 2**32 or not 1_000_000_000 <= self.at < 2**32 or
                not -CLOCK_SKEW <= now - self.at < lifetime or self.kind not in KINDS or
                not -890000 < self.lat < 890000 or not -1800000 < self.lng < 1800000):
            raise ValueError("invalid incident, desk, clock or bounds")

    def text(self):
        return APP + (f"{self.src}|{self.dest}|{self.nonce:08x}|{self.at}|"
                      f"{self.kind}|{self.lat}|{self.lng}").encode("ascii")

    @classmethod
    def from_phone(cls, data: bytes):
        if len(data) > 80:
            raise ValueError("oversize record")
        parts = data.split(b"|")
        if len(parts) != 9 or not data.startswith(APP):
            raise ValueError("not a map report")
        row = cls(int(parts[2]), int(parts[3]), int(parts[4], 16),
                  int(parts[5]), int(parts[6]), int(parts[7]), int(parts[8]))
        if row.text() != data:
            raise ValueError("non-canonical incident")
        return row

    def signed(self, ident: Identity, book: Roster):
        raw = self.pack()
        return raw + ident.sign_map(b"point", book.domain + raw)

    @classmethod
    def verified(cls, payload: bytes, book: Roster, now: int):
        if len(payload) != SIGNED:
            raise ValueError("wrong point size")
        raw = payload[:POINT.size]
        row = cls(*POINT.unpack(raw))
        row.validate(book, now)
        Identity.verify_map(book.members[row.src].ed, b"point", book.domain + raw, payload[POINT.size:])
        return row


def pack_path(nodes):
    if not 1 <= len(nodes) <= MAX_LINKS + 1:
        raise ValueError("path size")
    return bytes([len(nodes)]) + struct.pack(f"!{len(nodes)}H", *nodes)


def split_path(data: bytes, book: Roster):
    if not data or not 1 <= data[0] <= MAX_LINKS + 1 or len(data) < 1 + 2*data[0]:
        raise ValueError("invalid route")
    nodes = struct.unpack_from(f"!{data[0]}H", data, 1)
    if len(set(nodes)) != len(nodes) or any(n not in book.members for n in nodes):
        raise ValueError("unknown or repeated station")
    return nodes, data[1 + 2*data[0]:]


def seal(ident, book, kind, src, peer, stamp, xid, payload):
    if peer == src or peer not in book.members or kind not in (ASK, ANSWER, REPORT, RECEIPT, VECTOR, FETCH):
        raise ValueError("not an addressed map packet")
    head = HEADER.pack(MAGIC, kind, src, peer, stamp, xid)
    if kind == VECTOR:
        # Visible to local receivers in monitor mode. Never put a report or
        # coordinates here. The vector is a direct request to a single peer.
        packet = head + payload + ident.sign_map(b"route", book.domain + head + payload)
    else:
        packet = head + ident.seal_data(b"ADPHONE-LINK-1" + book.domain + head, payload, book.members[peer].dh)
    if len(packet) > MAX_PACKET:
        raise ValueError("map frames cannot be fragmented")
    return packet


def unseal(raw, ident, book, own, now, listen=False):
    if not HEADER.size + 28 <= len(raw) <= MAX_PACKET:
        raise ValueError("map length")
    head = raw[:HEADER.size]
    magic, kind, prev, dest, stamp, xid = HEADER.unpack(head)
    if (magic != MAGIC or (dest != own and not (listen and kind == VECTOR)) or
            prev == own or prev == dest or dest not in book.members or prev not in book.members or
            kind not in (ASK, ANSWER, REPORT, RECEIPT, VECTOR, FETCH) or not -CLOCK_SKEW <= now-stamp < WIRE_TTL):
        raise ValueError("unsolicited or expired frame")
    if kind == VECTOR:
        if len(raw) < HEADER.size+64:
            raise ValueError("short route signature")
        ident.verify_map(book.members[prev].ed, b"route", book.domain + raw[:-64], raw[-64:])
        payload = raw[HEADER.size:-64]
    else:
        payload = ident.open_data(b"ADPHONE-LINK-1" + book.domain + head, raw[HEADER.size:], book.members[prev].dh)
    return kind, prev, stamp, xid, dest, payload
