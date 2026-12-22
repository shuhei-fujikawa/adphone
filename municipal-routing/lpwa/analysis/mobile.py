# -*- coding: utf-8 -*-
"""sim.mobile の出力を照合し、同じ移動と投稿を使った試行ごとの対比較を行う。"""
from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import asdict
from itertools import islice
from pathlib import Path
from statistics import fmean

from sim.mobile import POLICIES, fingerprint
from sim.mobility import CASES, DRAIN, RADIO_PAIRS, REJOIN, SHIFT, START, layout, radio_for, submissions
from .field_routing import paired_interval, percentile, save

WINDOWS = (15, 60, 600)
SWITCH = ("before", "switch", "steady")


def check(ok, key):
    if not ok:
        raise ValueError(f"試行の不足・破損、または異なる条件 {key}")


def match(row, name, policy, seed):
    check(row is not None and None not in row and None not in row.values()
          and (row["case"], row["policy"], int(row["seed"])) == (name, policy, seed),
          (name, policy, seed))


def check_messages(rows, posts, site, key):
    check(len(rows) == len(posts), key)
    for row, post in zip(rows, posts):
        match(row, *key)
        dest = post.target
        ident = (key, post.src, post.seq)
        check((int(row["src"]), int(row["target"]), int(row["seq"]), float(row["sent_s"]),
               row["mode"], row["phase"], row["marker_s"]) ==
              (post.src, dest, post.seq, post.t, "group" if post.group else "unicast",
               post.phase, "" if post.marker is None else str(post.marker)), ident)
        arrival = float(row["arrival_s"]) if row["arrival_s"] else None
        signal = float(row["signal_s"]) if row["signal_s"] else None
        for field, lag, t in [("s60", signal, 60)] + [(f"d{t}", arrival, t) for t in WINDOWS]:
            # 記録の秒数は小数第 7 位に丸める。閾値ちょうどの値には両方の判定がありうる。
            check(row[field] in ("0", "1") and (lag is None or (math.isfinite(lag) and lag >= 0))
                  and (lag == t or int(row[field]) == (lag is not None and lag <= t)), (ident, field))
        if post.phase == "isolated" and post.marker is not None:
            end = post.marker + 120 - post.t
            check(row["return120"] in ("0", "1")
                  and (arrival == end or int(row["return120"]) == (arrival is not None and arrival <= end)), ident)
        else:
            check(row["return120"] == "", ident)
        n = len(site.positions) - 1 if post.group else 1
        check(int(row["targets"]) == n and int(row["d60"]) <= int(row["covered60"]) <= n
              and (post.group or row["d60"] == row["covered60"]), ident)
        kind, path = row["arrival_kind"], row["arrival_path"]
        if arrival is None:
            check(not kind and not path and not row["delivered_hops"] and not int(row["extra_inbox"]), ident)
        else:
            check(kind in ("direct", "flood", "carry", "deferred") and bool(path) == (kind != "deferred"), ident)
            if path:
                hops = list(map(int, path.split("-")))
                check(hops[0] == post.src and hops[-1] == dest and set(hops) <= site.positions.keys()
                      and len(hops) == int(row["delivered_hops"]) + 1, ident)
            if kind == "carry":
                check(POLICIES[key[1]].get("group_carry") and post.group and int(row["delivered_hops"]) == 2, ident)
        first = row["first_path"]
        if first in ("flood", "group", "none"):
            check(not row["weak_direct"] and (first == "none" or (first == "group") == post.group), ident)
        else:
            check(not post.group and row["weak_direct"] in ("0", "1")
                  and first.startswith(f"{post.src}-") and first.endswith(f"-{dest}"), ident)
        check(all(int(row[k]) >= 0 for k in ("extra_inbox", "network_tx", "resends"))
              and 0 <= float(row["air_s"]) < math.inf, ident)


def runs(folder, spec):
    """シミュレーターの書き出し順で検査。一度に読み込むのは 1 試行分の全投稿だけ。"""
    names, methods = spec["cases"], spec["policies"]
    first, count = spec["first_seed"], spec["seeds"]
    check(spec.get("shift_s", {}) == {k: SHIFT[k][1] for k in names if k in SHIFT}, "交代の時差")
    check(names and methods and 1 <= first < first + count <= 65536
          and spec["runs"] == len(names) * len(methods) * count and spec["drain_s"] == DRAIN
          and spec["role"] == "CLIENT" and spec["hop_limit"] == 3
          and spec["airtime_cap_mode"] == "priority" and spec["resend_on_recovery"], "manifest")
    with (folder / "trials.csv").open(encoding="utf-8", newline="") as t, \
            (folder / "messages.csv").open(encoding="utf-8", newline="") as m:
        trials, messages = csv.DictReader(t), csv.DictReader(m)
        for name in names:
            case = CASES[name]
            check(asdict(case) == names[name] and asdict(radio_for(case)) == spec["radio"][name], name)
            for policy in methods:
                check(methods[policy] == POLICIES[policy], policy)
                for seed in range(first, first + count):
                    key = name, policy, seed
                    run = next(trials, None)
                    match(run, *key)
                    site, plan = layout(case, seed), submissions(case, seed)
                    posts = [p for p in plan if p.seq]
                    check(run["plan"] == fingerprint(site, plan) and int(run["n"]) == len(posts), key)
                    check(0 <= int(run["collisions"]) + int(run["half_duplex"]) <= int(run["rx"])
                          and 0 <= float(run["max3600_s"]) <= float(run["air_s"]) < math.inf, key)
                    if "paced" in methods:
                        check(int(run["paced_relays"]) >= 0 and
                              (policy == "paced" or int(run["paced_relays"]) == 0), key)
                    rows = list(islice(messages, len(posts)))
                    check_messages(rows, posts, site, key)
                    yield run, rows
        check(next(trials, None) is None and next(messages, None) is None, "余分な行")


def parts(case, rows):
    yield "all", rows
    if rows[0]["phase"] == "before":
        for phase in SWITCH:
            yield phase, [r for r in rows if r["phase"] == phase]
    if case.mode == "mixed":
        for mode in ("group", "unicast"):
            yield mode, [r for r in rows if r["mode"] == mode]
    if case.layout == "walk" and case.interval * case.rounds == 3600:
        yield "last10", [r for r in rows if float(r["sent_s"]) >= START + 3000]


def measure(rows):
    n = len(rows)
    lags = [float(r["arrival_s"]) for r in rows if r["d600"] == "1"]
    stats = {k: sum(int(r[k]) for r in rows) for k in
             ("d15", "d60", "d600", "s60", "covered60", "targets", "resends", "extra_inbox", "network_tx")}
    return dict(**stats, n=n, lags=lags, air_s=sum(float(r["air_s"]) for r in rows),
                return120=sum(int(r["return120"]) for r in rows) if rows[0]["return120"] else None,
                wait60_s=sum(min(60, t) for t in lags) + 60 * (n - len(lags)),
                signal_miss=sum(r["s60"] == "1" and r["d60"] == "0" for r in rows),
                no_start_path=sum(not r["start_hops"] for r in rows),
                no_origin=sum(r["first_path"] == "none" for r in rows),
                no_tx=sum(int(r["network_tx"]) == 0 for r in rows),
                direct=sum(bool(r["weak_direct"]) for r in rows),
                weak_direct=sum(r["weak_direct"] == "1" for r in rows),
                carried=sum(r["arrival_kind"] == "carry" and r["d600"] == "1" for r in rows))


def paired(field, group, other):
    if other is None or group[0][field] is None:
        return "", "", ""
    return paired_interval([a[field] / a["n"] - b[field] / b["n"]
                            for a, b in zip(group, other, strict=True)])


def report(key, group, ref, other):
    name, method, part = key
    n = sum(r["n"] for r in group)
    check(len(set(r["n"] for r in group)) == 1, key)
    lags = [t for g in group for t in g["lags"]]

    def total(field):
        return sum(r[field] for r in group)

    row = dict(case=name, policy=method, part=part, seeds=len(group), n=n,
               d60_count=total("d60"), d600_count=total("d600"),
               d60_p10_pct=100 * percentile([r["d60"] / r["n"] for r in group], 0.1))
    for field in ("d15", "d60", "d600", "return120", "s60", "signal_miss", "no_start_path", "no_origin", "no_tx",
                  "direct", "weak_direct", "carried"):
        row[field + "_pct"] = 100 * total(field) / n if group[0][field] is not None else ""
    row.update(coverage60_pct=100 * total("covered60") / total("targets"),
               p50_s=percentile(lags, 0.5), p95_s=percentile(lags, 0.95), wait60_s=total("wait60_s") / n,
               extra_inbox=total("extra_inbox"), resends=total("resends"),
               tx_per_msg=total("network_tx") / n, air_per_msg_s=total("air_s") / n, reference=ref)
    for field in ("d15", "d60", "d600", "return120"):
        for suffix, value in zip(("delta_pp", "lo_pp", "hi_pp"), paired(field, group, other)):
            row[f"{field}_{suffix}"] = value
    return row


def load_report(key, group):
    def total(field):
        return sum(float(r[field]) for r in group)

    name, method = key
    row = dict(case=name, policy=method, seeds=len(group), messages=int(total("n")))
    for field in ("tx", "air_s", "announces", "carried", "cap_drops", "retries", "broadcast_retries",
                  "hop_retries", "hop_failures", "nacks_received", "relay_cancelled", "collisions", "half_duplex"):
        row["mean_" + field] = total(field) / len(group)
    peaks = [float(r["max3600_s"]) for r in group]
    if "paced_relays" in group[0]:
        row["mean_paced_relays"] = total("paced_relays") / len(group)
    row.update(air_all_per_msg_s=total("air_s") / total("n"), max3600_s=max(peaks), mean_peak_s=fmean(peaks),
               trials_with_cap=sum(int(r["cap_drops"]) > 0 for r in group),
               collision_pct=100 * total("collisions") / total("rx") if total("rx") else "")
    return row


def comparisons(groups):
    # 配置・人数と投稿数を固定して運用を変えた場合も seed ごとに比較する。
    controls = {"staggered": "simultaneous", "staggered_group": "simultaneous_group",
                "walk_dedup": "walk", "walk_short_dedup": "walk_short",
                "walk_short": "walk", "rejoin": "quiet", "meet_call": "meet_900",
                "meet_120": "meet_900", "meet_300": "meet_900"}
    controls.update({f"sf7_{case}": f"sf9_{case}" for case in RADIO_PAIRS})
    controls["sf7_walk_matched"] = "sf9_walk"
    controls.update({name: ref for name, (ref, _) in SHIFT.items()})
    for (name, policy, part), group in groups.items():
        ref = controls.get(name)
        other = groups.get((ref, policy, part))
        if other is None:
            continue
        row = dict(case=name, reference_case=ref, policy=policy, part=part, seeds=len(group))
        for field in ("d60", "d600", "return120"):
            for suffix, value in zip(("delta_pp", "lo_pp", "hi_pp"), paired(field, group, other)):
                row[f"{field}_{suffix}"] = value
        yield row


def analyze(folder, out):
    spec = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    methods = spec["policies"]
    ref = "tuned" if "tuned" in methods else "mobile" if "mobile" in methods else ""
    groups, network = {}, {}
    for run, rows in runs(folder, spec):
        name, method = run["case"], run["policy"]
        network.setdefault((name, method), []).append(run)
        for part, subset in parts(CASES[name], rows):
            groups.setdefault((name, method, part), []).append(measure(subset))
    summary = [report(key, group, ref, groups.get((key[0], ref, key[2]))) for key, group in groups.items()]
    costs = [load_report(key, group) for key, group in network.items()]
    changes = list(comparisons(groups))
    out.mkdir(parents=True, exist_ok=False)
    save(out / "summary.csv", summary)
    save(out / "network.csv", costs)
    if changes:
        save(out / "conditions.csv", changes)
    (out / "manifest.json").write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n",
                                       encoding="utf-8", newline="\n")
    return sum(r["messages"] for r in costs), spec["runs"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="未作成の集計フォルダ")
    args = parser.parse_args()
    n, trials = analyze(args.folder, args.out)
    print(f"{trials} trials, {n} scored messages, output {args.out}")


if __name__ == "__main__":
    main()
