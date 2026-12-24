# -*- coding: utf-8 -*-
"""携帯局の個別通信を市街地規模で比較する。lpwa から python -m sim.municipal --help。"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import random
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from dataclasses import asdict, replace
from functools import partial
from pathlib import Path

from .defaults import router_params
from .mobile import run_plan
from .mobility import CASES, DRAIN, REJOIN, START, Case, Layout, Post, layout, radio_for, submissions


def _walk(name, n, *, side=None, rounds=20, gap=30, **changes):
    return replace(CASES["walk"], name=name, nodes=n, mode="unicast",
                   side=side or 230 * math.sqrt(n / 9), rounds=rounds, interval=gap,
                   dedup=True, size=60, **changes)


STANDARD = {case.name: case for case in (
    *(_walk(f"area{n}", n) for n in (9, 25, 49, 100, 225)),
    _walk("dense100", 100, side=230),
    _walk("busy100", 100, rounds=100, gap=6),
    _walk("burst100", 100, rounds=100, gap=6),
    _walk("cold100", 100, prekeyed=False),
    _walk("center", 100), _walk("edge", 100),
    _walk("steady", 100, rounds=100, gap=6),
    _walk("together", 100, rounds=100, gap=6),
)}
EXTRA = {case.name: case for case in (
    _walk("mobile_hub", 100), _walk("mobile_busy", 100, rounds=100, gap=6),
    _walk("sparse100", 100, side=1150), _walk("fast100", 100, speed=3),
    _walk("sf7_area100", 100), _walk("sf7_steady", 100, rounds=100, gap=6),
    _walk("area400", 400), _walk("area1000", 1000),
    _walk("dense225", 225, side=230),
    *(replace(_walk(f"rejoin{n}", n, gap=9), size=40) for n in (100, 225)),
    *(replace(_walk(k, 100, gap=9), size=40) for k in ("early100", "late100")),
    *(replace(_walk(k, 1000, rounds=100, gap=6), size=40) for k in ("city_one", "city_local", "city_burst")),
    replace(_walk("city_all", 1000, rounds=984, gap=.6), size=40),
    *(replace(_walk(k, 1000, rounds=100, gap=6), size=40) for k in ("city_notice", "city_choice")),
    *(replace(_walk(k, 1000, rounds=984, gap=.6), size=40) for k in ("city_all_notice", "city_all_choice")),
    _walk("hub225", 225), _walk("cold_hub", 100, prekeyed=False),
    _walk("hub_book", 100), _walk("hub_book225", 225),
    replace(STANDARD["steady"], name="reports", size=40),
    replace(STANDARD["steady"], name="probes", size=15),
    replace(STANDARD["area100"], name="long100", size=180),
)}
WORKLOADS = {**STANDARD, **EXTRA}
HUBS = {"center", "edge", "steady", "together", "mobile_hub", "mobile_busy",
        "sf7_steady", "hub225", "cold_hub", "hub_book", "hub_book225", "reports", "probes"}
RESTORE_AT = {"early100": 420, "rejoin100": REJOIN, "rejoin225": REJOIN, "late100": 660}
REJOIN_CASES = set(RESTORE_AT)
HUBS.update(REJOIN_CASES)
HUB_ONLY = {"hub_book", "hub_book225", "reports", "probes"} | REJOIN_CASES
BATCHES = {"burst100", "together", "city_burst"}
DESK_PAIRS = {"city_notice": "city_choice", "city_all_notice": "city_all_choice"}
OPTIONS = set(DESK_PAIRS) | set(DESK_PAIRS.values())
ALL_USERS = {"city_all", "city_all_notice", "city_all_choice"}
DISTRICTS = {"city_one", "city_local", "city_burst", "city_all"} | OPTIONS
MODES = {
    "mobile": dict(hop_limit=3),
    "hop7": dict(hop_limit=7),
    "municipal3": dict(hop_limit=3, municipal_routing=True),
    "municipal": dict(hop_limit=7, municipal_routing=True),
    "receipt7": dict(hop_limit=7, municipal_routing=True, adaptive_receipts=True),
    "desk7": dict(hop_limit=7, municipal_routing=True, station_announce_sec=120),
    "retry7": dict(hop_limit=7, municipal_routing=True, delayed_retries=True),
    "retrydesk7": dict(hop_limit=7, municipal_routing=True, delayed_retries=True, station_announce_sec=120),
    "return7": dict(hop_limit=7, municipal_routing=True, return_receipts=True),
    "adaptive7": dict(hop_limit=7, municipal_routing=True, return_receipts=True, adaptive_receipts=True),
    "municipal10": dict(hop_limit=10, municipal_routing=True),
    "wide16": dict(hop_limit=16, municipal_routing=True, extended_unicast=True),
    "wide20": dict(hop_limit=20, municipal_routing=True, extended_unicast=True),
    "return20": dict(hop_limit=20, municipal_routing=True, extended_unicast=True, return_receipts=True),
    "adaptive20": dict(hop_limit=20, municipal_routing=True, extended_unicast=True, return_receipts=True,
                       adaptive_receipts=True),
    "district7": dict(hop_limit=7, municipal_routing=True, station_announce_sec=120, station_announce_hops=2),
}


def city_contacts(case: Case) -> dict[int, int]:
    """16地区のうち自分の担当窓口を番号で事前指定。現在地による自動切替はしない。"""
    users = case.nodes - 16
    return {a: users + (6 if case.name == "city_one" else (a-1) % 16 + 1)
            for a in range(1, users+1)}


def _districts(case: Case, seed: int) -> tuple[Layout, list[Post]]:
    # 16局の窓口を含め全局が歩行。5人に1人は担当地区に縛られず市域全体を移動。
    side = case.side / 4
    site = layout(replace(case, side=side), seed)
    city = layout(case, seed)
    contacts = city_contacts(case)
    for a in site.positions:
        if a in contacts and a % 5 == 0:
            site.positions[a] = city.positions[a]
            site.tracks[a] = city.tracks[a]
            continue
        zone = (a-1) % 16 if a in contacts else a - len(contacts) - 1
        dx, dy = (zone % 4) * side, (zone // 4) * side
        x, y = site.positions[a]
        site.positions[a] = x+dx, y+dy
        site.tracks[a] = [(t, u+dx, v+dy) for t, u, v in site.tracks[a]]
    rng = random.Random(711000 + seed)
    # 投稿者は市域移動20人と地区内移動80人。単一窓口・分散窓口で投稿者を固定。
    if case.name in ALL_USERS:
        users = list(contacts)  # 窓口16局を除く全員が1回ずつ投稿する過負荷試験。
    else:
        users = rng.sample([a for a in contacts if a % 5 == 0], 20)
        users += rng.sample([a for a in contacts if a % 5 != 0], 80)
    rng.shuffle(users)
    posts = [Post(START + i * case.interval, a, i+1, contacts[a], False) for i, a in enumerate(users)]
    return site, posts


def _rejoin(case: Case, seed: int) -> tuple[Layout, list[Post]]:
    """両側とも歩行。分断中に一方の20局から、反対側の移動する担当局に個別報告。"""
    site = layout(case, seed)
    middle, hub = case.nodes // 2, case.nodes
    for a in site.positions:
        dx = 0 if a <= middle else case.side / 2
        # 窓口は右側の境界寄りを移動。送信者の分布と動きは方式によらない。
        scale = 0.10 if a == hub else 0.5
        track = [(t, dx + x * scale, y) for t, x, y in site.tracks[a]]
        site.tracks[a] = track
        site.positions[a] = track[0][1:]
    site.mask = {frozenset((a, b)) for a in site.positions for b in range(a+1, case.nodes+1)
                 if (a <= middle) == (b <= middle)}
    users = random.Random(712000 + seed).sample(range(1, middle+1), case.rounds)
    return site, [Post(START+i*case.interval, a, i+1, hub, False, "isolated", RESTORE_AT[case.name])
                  for i, a in enumerate(users)]


def plan(case: Case, seed: int) -> tuple[Layout, list[Post]]:
    """送信前に相手と時刻を確定。本部は識別番号だけを使い、位置や経路を通知しない。"""
    if case.name in REJOIN_CASES:
        return _rejoin(case, seed)
    if case.name in DISTRICTS:
        site, posts = _districts(case, seed)
    else:
        site = layout(case, seed)
        posts = submissions(case, seed) if case.name not in HUBS else []
    if case.name in HUBS:
        hub = case.nodes
        if case.name not in ("mobile_hub", "mobile_busy"):
            site.tracks.pop(hub, None)
            site.positions[hub] = (case.side * (0.05 if case.name == "edge" else 0.5), case.side * 0.5)
        rng = random.Random(622000 + seed)
        senders = list(range(1, hub))
        rng.shuffle(senders)
        # 旧比較と同じく99人からの報告後、直前の4人を除く1人にもう1度送ってもらう。
        senders.append(rng.choice(senders[:-4]))
        posts = [Post(START + i * case.interval, senders[i], i + 1, hub, False)
                 for i in range(case.rounds)]
    if case.name in BATCHES:
        posts = [replace(p, t=START + (i // 5) * 30) for i, p in enumerate(posts)]
    return site, posts


class DeskSelection:
    """局通知の受信履歴だけで候補を表示。比較のため、選択条件では全員が候補を承認すると仮定。"""
    def __init__(self, case):
        self.prefer = case.name in DESK_PAIRS.values()
        self.stations = tuple(sorted(set(city_contacts(case).values())))
        self.decisions = {}

    def setup(self, sim, posts):
        for post in posts:
            router = sim.nodes[post.src].router
            router.prepare_stations((post.target,) + tuple(s for s in self.stations if s != post.target))
            # 表示から送信まで10秒を見込む。GPS、移動予定、仮想無線の隣接情報は参照しない。
            sim.schedule(post.t-10, lambda r=router, p=post: self.observe(r, p))

    def observe(self, router, post):
        signal = router.station_signal(freshness=110)
        addr, age, hops = signal or ("", "", "")
        self.decisions[post.seq] = dict(home=post.target, hint=addr, hint_age_s=age, hint_hops=hops)

    def resolve(self, post):
        hint = self.decisions[post.seq]["hint"]
        return replace(post, target=hint) if self.prefer and hint else post


def trial(task, *, events=None, indexed=True, logs=None):
    name, mode, seed = task
    case = WORKLOADS[name]
    if (name in OPTIONS) != (mode == "district7"):
        raise ValueError("受付を選択する比較では district7 を指定してください")
    if MODES[mode].get("station_announce_sec") and name not in HUBS | OPTIONS:
        raise ValueError("担当局通知の試験には単一窓口の条件を指定してください")
    site, posts = plan(case, seed)
    radio = radio_for(case)
    params = router_params("routed_v2", sf=radio.sf, announce_sec=case.announce)
    params.update(role="CLIENT", airtime_cap_mode="priority", mobile_routing=True,
                  relay_slotting=True, route_feedback=True, **MODES[mode])
    registry = city_contacts(case) if name in DISTRICTS else case.nodes if name in HUB_ONLY else None
    selection = DeskSelection(case) if name in OPTIONS else None
    station = case.nodes if name in HUBS else None
    if selection:
        station = registry = selection.stations
    rows, totals = run_plan(case, mode, seed, radio, site, posts, params, detailed=True,
                            key_hub=registry, events=events, logs=logs,
                            index_receivers=indexed and case.nodes >= 64, station=station, selection=selection,
                            open_at=RESTORE_AT.get(name))
    if len(rows) != case.rounds or len({r["seq"] for r in rows}) != case.rounds:
        raise ValueError("投稿番号が重複または欠落")
    for r in rows:
        if name in REJOIN_CASES and (r["start_hops"] != "" or
                (r["arrival_s"] != "" and r["arrival_s"] + r["sent_s"] < RESTORE_AT[name])):
            raise ValueError("分断中に対岸に到達しています")
        if not (r["src"] != r["target"] and r["mode"] == "unicast" and
                r["d15"] <= r["d60"] <= r["d600"] and r["s60"] <= r["d60"]):
            raise ValueError(f"投稿または受信箱とACKが不整合 {r}")
        if r["signal_s"] != "" and (r["arrival_s"] == "" or r["signal_s"] < r["arrival_s"]):
            raise ValueError(f"配信前にACK {r}")
    return rows, totals


def manifest(cases, policies, seeds, step, indexed):
    return dict(receiver_index=indexed, cases={k: asdict(WORKLOADS[k]) for k in cases},
                policies={k: MODES[k] for k in policies}, seeds=seeds, seed_step=step,
                radio="sim.mobility.radio_for", settle_s=START, drain_s=DRAIN,
                role="CLIENT", mobile_routing=True, airtime_cap_mode="priority",
                resend_on_recovery=True, group=False, hub=sorted(HUBS.intersection(cases)),
                batches=sorted(BATCHES.intersection(cases)), hub_only=sorted(HUB_ONLY.intersection(cases)),
                districts=sorted(DISTRICTS.intersection(cases)),
                restore_at={k: RESTORE_AT[k] for k in cases if k in REJOIN_CASES})


def _recorded_trial(task, *, indexed, record_seed, logs=None):
    events = [] if task[2] == record_seed else None
    rows, totals = trial(task, indexed=indexed, events=events, logs=logs)
    return rows, totals, events


def main(argv=None):
    from .municipal_replay import pack_record

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="新しいディレクトリ")
    parser.add_argument("--cases", nargs="+", choices=WORKLOADS, default=list(STANDARD))
    parser.add_argument("--policies", nargs="+", choices=MODES, default=["mobile", "hop7", "municipal"])
    parser.add_argument("--start", type=int, default=41003)
    parser.add_argument("--seeds", type=int, default=24)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--reference-radio", action="store_true", help="全局を走査し、候補の絞り込みを行わない")
    parser.add_argument("--record-first", action="store_true", help="先頭の試行を再生用のevents.jsonlにも記録")
    parser.add_argument("--logs", action="store_true", help="実機と同形式の局別ログも保存する。小規模な試験用")
    args = parser.parse_args(argv)
    if any((name in OPTIONS) != (mode == "district7") for name in args.cases for mode in args.policies):
        parser.error("複数受付の通知試験は city_notice, city_choice, city_all_notice, city_all_choice と district7 専用です")
    if any(MODES[m].get("station_announce_sec") for m in args.policies) and set(args.cases) - (HUBS | OPTIONS):
        parser.error("窓口通知には単一窓口の条件を指定してください")
    if (min(args.jobs, args.seeds) <= 0 or args.start < 0 or len(args.cases) != len(set(args.cases))
            or len(args.policies) != len(set(args.policies))):
        parser.error("正の試行数・並列数、非負の開始seed、重複のない条件と方式を指定してください")
    # 移動経路の乱数系列は100*seed+局番号。1000局でも別試行と重ならない間隔を使う。
    step = max(7, math.ceil(max(WORKLOADS[c].nodes for c in args.cases) / 100))
    if args.start + (args.seeds - 1) * step > 65535:
        parser.error("実験番号の上限は65535です")
    seeds = [args.start + i * step for i in range(args.seeds)]
    spec = manifest(args.cases, args.policies, seeds, step, not args.reference_radio)
    tasks = [(c, m, s) for s in seeds for c in args.cases for m in args.policies]
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "manifest.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
    with ((args.out / "messages.csv").open("x", newline="", encoding="utf-8") as messages,
          (args.out / "trials.csv").open("x", newline="", encoding="utf-8") as trials,
          ((args.out / "events.jsonl").open("x", encoding="utf-8") if args.record_first else nullcontext()) as timeline,
          ProcessPoolExecutor(max_workers=args.jobs) as pool):
        plans = {}
        simulate = partial(_recorded_trial, indexed=not args.reference_radio,
                           logs=args.out / "logs" if args.logs else None,
                           record_seed=seeds[0] if args.record_first else None)
        for i, (rows, totals, events) in enumerate(pool.map(simulate, tasks), start=1):
            if i == 1:
                writer = csv.DictWriter(messages, fieldnames=list(rows[0]))
                fields = list(totals)
                if any(MODES[m].get("adaptive_receipts") for m in args.policies):
                    fields.extend(f for f in ("extra_receipts", "delayed_receipts") if f not in fields)
                if any(MODES[m].get("delayed_retries") for m in args.policies):
                    fields.extend(f for f in ("deferred_searches", "early_searches") if f not in fields)
                summary = csv.DictWriter(trials, fieldnames=fields, restval=0)
                writer.writeheader()
                summary.writeheader()
            key = (totals["case"], totals["seed"])
            if plans.setdefault(key, totals["plan"]) != totals["plan"]:
                raise ValueError(f"比較条件の移動・投稿が異なります {key}")
            writer.writerows(rows)
            summary.writerow(totals)
            if events is not None:
                record = pack_record(tasks[i-1], rows, totals, events)
                timeline.write(json.dumps(record, separators=(",", ":")) + "\n")
                timeline.flush()
            if i % 10 == 0 or i == len(tasks) or WORKLOADS[totals["case"]].nodes >= 400:
                messages.flush()
                trials.flush()
                print(f"{i} / {len(tasks)} trials", flush=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    main()
