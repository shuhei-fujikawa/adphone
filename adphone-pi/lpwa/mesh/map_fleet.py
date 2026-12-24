"""Compare versioned, non-secret station check results against a pinned public roster.

A negative result means the profiles need review. Even a complete set of
consistent self-reports cannot establish hardware state, coverage or safety.
No network access, GPIO, serial port or BLE. Never load station secrets here.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path

from .mapwire import Roster, address

FIELDS = frozenset("""
schema addr desk members roster_sha256 sf bw_hz rf_explicit channel power rssi
airtime_sec hardware_rx monitor hop_limit interval paths bytes_per_minute
quick_fetch economy dense invited priority service accounting offer_signal hardware_checked
""".split())
MAX_LINE = 4096


def _unique(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("duplicate check field")
    return row


def read_checks(path):
    with path.open("rb") as f:
        while data := f.readline(MAX_LINE+1):
            if len(data)>MAX_LINE:
                raise ValueError("oversized check")
            yield json.loads(data.decode("utf-8"), object_pairs_hook=_unique)


def valid(row):
    if type(row) is not dict or row.keys() != FIELDS:
        return False
    flags = ("rf_explicit","monitor","quick_fetch","economy","dense","invited","priority","offer_signal")
    integers = ("members","sf","bw_hz","channel","hardware_rx","hop_limit","bytes_per_minute")
    if (any(type(row[k]) is not bool for k in flags) or
            any(type(row[k]) is not int for k in integers) or
            any(type(row[k]) not in (int,float) or not math.isfinite(row[k])
                for k in ("airtime_sec","interval")) or
            any(row[k] is not None and type(row[k]) is not int for k in ("power","rssi"))):
        return False
    return (row["schema"] == "adphone-map-check/2" and row["hardware_checked"] is False and
            address(row["addr"]) and address(row["desk"]) and
            row["paths"] in ("standard","alternates","compact","distances") and
            row["service"] in ("standard","dispatch","community","contact","notice","carry","recall") and
            row["accounting"] in ("volatile","durable") and
            0 <= row["hop_limit"] <= 10 and 5 <= row["interval"] <= 300 and
            512 <= row["bytes_per_minute"] <= 65536 and 0 < row["airtime_sec"] <= 360 and
            row["power"] in (None,0,7,13) and row["rssi"] in (None,0,1) and
            (not row["rf_explicit"] or (row["power"] is not None and row["rssi"] is not None)))


def compare(book, rows):
    errors, warnings = Counter(), Counter()
    seen, profiles = set(), set()
    modes, rates, grades, hops = Counter(), set(), set(), set()
    for seq,row in enumerate(rows, 1):
        if seq > 65534:
            raise ValueError("too many checks")
        if not valid(row):
            errors["invalid_check"] += 1
            continue
        a = row["addr"]
        if a in seen:
            errors["duplicate_address"] += 1
            continue
        if a not in book.members:
            errors["unknown_address"] += 1
            continue
        seen.add(a)
        if row["roster_sha256"] != book.domain.hex() or row["members"] != len(book.members):
            errors["roster_mismatch"] += 1
        if row["desk"] != book.members[a].desk:
            errors["desk_mismatch"] += 1
        if row["hardware_rx"] != (65535 if row["monitor"] else a):
            errors["wrong_expected_rx"] += 1
        sf, bw = row["sf"], row["bw_hz"]
        if not 7 <= sf <= {125000:9,250000:10,500000:11}.get(bw,0) or row["channel"] != 0:
            errors["unsupported_radio"] += 1
        service, paths = row["service"],row["paths"]
        if service == "recall" and (a not in book.desk_id or row["accounting"] != "durable"):
            errors["invalid_recovery_desk"] += 1
        # These are effective flags from a constructed router, rather than
        # strings from the INI. Community enables its own narrow fetch policy.
        fetch = tuple(row[k] for k in ("quick_fetch","economy","dense","invited","priority"))
        if (service in ("community","notice") and fetch != (True,True,False,True,False)
                or service in ("dispatch","contact","carry","recall") and any(fetch)
                or service == "standard" and (
                    row["economy"] and not row["quick_fetch"] or row["dense"] and row["quick_fetch"]
                    or (row["invited"] or row["priority"]) and not row["economy"]
                    or row["invited"] and row["priority"])):
            errors["incompatible_fetch"] += 1
        if ((service != "standard" or paths != "standard" or row["quick_fetch"] or row["dense"])
                and not row["monitor"]):
            errors["requires_monitor"] += 1
        if (service in ("community","contact","notice","carry","recall") and paths != "standard" or
                service == "dispatch" and paths == "alternates" or
                paths == "compact" and len(book.desks)>256 or row["priority"] and paths != "compact"):
            errors["incompatible_paths"] += 1
        if not row["rf_explicit"]:
            warnings["incomplete_radio_settings"] += 1
        if row["accounting"] == "volatile":
            warnings["volatile_accounting"] += 1
        if row["rssi"] == 0:
            warnings["no_signal_strength"] += 1
        profiles.add((service,paths,row["monitor"],row["interval"],row["power"],row["airtime_sec"],
                      row["bytes_per_minute"],row["quick_fetch"],row["economy"],row["dense"],
                      row["invited"],row["priority"],row["offer_signal"]))
        rates.add((sf,bw,row["channel"]))
        grades.add(paths in ("compact","distances"))
        hops.add(row["hop_limit"])
        modes[service] += 1
    if len(rates)>1:
        errors["mixed_modulation"] += 1
    if len(grades)>1:
        errors["incompatible_rank_forwarding"] += 1
    if len(hops)>1:
        warnings["different_hop_limits"] += 1
    if len(profiles)>1:
        warnings["different_service_profiles"] += 1
    missing = book.members.keys()-seen
    return dict(registered=len(book.members), reviewed=len(seen), missing=len(missing),
                missing_desks=len(missing.intersection(book.desk_id)), services=dict(modes),
                complete=not missing, compatible_reviewed=bool(seen) and not errors,
                errors=dict(errors), warnings=dict(warnings), hardware_checked=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roster", required=True, type=Path)
    parser.add_argument("--digest", required=True)
    parser.add_argument("--checks", required=True, type=Path, help="one map_setup check JSON per line")
    args = parser.parse_args()
    try:
        result = compare(Roster.load(args.roster,args.digest), read_checks(args.checks))
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        parser.error("cannot read the pinned public roster or station check reports")
    print(json.dumps(result, sort_keys=True))
    if not (result["complete"] and result["compatible_reviewed"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
