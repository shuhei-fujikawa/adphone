"""Offline E0/E4 rehearsal. All replay positions are fixed in metres.

The example compares three *simulations*. Never label its outputs as field
data. New measurement sheets require explicit, manually reconciled columns.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, replace
import json
import logging
from pathlib import Path
from statistics import fmean, median
from tempfile import TemporaryDirectory

from analysis.load import load_run
from analysis.stats import cluster_bootstrap
from .compat_campaign import condition
from .defaults import router_params
from .faults import load_faults
from .field_calibration import COLUMNS, example, example_model, fit, number
from .scenarios import SCENARIOS, diamond, line, run_scenario

CONDITIONS = ("E1-T1-M3-none", "E1-T2-M3-stop", "E2-T1-D0600-M4", "E2-T2-D0600-M4")
TRIAL_FIELDS = ("source", "condition", "trial", "spacing_m", "sf", "bw_hz", "tx_dbm",
                "posts", "delivered", "all_tx", "median_s")
METRICS = ("pdr", "all_tx", "median_s")


def fixed(c, spacing):
    name = c["scenario"]
    if name not in ("line3", "diamond4"):
        raise ValueError("expected a T1 or T2 topology")
    layout = line(3, spacing) if name == "line3" else diamond(spacing)
    # The original small scenarios rescale on each radio change and clear
    # shadowing. Make both choices explicit here, without modifying defaults.
    return replace(SCENARIOS[name], build=lambda p, rng: dict(layout), fixed_shadowing=True)


def _compare_log(result, name, latencies):
    run = load_run(result["event_log"])
    logged = sorted(m.latency for m in run.unicast if m.latency is not None)
    if (run.warnings or run.source != "sim" or run.condition != name or run.skipped or
            len(run.nodes) != result["nodes"] or len(run.unicast) != len(result["messages"]) or
            run.broadcasts or dict(run.tx_by_kind) != dict(result["tx_by_kind"]) or
            logged != sorted(latencies)):
        raise ValueError("event log and built-in counters disagree")


def replay(name, seed, radio, spacing, source, *, log=None):
    if name not in CONDITIONS or source not in ("base", "fit", "synthetic_reference"):
        raise ValueError("invalid replay")
    c = condition(name)
    result = run_scenario(
        fixed(c, spacing), c["router"], seed, router_params(c["router"], sf=radio.sf),
        radio=radio, faults=load_faults(c["faults"]), run_no=seed,
        with_records=True, store_forward=c["store_forward"], drain=c.get("drain"),
        condition=name, cut_mode="filter", event_log_dir=log)
    messages = result["messages"]
    if len(messages) != 20 or any(m["broadcast"] for m in messages):
        raise ValueError("unexpected population")
    delays = [m["latency"] for m in messages if m["latency"] is not None]
    if log:
        _compare_log(result, name, delays)
    return dict(zip(TRIAL_FIELDS, (source, name, seed, spacing, radio.sf, radio.bw_hz,
                                    radio.tx_power_dbm, 20, len(delays), sum(result["tx_by_kind"].values()),
                                    median(delays) if delays else None), strict=True))


def observed(rows, radio, spacing):
    """Accept only reviewed per-trial summaries. No paths, IDs or raw settings."""
    unique = {}
    for row in rows:
        if set(row) != set(TRIAL_FIELDS) or None in row.values() or row["source"] != "measured":
            raise ValueError("explicit measured summaries required")
        name = row["condition"]
        trial = number(row["trial"], 1, 65535, integer=True)
        if name not in CONDITIONS or (name, trial) in unique:
            raise ValueError("unknown or duplicate trial")
        for tag, key in (("sf", radio.sf), ("bw_hz", radio.bw_hz), ("tx_dbm", radio.tx_power_dbm),
                         ("spacing_m", spacing), ("posts", 20)):
            number(row[tag], key, key)
        rx = number(row["delivered"], 0, 20, integer=True)
        tx = number(row["all_tx"], rx, 10**8, integer=True)
        if bool(rx) != (row["median_s"] != ""):
            raise ValueError("provide median only for runs with a delivery")
        delay = number(row["median_s"], 0, 86400) if rx else None
        unique[name, trial] = dict(zip(TRIAL_FIELDS, ("measured", name, trial, spacing, radio.sf,
                                    radio.bw_hz, radio.tx_power_dbm, 20, rx, tx, delay), strict=True))
    if not unique:
        raise ValueError("empty observation table")
    return [unique[k] for k in sorted(unique)]


def score(rows):
    if not rows:
        return {}
    rx = sum(r["delivered"] for r in rows)
    medians = [r["median_s"] for r in rows if r["median_s"] is not None]
    return dict(runs=len(rows), posts=20*len(rows), delivered=rx, pdr=rx/(20*len(rows)),
                all_tx=fmean(r["all_tx"] for r in rows),
                median_runs=len(medians), median_s=fmean(medians) if medians else None)


def compare(rows):
    """Mean of each trial statistic. Resample entire reference trials only."""
    table = []
    for name in CONDITIONS:
        matched = [r for r in rows if r["condition"] == name]
        ref = [r for r in matched if r["source"] in ("measured", "synthetic_reference")]
        if len({r["source"] for r in ref}) > 1:
            raise ValueError("mixed reference sources")
        intervals = {}
        for metric in METRICS:
            valid = [r for r in ref if metric != "median_s" or r["median_s"] is not None]
            if len(valid) >= 2:
                samples = [(r["delivered"]/20 if metric == "pdr" else r[metric]) for r in valid]
                ci = cluster_bootstrap(samples, fmean)
                intervals[metric] = (ci.lo, ci.hi)
        for source in ("base", "fit"):
            sample = score([r for r in matched if r["source"] == source])
            if not sample:
                continue
            result = dict(condition=name, model=source, **sample,
                          reference=ref[0]["source"] if ref else "none", reference_runs=len(ref))
            stats = score(ref)
            result["reference_median_runs"] = stats.get("median_runs", 0)
            for key in METRICS:
                lo, hi = intervals.get(key, (None, None))
                value = sample[key]
                result["reference_"+key] = stats.get(key)
                result[key+"_lo"], result[key+"_hi"] = lo, hi
                result[key+"_inside"] = lo <= value <= hi if lo is not None and value is not None else None
            table.append(result)
    return table


def _input(file, columns):
    with file.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != columns:
            raise ValueError("worksheet columns must be exactly " + ",".join(columns))
        yield from reader


def _save(file, records):
    with file.open("x", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def run(out, seeds, spacing, *, worksheet=None, strong=None, trials=None):
    demo = worksheet is None
    if demo and (trials is not None or strong is not None):
        raise ValueError("no measurement inputs allowed with the synthetic exercise")
    if not demo and strong is None:
        raise ValueError("pre-designate strong-link distance for measurements")
    number(seeds, 1, 1000, integer=True)
    spacing = number(spacing, 1, 100000)
    base, fitted, metadata = fit(example() if demo else _input(worksheet, COLUMNS),
                                 strong_m=35 if demo else strong)
    if not demo and metadata["source"] != "measured":
        raise ValueError("worksheet must be declared measured. Use --example for synthetic data")
    if not min(x["distance_m"] for x in metadata["by_day"]) <= spacing <= max(
            x["distance_m"] for x in metadata["by_day"]):
        raise ValueError("do not extrapolate the relay spacing beyond the sampled distances")
    if out.exists():
        raise FileExistsError(out)
    reference = [] if trials is None else observed(_input(trials, TRIAL_FIELDS), base, spacing)
    options = {"base": base, "fit": fitted}
    metadata.update(spacing_m=spacing, cut_mode="filter", fixed_shadowing=True,
                    base=asdict(base), fit=asdict(fitted), verified_log_runs=0)
    if demo:
        if seeds > 200:
            raise ValueError("demo seeds 1..200 must be disjoint from the reference")
        model = example_model()
        metadata.update(synthetic_reference=asdict(model))
        # Temp logs use the existing simulator sink and disappear on close.
        # The final tables contain no headers or experiment messages.
        for name in CONDITIONS:
            with TemporaryDirectory() as tmp:
                for seed in range(201, 221):
                    reference.append(replay(name, seed, model, spacing, "synthetic_reference", log=tmp))
                    metadata["verified_log_runs"] += 1
    results = [replay(name, seed, radio, spacing, method)
               for name in CONDITIONS for seed in range(1, seeds+1) for method, radio in options.items()]
    comparison = compare(results + reference)
    out.mkdir(parents=True)
    if demo:
        _save(out/"synthetic.csv", list(example()))
    _save(out/"link_trials.csv", results + reference)
    _save(out/"link_summary.csv", [dict(worksheet=metadata["source"], **row) for row in comparison])
    (out/"model.json").write_text(json.dumps(metadata, indent=2, allow_nan=False)+"\n", encoding="utf8")
    return metadata["source"], len(results), len(reference), metadata["verified_log_runs"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--example", action="store_true", help="synthetic rehearsal only")
    source.add_argument("--worksheet", type=Path, help="confirmed direct frames, including losses")
    cli.add_argument("--strong-m", type=float, help="largest preselected strong distance in metres")
    cli.add_argument("--spacing-m", type=float, required=True, help="fixed S–R or R–D separation")
    cli.add_argument("--observed", type=Path, help="reviewed T1 and/or T2 trial summaries")
    cli.add_argument("--seeds", type=int, default=50)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    logging.disable(logging.WARNING)
    print("source, model runs, reference runs, checked simulation logs", run(
        args.out, args.seeds, args.spacing_m, worksheet=args.worksheet,
        strong=args.strong_m, trials=args.observed))


if __name__ == "__main__":
    main()
