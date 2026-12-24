"""Summarise anonymous observations from the LPWA field drill, with no radio access."""
from __future__ import annotations

import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path
from statistics import median

SCENES = ("direct", "relay", "moving", "reverse", "split", "rejoin", "crowd")
HEADER = ("run", "scene", "admitted", "shown_s", "receipt_s", "pins", "other_phones",
          "other_shown", "budget_b", "observed_b")
COLUMNS = ("scene", "trials", "admitted", "shown180", "receipt180", "shown_only",
           "receipt_only", "duplicate_runs", "median_shown_s", "median_receipt_s",
           "other_phones", "other_shown", "meter_samples", "over_budget")


def template(path: Path, repeats: int) -> None:
    # The operator's completed sheet is never silently replaced.
    with path.open("x", encoding="utf8", newline="") as output:
        rows = csv.writer(output, lineterminator="\n")
        rows.writerow(HEADER)
        for i in range(repeats):
            for j, scene in enumerate(SCENES):
                rows.writerow([i*len(SCENES)+j+1, scene, *([""]*(len(HEADER)-2))])


def count(text, low=0, high=65534):
    if not text.isascii() or not text.isdigit() or not low <= int(text) <= high:
        raise ValueError("invalid count")
    return int(text)


def elapsed(text):
    if text == "-":
        return None
    n = float(text)
    if not math.isfinite(n) or not 0 <= n <= 180:
        raise ValueError("elapsed time outside observation window")
    return n


def parse(path: Path):
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as fp:
        rows = csv.reader(fp, strict=True)
        if tuple(next(rows, ())) != HEADER:
            raise ValueError("unexpected worksheet header")
        for row in rows:
            if not row:
                continue
            try:
                run, scene, accepted, shown, ack, pins, expected, observed, budget, used = row
                key = count(run, 1, 999999)
                if scene not in SCENES or key in seen:
                    raise ValueError("unknown scene or repeated run")
                seen.add(key)
                if not any(row[2:]):
                    continue
                admitted = count(accepted, 0, 1)
                displayed, received = elapsed(shown), elapsed(ack)
                markers = count(pins)
                audience, viewers = count(expected), count(observed)
                if viewers > audience or bool(markers) != (displayed is not None):
                    raise ValueError("inconsistent display count")
                if not admitted and (markers or received is not None or viewers):
                    raise ValueError("unexpected communication after rejection")
                cap = count(budget, 512, 65536)
                sample = None if used == "-" else count(used, 0, 9999999)
                yield scene, admitted, displayed, received, markers, audience, viewers, cap, sample
            except (ValueError, TypeError, OverflowError) as exc:
                # Do not copy field contents to a log.
                raise ValueError(f"invalid or incomplete worksheet, line {rows.line_num}") from exc


def summarize(path: Path):
    groups = defaultdict(list)
    for record in parse(path):
        groups[record[0]].append(record)
    for scene in SCENES:
        records = groups[scene]
        if not records:
            continue
        shown = [v[2] for v in records if v[2] is not None]
        receipt = [v[3] for v in records if v[3] is not None]
        samples = [v for v in records if v[8] is not None]
        yield dict(zip(COLUMNS, (
            scene, len(records), sum(v[1] for v in records), len(shown), len(receipt),
            sum(v[2] is not None and v[3] is None for v in records),
            sum(v[3] is not None and v[2] is None for v in records),
            sum(v[4] > 1 for v in records), median(shown) if shown else "",
            median(receipt) if receipt else "", sum(v[5] for v in records),
            sum(v[6] for v in records), len(samples), sum(v[8] > v[7] for v in samples)
        ), strict=True))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("sheet", type=Path)
    op = cli.add_mutually_exclusive_group(required=True)
    op.add_argument("--new", type=int, metavar="REPEATS", help="write a blank worksheet")
    op.add_argument("--out", type=Path, help="summarize a completed worksheet")
    args = cli.parse_args()
    try:
        if args.new is not None:
            if not 1 <= args.new <= 1000:
                cli.error("use 1 to 1000 repeats")
            template(args.sheet, args.new)
        else:
            rows = list(summarize(args.sheet))
            if not rows:
                cli.error("no observations")
            with args.out.open("x", encoding="utf8", newline="") as fp:
                writer = csv.DictWriter(fp, fieldnames=COLUMNS, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
            print(sum(r["trials"] for r in rows), "observations,", len(rows), "scenarios")
    except (ValueError, csv.Error, OSError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
