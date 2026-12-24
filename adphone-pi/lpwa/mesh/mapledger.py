"""Optional, crash-conservative accounting for one map radio.

One SQLite commit BEFORE each UART handoff. No coordinates, messages, keys,
peers or wall timestamps. The moving windows advance only while the router
is alive. A power loss cannot manufacture time by changing the UTC clock.
This is admission accounting, not a measurement of actual RF start/duration.
"""
from __future__ import annotations

import math
import os
import secrets
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .mapwire import address

US = 1_000_000
HOUR = 3600*US
MAX_ROWS = 32_768
VERSION = 1


class LedgerError(ValueError):
    """Never fall back to volatile accounting on an I/O or ownership error."""


class RadioLedger:
    def __init__(self, directory, addr):
        if not address(addr):
            raise LedgerError("invalid radio address")
        self.addr = addr
        self.path = Path(directory).absolute() / "map-admission.sqlite3"
        self._owner = None
        self._at = self._base = self._last = None

    @contextmanager
    def _transaction(self, read_only=False):
        mode = "ro" if read_only else "rw"
        try:
            if not self.path.is_file() or self.path.is_symlink():
                raise LedgerError("admission ledger missing")
            uri = self.path.as_uri()+"?mode="+mode
            with closing(sqlite3.connect(uri, timeout=.15, uri=True, isolation_level=None)) as db:
                db.execute("PRAGMA trusted_schema = OFF")
                if not read_only:
                    db.execute("PRAGMA synchronous = FULL")
                    if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                        raise LedgerError("invalid journal mode")
                db.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
                yield db
                db.commit()
        except (sqlite3.Error, OverflowError, OSError) as e:
            raise LedgerError("cannot verify or commit admission ledger") from e

    def initialize(self):
        # Separate, explicit, create-only operation for an unused radio. A
        # failed creation leaves a visible fault, never an automatic reset.
        os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with self._transaction() as db:
            db.execute("CREATE TABLE info (version INTEGER, station INTEGER, owner BLOB,"
                       "stamp INTEGER, entries INTEGER)")
            db.execute("INSERT INTO info VALUES (?, ?, ?, 0, 0)",
                       (VERSION, self.addr, secrets.token_bytes(16)))
            db.execute("CREATE TABLE charges (stamp INTEGER, cost INTEGER, size INTEGER)")

    def _read(self, db):
        if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
            raise LedgerError("unhealthy admission ledger")
        info = db.execute("SELECT version, station, owner, stamp, entries FROM info LIMIT 2").fetchall()
        if len(info) != 1 or info[0][:2] != (VERSION, self.addr):
            raise LedgerError("wrong ledger version or station")
        owner, stamp, count = info[0][2:]
        if (type(stamp) is not int or stamp < 0 or type(owner) is not bytes or len(owner) != 16 or
                type(count) is not int or not 0 <= count <= MAX_ROWS):
            raise LedgerError("invalid admission metadata")
        rows = db.execute("SELECT stamp, cost, size FROM charges ORDER BY stamp LIMIT ?",
                          (MAX_ROWS+1,)).fetchall()
        if len(rows) != count or any(
                any(type(n) is not int for n in row) or not max(0, stamp-HOUR) <= row[0] <= stamp
                or not 1 <= row[1] <= 6*US or not 1 <= row[2] <= 200 for row in rows):
            raise LedgerError("invalid admission history")
        return stamp, rows

    def check(self):
        with self._transaction(read_only=True) as db:
            self._read(db)

    def start(self, now):
        if self._owner is not None or not math.isfinite(now):
            raise LedgerError("invalid start or already active")
        owner = secrets.token_bytes(16)
        with self._transaction() as db:
            stamp, rows = self._read(db)
            db.execute("UPDATE info SET owner=?", (owner,))
        self._owner = owner
        self._at, self._base, self._last = now, stamp, stamp
        # Round ages down so a borderline charge cannot disappear early.
        return [(now-max(0, stamp-t-1)/US, cost/US, size) for t, cost, size in rows]

    def reserve(self, now, cost, size):
        if (self._owner is None or not math.isfinite(now) or not 0 < cost <= 6
                or type(size) is not int or not 1 <= size <= 200):
            raise LedgerError("invalid admission or not started")
        elapsed = (now-self._at)*US
        if not 0 <= elapsed < 2**62:
            raise LedgerError("invalid monotonic time")
        stamp = self._base+math.floor(elapsed)
        if stamp < self._last:
            raise LedgerError("monotonic time regressed")
        with self._transaction() as db:
            meta = db.execute("SELECT version, station, owner, stamp, entries FROM info LIMIT 2").fetchall()
            count, = db.execute("SELECT count(*) FROM charges").fetchone()
            if meta != [(VERSION, self.addr, self._owner, self._last, count)]:
                raise LedgerError("ownership or history changed")
            removed = db.execute("DELETE FROM charges WHERE stamp < ?", (stamp-HOUR,)).rowcount
            if count-removed >= MAX_ROWS:
                raise LedgerError("admission ledger full")
            db.execute("INSERT INTO charges VALUES (?,?,?)", (stamp, math.ceil(cost*US), size))
            db.execute("UPDATE info SET stamp=?, entries=?", (stamp, count-removed+1))
        self._last = stamp
