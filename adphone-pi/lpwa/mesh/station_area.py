"""Transient, coarse BLE contact reports. No positions are passed to the router."""
from __future__ import annotations

import re
from collections import OrderedDict

PREFIX = b"ADST|"
MAX_AGE = 240
MIN_INTERVAL = 120
LIMIT = 1024
REPLAY = 32
_PATTERN = re.compile(rb"ADST\|1\|[0-9a-f]{8}\|([1-9][0-9]{9})\|(0|[1-9][0-9]{0,4})\|"
                      rb"(-?[0-9]{1,6}),(-?[0-9]{1,5})\|([LA])")


def timestamp(payload: bytes, src: int) -> int | None:
    if len(payload) > 56 or not 0 <= src < 65535:
        return None
    m = _PATTERN.fullmatch(payload)
    if not m or int(m[2]) != src:
        return None
    x, y = int(m[3]), int(m[4])
    if not (-180000 <= x < 180000 and -89000 <= y < 89000):
        return None
    if str(x).encode() != m[3] or str(y).encode() != m[4]:
        return None
    return int(m[1])


class StationAreas:
    """At most one record per radio. Expire on monotonic time even without an RTC.

    The phone also checks the observation timestamp against its own clock. A
    reconnect must not refresh the measurement or advance the normal inbox ID.
    """

    def __init__(self):
        self._items: OrderedDict[int, tuple[float, int, bytes | None]] = OrderedDict()

    def expire(self, now: float):
        while self._items and now - next(iter(self._items.values()))[0] >= MAX_AGE:
            self._items.popitem(last=False)

    def observe(self, src: int, payload: bytes, now: float) -> bool:
        self.expire(now)
        at = timestamp(payload, src)
        if at is None:
            return False
        old = self._items.get(src)
        if old:
            received, old_at, before = old
            if old_at > at:
                return False
            if old_at == at:
                if before is None or before == payload:
                    return False
                if before.split(b"|")[5] != payload.split(b"|")[5]:
                    # Notify connected phones of the contradiction, then hide
                    # both locations from new arrivals until a newer sample.
                    self._items[src] = (received, at, None)
                    return True
                if before.endswith(b"|A") or payload.endswith(b"|L"):
                    return False
                self._items[src] = (received, at, payload)
                return True
        self._items[src] = (now, at, payload)
        self._items.move_to_end(src)
        if len(self._items) > LIMIT:
            self._items.popitem(last=False)
        return True

    def latest(self, now: float):
        self.expire(now)
        rows = [(src, payload) for src, (_, _, payload) in self._items.items() if payload is not None]
        return rows[-REPLAY:]
