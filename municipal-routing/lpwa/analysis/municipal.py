# -*- coding: utf-8 -*-
"""同じ移動と投稿の試行を突き合わせて集計する。python -m analysis.municipal --help"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from dataclasses import asdict, replace
from itertools import islice
from pathlib import Path
from statistics import fmean

from sim.mobile import fingerprint
from sim.mobility import START, DRAIN
from sim.municipal import (BATCHES, DESK_PAIRS, DISTRICTS, HUB_ONLY, HUBS, MODES, OPTIONS,
                           REJOIN_CASES, RESTORE_AT, WORKLOADS, plan)
from .field_routing import paired_interval, save
from .mobile import check, check_messages, match
from .municipal_view import load_events, view

RATES = ("d15", "d60", "s60", "d600")
DISTANCES = ("1", "2-4", "5-8", "9-11", "12+", "no_path")
COUNTS = ("tx", "announces", "ack_tx", "relay_tx", "ack_copies", "key_requests", "cap_drops",
          "retries", "hop_retries", "collisions", "half_duplex", "bad_packets", "short_searches",
          "pressure", "paused")


def band(row):
    d = int(row["start_hops"] or 0)
    if not d:
        return "no_path"
    return "1" if d == 1 else "2-4" if d <= 4 else "5-8" if d <= 8 else "9-11" if d <= 11 else "12+"


def actual_posts(name, posts, rows):
    """割当は事前に固定。試験中の選択は10秒前の局通知と照合し、実際の宛先を別に検査する。"""
    if name not in OPTIONS:
        return posts
    result = []
    for p, r in zip(posts, rows, strict=True):
        check(int(r["home"]) == p.target, (name, p.seq, "担当局"))
        if r["hint"]:
            check(985 <= int(r["hint"]) <= 1000 and 0 <= int(r["hint_age_s"]) <= 110
                  and 0 <= int(r["hint_hops"]) <= 2, (name, p.seq, "局通知"))
        else:
            check(r["hint_age_s"] == r["hint_hops"] == "", (name, p.seq, "局通知なし"))
        selected = int(r["hint"]) if name in DESK_PAIRS.values() and r["hint"] else p.target
        check(int(r["target"]) == selected, (name, p.seq, "選択先"))
        result.append(replace(p, target=selected))
    return result


def runs(folder):
    spec = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    cases, modes, seeds = spec["cases"], spec["policies"], spec["seeds"]
    check(cases and modes and seeds and spec["role"] == "CLIENT" and spec["mobile_routing"]
          and spec["resend_on_recovery"] and not spec["group"] and spec["airtime_cap_mode"] == "priority"
          and spec["settle_s"] == START and spec["drain_s"] == DRAIN and spec["radio"] == "sim.mobility.radio_for"
          and spec["hub"] == sorted(HUBS.intersection(cases))
          and spec.get("hub_only", []) == sorted(HUB_ONLY.intersection(cases))
          and spec.get("districts", []) == sorted(DISTRICTS.intersection(cases))
          and spec.get("restore_at", {}) == {k: RESTORE_AT[k] for k in cases if k in REJOIN_CASES}
          and spec["batches"] == sorted(BATCHES.intersection(cases)), "manifest")
    step = spec["seed_step"]
    check(step >= math.ceil(max(x["nodes"] for x in cases.values()) / 100)
          and seeds == list(range(seeds[0], seeds[0] + len(seeds)*step, step))
          and 0 <= seeds[0] <= seeds[-1] <= 65535, "seed")
    for name, mode in modes.items():
        check(mode == MODES[name], name)
        check(all((c in OPTIONS) == (name == "district7") for c in cases), "窓口と方式")
    for name, case in cases.items():
        check(case == asdict(WORKLOADS[name]), name)
    with ((folder / "trials.csv").open(encoding="utf-8", newline="") as ft,
          (folder / "messages.csv").open(encoding="utf-8", newline="") as fm):
        trials, messages = csv.DictReader(ft), csv.DictReader(fm)
        for seed in seeds:
            for name in cases:
                case = WORKLOADS[name]
                site, posts = plan(case, seed)
                stamp = fingerprint(site, posts)
                for mode in modes:
                    key = (name, mode, seed)
                    t = next(trials, None)
                    match(t, *key)
                    check(t["plan"] == stamp and int(t["n"]) == case.rounds
                          and 0 <= float(t["max3600_s"]) <= float(t["air_s"]) < math.inf
                          and all(int(t[f]) >= 0 for f in COUNTS), key)
                    rows = list(islice(messages, case.rounds))
                    check_messages(rows, actual_posts(name, posts, rows), site, key)
                    for row in rows:
                        if name in REJOIN_CASES:
                            check(not row["start_hops"] and (not row["arrival_s"] or
                                  float(row["sent_s"]) + float(row["arrival_s"]) >= RESTORE_AT[name]), key)
                        check(not row["start_hops"] or 1 <= int(row["start_hops"]) < case.nodes, key)
                        check(not row["signal_s"] or (row["arrival_s"] and
                              float(row["arrival_s"]) <= float(row["signal_s"])), key)
                        check(row["s60"] <= row["d60"] <= row["d600"] and row["arrival_kind"] != "carry", key)
                    yield key, t, rows
        check(next(trials, None) is None and next(messages, None) is None, "余分な試行・投稿")


def restored_signal(row):
    return int(bool(row["signal_s"]) and
               float(row["sent_s"]) + float(row["signal_s"]) <= float(row["marker_s"]) + 120)


def confirmed_600(row):
    # 送信後600秒を過ぎて届いた通知は、観察できていても集計しない。
    return int(row["signal_s"] != "" and 0 <= float(row["signal_s"]) <= 600)


def counts(rows):
    total = {k: sum(int(r[k]) for r in rows) for k in RATES}
    total["s600"] = sum(confirmed_600(r) for r in rows)
    check(total["s60"] <= total["s600"] <= total["d600"], "10分以内の受領通知が不整合")
    cut = rows[0]["return120"] != ""
    d = sum(int(r["return120"]) for r in rows) if cut else ""
    s = sum(restored_signal(r) for r in rows) if cut else ""
    return dict(n=len(rows), **total, **{k+"_pct": v*100 / len(rows) for k, v in total.items()},
                d_rejoin=d, s_rejoin=s, d_rejoin_pct=d*100/len(rows) if cut else "",
                s_rejoin_pct=s*100/len(rows) if cut else "",
                no_ack60=total["d60"] - total["s60"], no_ack600=total["d600"] - total["s600"],
                extra_inbox=sum(int(r["extra_inbox"]) for r in rows))


def time_windows(name, mode, results):
    """投稿開始から2分ごとの集計。到達期限は各投稿から測り、窓の末尾で打ち切らない。"""
    windows = defaultdict(list)
    for _, rows in results.values():
        first = min(float(r["sent_s"]) for r in rows)
        for r in rows:
            windows[int((float(r["sent_s"]) - first) // 120)].append(r)
    return [dict(case=name, policy=mode, start_s=120*i, end_exclusive_s=120*(i+1), **counts(rows))
            for i, rows in sorted(windows.items())]


def receipts_by_hops(name, mode, results):
    """本文が60秒以内に届いた投稿に限定。通知の制限時間も投稿時刻から測る。"""
    grouped = defaultdict(list)
    for _, messages in results.values():
        for r in messages:
            if r["d60"] == "1":
                grouped[int(r["delivered_hops"])].append(r)
    return [dict(case=name, policy=mode, delivered_hops=hops, delivered60=len(rows),
                 confirmed60=sum(int(r["s60"]) for r in rows),
                 conditional_pct=100*fmean(int(r["s60"]) for r in rows))
            for hops, rows in sorted(grouped.items())]


def district_summary(name, mode, results):
    """担当窓口を持つ地区内の歩行者と、市域を移動する参加者を分けて集計。"""
    if name not in DISTRICTS:
        return []
    rows = [r for _, messages in results.values() for r in messages]
    return [dict(case=name, policy=mode, movement=movement,
                 **counts([r for r in rows if (int(r["src"]) % 5 == 0) == roaming]))
            for movement, roaming in (("district", False), ("city", True))]


def by_station(name, mode, results):
    """送信元の担当地区ではなく、実際に宛先となった受付ごとの負荷と未達件数。"""
    if name not in DISTRICTS:
        return []
    groups = defaultdict(list)
    for _, rows in results.values():
        for r in rows:
            groups[int(r["target"])].append(r)
    return [dict(case=name, policy=mode, station=a,
                 changes=sum(r.get("home", r["target"]) != r["target"] for r in rows),
                 **counts(rows)) for a, rows in sorted(groups.items())]


def paired_groups(pairs, before, after, **labels):
    """宛先の選択条件を変えた比較。全体と移動範囲別で同じ分母・区間推定を使う。"""
    for movement, roaming in (("all", None), ("district", False), ("city", True)):
        group = [[[r for r in rows if roaming is None or (int(r["src"]) % 5 == 0) == roaming]
                  for rows in pair] for pair in pairs]
        samples = [(counts(a), counts(b)) for a, b in group]
        check(all(a["n"] == b["n"] for a, b in samples), ("窓口比較の母数", movement))
        row = dict(**labels, movement=movement, seeds=len(pairs), n=sum(a["n"] for a, _ in samples))
        if after == "choice":
            selected = [r for _, rows in group for r in rows]
            row.update(signals=sum(bool(r["hint"]) for r in selected),
                       changes=sum(r["target"] != r["home"] for r in selected))
        for k in ("d60", "s60", "d600", "s600"):
            gains = [(b[k] - a[k]) / a["n"] for a, b in samples]
            delta, low, high = paired_interval(gains) if len(gains) >= 8 else (100*fmean(gains), "", "")
            row.update({before+"_"+k: sum(a[k] for a, _ in samples), after+"_"+k: sum(b[k] for _, b in samples),
                        k+"_pp": delta, k+"_low": low, k+"_high": high})
        yield row


def choice_summary(grid):
    result = []
    for left, right in DESK_PAIRS.items():
        result.extend(compare_choices(grid, left, right))
    return result


def compare_choices(grid, left, right):
    """局通知の負荷を揃え、候補を承認する場合と割当を維持する場合を比較。"""
    fixed = grid.get(left, {}).get("district7")
    choice = grid.get(right, {}).get("district7")
    if not fixed or not choice:
        return []
    check(fixed.keys() == choice.keys(), (left, right, "受付候補の試行番号が違います"))
    pairs = []
    for seed in sorted(fixed):
        check(fixed[seed][0]["plan"] == choice[seed][0]["plan"], (seed, "割当計画が異なります"))
        pairs.append((fixed[seed][1], choice[seed][1]))
    return list(paired_groups(pairs, "fixed", "choice", fixed_case=left, choice_case=right))


def notice_summary(grid):
    """通常の1局登録と16局登録＋受付の局通知を比較。両方とも当初の宛先を維持する。"""
    result = []
    for name, other in (("city_local", "city_notice"), ("city_all", "city_all_notice")):
        plain = grid.get(name, {}).get("municipal")
        notice = grid.get(other, {}).get("district7")
        if not plain or not notice or plain.keys() != notice.keys():
            continue
        pairs = []
        for seed in sorted(plain):
            a, b = plain[seed], notice[seed]
            check(a[0]["plan"] == b[0]["plan"], (seed, "通知比較の担当局・移動計画が異なります"))
            pairs.append((a[1], b[1]))
        result.extend(paired_groups(pairs, "plain", "notice", plain_case=name, notice_case=other))
    return result


def assignment_comparisons(grid):
    """宛先の運用比較。移動・送信者・投稿時刻が同一の試行だけを対にする。"""
    single, local = grid.get("city_one", {}), grid.get("city_local", {})
    result = []
    checked = set()
    for mode in MODES:
        if mode not in single or mode not in local or single[mode].keys() != local[mode].keys():
            continue
        seeds = sorted(single[mode])
        pairs = []
        for seed in seeds:
            if seed not in checked:
                left = plan(WORKLOADS["city_one"], seed)[0]
                right = plan(WORKLOADS["city_local"], seed)[0]
                check(left == right, (seed, "窓口比較の移動条件"))
                checked.add(seed)
            a, b = single[mode][seed][1], local[mode][seed][1]
            for x, y in zip(a, b, strict=True):
                check(all(x[k] == y[k] for k in ("src", "seq", "sent_s")), (seed, mode, "窓口比較の投稿条件"))
            pairs.append((a, b))
        result.extend(paired_groups(pairs, "single", "local", policy=mode))
    return result


def summarize(name, mode, results):
    trials = [v[0] for v in results.values()]
    rows = [r for _, messages in results.values() for r in messages]
    c = WORKLOADS[name]
    air = sum(float(t["air_s"]) for t in trials)
    total = {k: sum(int(t[k]) for t in trials) for k in COUNTS}
    for k in ("extra_receipts", "delayed_receipts", "deferred_searches", "early_searches"):
        total[k] = sum(int(t.get(k, 0)) for t in trials)
    summary = dict(case=name, policy=mode, nodes=c.nodes, side_m=c.side, seeds=len(results),
                   **counts(rows), **total, air_s=air, air_per_post_s=air/len(rows),
                   tx_per_post=total["tx"]/len(rows), max_node_s=max(float(t["max3600_s"]) for t in trials))
    grouped = defaultdict(list)
    for r in rows:
        grouped[band(r)].append(r)
    by_distance = [dict(case=name, policy=mode, start=d, **counts(grouped[d])) for d in DISTANCES if grouped[d]]
    return summary, by_distance


def compare(name, treatment, base, grid):
    a, b = grid[name][treatment], grid[name][base]
    check(a.keys() == b.keys(), (name, "比較する試行番号が異なります"))
    diff = defaultdict(list)
    for seed, (ta, ra) in a.items():
        tb, rb = b[seed]
        check(ta["plan"] == tb["plan"] and [r["start_hops"] for r in ra] == [r["start_hops"] for r in rb],
              (name, seed, "投稿時の配置が異なります"))
        for k in RATES:
            diff[k].append(fmean(int(x[k])-int(y[k]) for x, y in zip(ra, rb)))
        diff["s600"].append(fmean(confirmed_600(x)-confirmed_600(y) for x, y in zip(ra, rb)))
        if name in REJOIN_CASES:
            diff["d_rejoin"].append(fmean(int(x["return120"])-int(y["return120"]) for x, y in zip(ra, rb)))
            diff["s_rejoin"].append(fmean(restored_signal(x)-restored_signal(y) for x, y in zip(ra, rb)))
        diff["air"].append((float(ta["air_s"]) - float(tb["air_s"])) / len(ra))
    out = dict(case=name, policy=treatment, reference=base, seeds=len(a), delta_air_s=fmean(diff["air"]))
    for k in RATES + ("s600", "d_rejoin", "s_rejoin"):
        # 同一試行内の報告は独立でない。試行ごと差を取ってからseedを復元抽出する。
        delta, low, high = "", "", ""
        if diff[k]:
            delta, low, high = paired_interval(diff[k]) if len(a) >= 8 else (100*fmean(diff[k]), "", "")
        out.update({k+"_pp": delta, k+"_low": low, k+"_high": high})
    return out


def audit_previous(folder, grid):
    """先行する mobile 比較の全列を突合。今回追加した欄は比較対象外。"""
    checked = set()
    n = 0
    for part in ("results", "hub"):
        for kind in ("trials", "messages"):
            seen = set()
            with (folder / part / (kind+".csv")).open(encoding="utf-8", newline="") as stream:
                for old in csv.DictReader(stream):
                    c, seed, seq = old["case"], int(old["seed"]), int(old.get("seq", 0))
                    t, rows = grid[c]["mobile"][seed]
                    key = (c, seed, seq)
                    check(key not in seen, key)
                    seen.add(key)
                    current = t if kind == "trials" else rows[seq-1]
                    check(all(current[k] == v for k, v in old.items()), ("旧記録との不一致", key))
                    if kind == "trials":
                        checked.add((c, seed))
                    else:
                        n += 1
    check(len(checked) == 312 and n == 13920, "先行試験に欠損")
    return {"trials": len(checked), "messages": n}


def analyze(folders, out, previous=None, replays=()):
    grid = defaultdict(lambda: defaultdict(dict))
    n = 0
    for folder in folders:
        for (case, mode, seed), totals, rows in runs(folder):
            results = grid[case][mode]
            check(seed not in results, (case, mode, seed, "重複"))
            results[seed] = (totals, rows)
            n += len(rows)
    # 分割実行・入力フォルダーの順序によって、再標本化や表示する試行を変えない。
    grid = {case: {mode: dict(sorted(grid[case][mode].items())) for mode in MODES if mode in grid[case]}
            for case in WORKLOADS if case in grid}
    summary, distance, paired, receipts, district, windows, stations = [], [], [], [], [], [], []
    info = dict(trials=sum(len(results) for m in grid.values() for results in m.values()),
                messages=n, specs={}, paired_ci="trial bootstrap, 2000 samples, 95%, minimum 8 trials")
    if previous:
        info["previous_mobile_all_fields"] = audit_previous(previous, grid)
    for name, methods in grid.items():
        modes = [m for m in MODES if m in methods]
        info["specs"][name] = {"policies": modes, "seeds": sorted(methods[modes[0]])}
        for i, mode in enumerate(modes):
            s, by_distance = summarize(name, mode, methods[mode])
            summary.append(s)
            distance.extend(by_distance)
            receipts.extend(receipts_by_hops(name, mode, methods[mode]))
            district.extend(district_summary(name, mode, methods[mode]))
            stations.extend(by_station(name, mode, methods[mode]))
            windows.extend(time_windows(name, mode, methods[mode]))
            for ref in modes[:i]:
                paired.append(compare(name, mode, ref, grid))
    events = load_events(replays, grid)
    assignments = assignment_comparisons(grid)
    choices = choice_summary(grid)
    notices = notice_summary(grid)
    info["replay_trials"] = len(events)
    info["replay_messages"] = sum(len(group) for group in events.values())
    out.mkdir(parents=True, exist_ok=False)
    save(out / "summary.csv", summary)
    save(out / "distance.csv", distance)
    save(out / "windows.csv", windows)
    if receipts:
        save(out / "receipts.csv", receipts)
    if district:
        save(out / "districts.csv", district)
        save(out / "stations.csv", stations)
    if assignments:
        save(out / "assignments.csv", assignments)
    if choices:
        save(out / "choices.csv", choices)
    if notices:
        save(out / "notices.csv", notices)
    if paired:
        save(out / "paired.csv", paired)
    (out / "audit.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    view(out / "index.html", grid, summary, distance, paired, events, district, windows, assignments,
         choices, stations, notices)
    print(f"{info['trials']} trials, {n} messages, {len(paired)} comparisons")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folders", nargs="+", type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--previous", type=Path, help="旧比較用フォルダ（任意。results と hub を含む）")
    p.add_argument("--replay", action="append", default=[], type=Path, help="再生用の送信記録（複数回指定可）")
    args = p.parse_args()
    analyze(args.folders, args.out, args.previous, args.replay)


if __name__ == "__main__":
    main()
