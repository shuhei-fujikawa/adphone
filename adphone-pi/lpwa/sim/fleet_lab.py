"""Offline enrolment rehearsal. No devices, real settings or private keys on disk."""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from mesh.map_fleet import compare, read_checks
from mesh.mapwire import Roster
from .map_trial import make_book


def dump(row):
    return json.dumps(row, sort_keys=True, separators=(",",":"))+"\n"


def exercise(n=10000):
    if not 16<=n<=65534 or n%16:
        raise ValueError("use 16 radios per synthetic district")
    desks = n//16
    assigned = {i: n-desks+(i-1)%desks+1 if i<=n-desks else i for i in range(1,n+1)}
    # Build the synthetic test roster in memory exactly as in map_trial.
    identities, roster = make_book(assigned,107)
    records = [dict(addr=m.addr,desk=m.desk,ed=m.ed.hex(),dh=m.dh.hex(),name="")
               for m in roster.members.values()]
    raw = dump(dict(version=1,members=records)).encode("utf8")
    digest = hashlib.sha256(raw).hexdigest()
    del roster, records
    with tempfile.TemporaryDirectory() as tmp:
        file, checks = Path(tmp)/"roster.json", Path(tmp)/"checks.jsonl"
        file.write_bytes(raw)
        book = Roster.load(file,digest)
        for addr,identity in identities.items():
            book.check_self(addr,identity)
        del identities
        def record(a):
            return dict(schema="adphone-map-check/2",addr=a,desk=assigned[a],members=n,
                        roster_sha256=digest,sf=9,bw_hz=125000,rf_explicit=True,channel=0,power=13,rssi=1,
                        airtime_sec=180.,hardware_rx=65535,monitor=True,hop_limit=7,interval=240.,
                        paths="standard",bytes_per_minute=4096,quick_fetch=False,economy=False,dense=False,
                        invited=False,priority=False,service="dispatch",accounting="volatile",
                        offer_signal=False,hardware_checked=False)
        with checks.open("x",encoding="utf8",newline="\n") as f:
            for a in assigned:
                f.write(dump(record(a)))
        good = compare(book,read_checks(checks))
        def perturbed():
            # One missing desk, one duplicate, and three independent setting errors.
            for a in range(1,n):
                changes = {2:dict(sf=7),3:dict(roster_sha256="0"*64),4:dict(hardware_rx=4)}
                yield record(a)|changes.get(a,{})
            yield record(1)
        bad = compare(book,perturbed())
        if (not good["complete"] or not good["compatible_reviewed"] or good["hardware_checked"]
                or bad["missing_desks"]!=1 or bad["complete"] or bad["compatible_reviewed"]
                or bad["errors"]!={"duplicate_address":1,"roster_mismatch":1,
                                  "wrong_expected_rx":1,"mixed_modulation":1}):
            raise ValueError("fleet reconciliation changed")
        return dict(synthetic=True, members=n, desks=desks, roster_bytes=len(raw),
                    check_bytes=checks.stat().st_size, compatible=good, inconsistent=bad)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",required=True,type=Path)
    args = cli.parse_args()
    result = exercise()
    with args.out.open("x",encoding="utf8",newline="\n") as stream:
        stream.write(dump(result))
    print(dump(result))
