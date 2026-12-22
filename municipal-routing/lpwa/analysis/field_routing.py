# -*- coding: utf-8 -*-
"""sim.field_routing の確認と集計。1 通単位でなく同じ seed の試行を対にして再標本化する。"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from collections import defaultdict
from itertools import groupby
from pathlib import Path
from statistics import fmean

_RESAMPLES = 2000
_SEED = 20261221


def percentile(values, p):
    if not values:
        return ""
    return sorted(values)[max(0, math.ceil(len(values) * p) - 1)]


def paired_interval(diffs):
    """seed ごとの割合の差（0〜1 単位）から、平均差と 95% 区間をポイントで返す。"""
    if not diffs:
        raise ValueError("試行がありません")
    delta = 100 * fmean(diffs)
    if len(diffs) == 1:
        return delta, "", ""
    if len(set(diffs)) == 1:
        return delta, delta, delta
    rng = random.Random(_SEED)
    n = len(diffs)
    means = [100 * fmean(rng.choices(diffs, k=n)) for _ in range(_RESAMPLES)]
    return delta, percentile(means, 0.025), percentile(means, 0.975)


def _check(ok, name):
    if not ok:
        raise ValueError(f"記録が不完全、または条件が一致しません: {name}")


def read_runs(folder):
    """manifest に列挙した順序・試行数・採点対象を検査。1 試行ずつ読み、巨大な CSV を保持しない。"""
    with (folder / "manifest.json").open(encoding="utf-8") as f:
        manifest = json.load(f)
    start, count = manifest["first_seed"], manifest["seeds"]
    n = 0
    with (folder / "messages.csv").open(encoding="utf-8", newline="") as msgs, \
            (folder / "trials.csv").open(encoding="utf-8", newline="") as runs:
        messages, trials = csv.DictReader(msgs), csv.DictReader(runs)
        for case, policies in manifest["comparisons"].items():
            spec = manifest["cases"][case]
            stop_at = spec.get("stop_at", manifest["stop"])
            duration = spec["down_for"]
            pairs = {(s, seq) for s in spec["sources"] for seq in range(1, spec["rounds"] + 1)}
            inputs = {}
            for policy in policies:
                for seed in range(start, start + count):
                    name = (case, policy, seed)
                    trial = next(trials, None)
                    _check(trial and _key(trial) == name and int(trial["n"]) == len(pairs), name)
                    rows = [next(messages, None) for _ in pairs]
                    _check(all(r and _key(r) == name for r in rows), name)
                    _check({(int(r["src"]), int(r["seq"])) for r in rows} == pairs, name)
                    sig = tuple((r["src"], r["seq"], r["mode"], r["size"], r["sent_s"], r["outage"])
                                for r in rows)
                    _check(inputs.setdefault(seed, sig) == sig, name)
                    for r in rows:
                        t = float(r["sent_s"])
                        offline = (spec["stop"] is not None and stop_at <= t
                                   and (duration is None or t < stop_at + duration))
                        _check(int(r["outage"]) == int(offline), name)
                        _check(0 <= int(r["batch60"]) <= int(r["d60"]) <= int(r["d120"])
                               <= int(r["d600"]) <= 1, name)
                        _check(0 <= int(r["covered60"]) <= int(r["targets"]), name)
                        _check(r["mode"] != "unicast" or (int(r["s60"]) <= int(r["d60"])
                               and r["covered60"] == r["d60"]), name)
                    n += 1
                    yield case, policy, trial, rows
        _check(n == manifest["runs"] and not next(trials, None) and not next(messages, None), "件数")


def _key(r):
    return r["case"], r["policy"], int(r["seed"])


def groups(rows, start=None):
    yield "all", rows
    if rows[0]["case"].startswith("hour"):
        if start is None:
            start = min(float(r["sent_s"]) for r in rows)
        for i in range(6):
            yield f"minute_{10*i:02d}_{10*(i+1):02d}", [
                r for r in rows if 600*i <= float(r["sent_s"]) - start < 600*(i+1)]
    if len({r["mode"] for r in rows}) > 1:
        for kind in ("group", "unicast"):
            yield kind, [r for r in rows if r["mode"] == kind]
    # 中途で停止する場合に、停止前の投稿を「復帰後」に含めない。
    down = [r for r in rows if int(r["outage"])]
    if 0 < len(down) < len(rows):
        first = min(float(r["sent_s"]) for r in down)
        before = [r for r in rows if float(r["sent_s"]) < first]
        after = [r for r in rows if not int(r["outage"]) and float(r["sent_s"]) >= first]
        if before:
            yield "before", before
        yield "during", down
        if after:
            yield "after", after


def _rate(rows, field):
    return fmean(int(r[field]) for r in rows)


def describe(case, policy, part, samples, base):
    rows = [r for sample in samples for r in sample]
    latencies = [float(r["arrival_s"]) for r in rows if int(r["d600"])]
    sources = defaultdict(list)
    for r in rows:
        sources[r["src"]].append(int(r["d60"]))
    returning = [r for r in rows if r["by_restart120"]]
    result = dict(case=case, policy=policy, part=part, seeds=len(samples), n=len(rows))
    for field in ("d60", "d120", "d600", "s60", "batch60"):
        result[field + "_pct"] = 100 * _rate(rows, field)
    result.update(
        d60_count=sum(int(r["d60"]) for r in rows),
        signal_without_d60=sum(r["s60"] == "1" and r["d60"] == "0" for r in rows),
        cover60_pct=100 * sum(int(r["covered60"]) for r in rows) / sum(int(r["targets"]) for r in rows),
        min_source_d60_pct=100 * min(fmean(s) for s in sources.values()),
        by_restart120_pct=100 * _rate(returning, "by_restart120") if returning else "",
        p50_delivered_s=percentile(latencies, 0.50), p95_delivered_s=percentile(latencies, 0.95),
        extra_inbox=sum(int(r["extra_inbox"]) for r in rows),
        resends=sum(int(r["resends"]) for r in rows),
        tx_per_msg=fmean(int(r["network_tx"]) for r in rows),
        air_per_msg_s=fmean(float(r["airtime_s"]) for r in rows))
    for field in ("d60", "d600", "by_restart120"):
        stats = ("", "", "")
        if base is not None:
            _check(len(samples) == len(base) and all(len(a) == len(b) for a, b in zip(samples, base)), part)
            if field != "by_restart120" or returning:
                diffs = []
                for a, b in zip(samples, base):
                    if field == "by_restart120":
                        a = [r for r in a if r[field]]
                        b = [r for r in b if r[field]]
                    _check(a and len(a) == len(b), field)
                    diffs.append(_rate(a, field) - _rate(b, field))
                stats = paired_interval(diffs)
        for metric, v in zip(("delta_pp", "lo_pp", "hi_pp"), stats):
            result[field + "_" + metric] = v
    return result


def network(case, policy, trials):
    rx = sum(int(r["rx"]) for r in trials)
    row = dict(case=case, policy=policy, seeds=len(trials),
               collision_pct=100 * sum(int(r["collisions"]) for r in trials) / rx if rx else "",
               half_duplex_pct=100 * sum(int(r["half_duplex"]) for r in trials) / rx if rx else "")
    for key in ("tx", "airtime_s", "broadcast_retries", "relay_cancelled", "direct_sent",
                "flood_sent", "hop_retries", "cap_drops", "budget_drops"):
        row["mean_" + key] = fmean(float(r[key]) for r in trials)
    for key in ("max60_s", "max3600_s"):
        series = [float(r[key]) for r in trials]
        row["p95_" + key] = percentile(series, 0.95)
        row["worst_" + key] = max(series)
    return row


def save(path, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 5) if isinstance(v, float) else v for k, v in row.items()})


def margin_comparisons(rates):
    """片系試験の下位点と、同じ停止局・同じ方式のまま周期や配置を変えた差。"""
    for (case, policy, part), by_seed in rates.items():
        values = list(by_seed.values())
        reference = ""
        stats = ("", "", "")
        if case.startswith(("hour_closer_", "hour_slower_")):
            weak = "hour_weak_" + case.rsplit("_", 1)[1]
            baseline = rates.get((weak, policy, part))
            if baseline is not None:
                _check(by_seed.keys() == baseline.keys(), (case, policy, part))
                reference = weak
                # 60 秒周期は投稿数が異なる。試行ごとの到達率を比較する。
                stats = paired_interval([v - baseline[s] for s, v in by_seed.items()])
        yield dict(case=case, policy=policy, part=part, seeds=len(values),
                   d60_pct=100 * fmean(values), d60_p10_pct=100 * percentile(values, 0.1),
                   reference_case=reference, delta_pp=stats[0], lo_pp=stats[1], hi_pp=stats[2])


def analyze(folder, out):
    summaries, radio = [], []
    rates = {}
    with (folder / "manifest.json").open(encoding="utf-8") as f:
        start = json.load(f)["start"]
    n = count = 0
    last_case = None
    for (case, policy), items in groupby(read_runs(folder), key=lambda item: item[:2]):
        if case != last_case:
            last_case = case
            refs = {}
        trials = []
        samples = defaultdict(list)
        for _, _, run, rows in items:
            n += 1
            count += len(rows)
            trials.append(run)
            for name, group in groups(rows, start):
                samples[name].append(group)
        reference = "feedback" if policy == "via_relay" and "feedback" in refs else "base"
        for name, group in samples.items():
            if case.startswith("hour_") and name in ("all", "before", "during", "after"):
                rates[case, policy, name] = {s[0]["seed"]: _rate(s, "d60") for s in group}
            base = refs.get(reference, {}).get(name)
            summary = describe(case, policy, name, group, base)
            summary["reference"] = reference if base is not None else ""
            summaries.append(summary)
        if policy in ("base", "feedback"):
            refs[policy] = samples
        radio.append(network(case, policy, trials))
    out.mkdir(exist_ok=True, parents=True)
    save(out / "summary.csv", summaries)
    save(out / "network.csv", radio)
    if rates:
        save(out / "margin.csv", list(margin_comparisons(rates)))
    return n, count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="manifest.json, messages.csv, trials.csv のある場所")
    parser.add_argument("--out", type=Path, help="集計先。省略時は入力と同じ場所")
    args = parser.parse_args()
    n, count = analyze(args.folder, args.out or args.folder)
    print(f"checked {n} trials, {count} messages")


if __name__ == "__main__":
    main()
