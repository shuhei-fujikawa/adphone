# -*- coding: utf-8 -*-
"""実機の経路・送受信箱を通す固定本部向けの比較。lpwa から python -m sim.field_routing --help。"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from mesh.bleproto import BROADCAST
from mesh.reliable import ReliableRouter
from .defaults import router_params
from .engine import Simulator
from .faults import FaultSchedule
from .gateway_harness import GatewayHarness
from .metrics import exp_payload, parse_exp_id
from .radio import RadioParams
from .scenarios import _restart_factory, _send, _share_keys

HQ = 5
START = 180.0
STOP = 150.0


@dataclass(frozen=True)
class Case:
    name: str
    layout: str
    mode: str = "group"
    size: int = 64
    period: float = 45.0
    sources: tuple[int, ...] = (1,)
    spacing: float = 0.0
    rounds: int = 5
    stop: int | None = None
    down_for: float | None = None
    prekeyed: bool = True
    cut_mode: str = "blackout"
    cap: str = "legacy"
    drain: float = 600.0
    jitter: float = 0.0
    cut_tail: bool = False
    stop_at: float = STOP
    margin_db: float = 16.0
    shadowing_db: float = 0.0
    packet_error_rate: float = 0.01


@dataclass(frozen=True)
class Policy:
    relay_slotting: bool = False
    route_feedback: bool = False
    resend_on_recovery: bool = True
    msg_dedup: bool = False
    fixed_relays: tuple[int, ...] = ()
    retry_offsets: tuple[float, ...] = ()
    mute_leaves: bool = False
    assign_slots: bool = False
    relay_recovery: bool = False


POLICIES = {
    "base": Policy(),  # 再送バグ修正後、新規セットアップの設定
    "slots": Policy(relay_slotting=True),
    "feedback": Policy(route_feedback=True),
    "via_relay": Policy(route_feedback=True, relay_recovery=True),
    "both": Policy(relay_slotting=True, route_feedback=True),
    "timer": Policy(resend_on_recovery=False),
    "dedup": Policy(msg_dedup=True),
    "backbone": Policy(fixed_relays=(2, 3, 4)),
    "offset": Policy(retry_offsets=(0, 10, 20)),
    "slots_offset": Policy(relay_slotting=True, retry_offsets=(0, 10, 20)),
    "feedback_offset": Policy(route_feedback=True, retry_offsets=(0, 10, 20)),
    "hub": Policy(fixed_relays=(4,), mute_leaves=True),
    "hub_offset": Policy(fixed_relays=(4,), mute_leaves=True, retry_offsets=(0, 10, 20)),
    "hub_slots_offset": Policy(fixed_relays=(4,), mute_leaves=True, relay_slotting=True,
                               retry_offsets=(0, 10, 20)),
    "dual": Policy(fixed_relays=(4, 6), mute_leaves=True),
    "dual_offset": Policy(fixed_relays=(4, 6), mute_leaves=True, retry_offsets=(0, 10, 20)),
    "dual_slots_offset": Policy(fixed_relays=(4, 6), mute_leaves=True, relay_slotting=True,
                                retry_offsets=(0, 10, 20)),
    "dual_assigned": Policy(fixed_relays=(4, 6), mute_leaves=True, relay_slotting=True,
                            retry_offsets=(0, 10, 20), assign_slots=True),
    "dual_dedup": Policy(fixed_relays=(4, 6), mute_leaves=True, relay_slotting=True,
                         retry_offsets=(0, 10, 20), assign_slots=True, msg_dedup=True),
}

# 計測する全局は各条件で共通。送信元だけを除き、受信不能でも到達率の分母には残す。
SHELTERS = (1, 2, 3)
LINE = Case("line", "line")
SYNC = Case("sync", "junction", sources=SHELTERS)
RING = Case("ring", "ring")
RETURN = Case("relay_return", "line", "unicast", period=60, stop=3, down_for=600, drain=1800)
GRID = Case("grid20", "grid", "mixed", period=60, sources=(1, 6, 11, 16), spacing=15,
            margin_db=6.0, shadowing_db=4.0)
DUAL = Case("dual", "two_hubs", sources=SHELTERS, spacing=15)
CASES = {c.name: c for c in [
    LINE, replace(LINE, name="line_long", size=100),
    replace(LINE, name="line_burst", period=5),
    replace(LINE, name="line_long_burst", period=5, size=100),
    replace(LINE, name="partition", stop=3),
    Case("diamond", "diamond"), Case("diamond_filter", "diamond", cut_mode="filter"),
    RING, replace(RING, name="ring_loss", stop=2, down_for=150),
    replace(RING, name="ring_3_down", stop=3),
    replace(RING, name="ring_unicast", mode="unicast", stop=2, down_for=150),
    SYNC, replace(SYNC, name="stagger", spacing=15),
    replace(SYNC, name="near_sync", jitter=2),
    replace(SYNC, name="near_sync_unicast", mode="unicast", jitter=2),
    replace(SYNC, name="sync_unicast", mode="unicast"),
    replace(SYNC, name="stagger_unicast", mode="unicast", spacing=15),
    replace(SYNC, name="mixed", mode="mixed", spacing=5),
    replace(SYNC, name="mixed_short", mode="mixed", size=60, spacing=5),
    DUAL, replace(DUAL, name="dual_loss", stop=4, down_for=150),
    replace(DUAL, name="dual_cold", prekeyed=False),
    replace(DUAL, name="dual_filter", cut_mode="filter"),
    replace(DUAL, name="dual_sync", spacing=0),
    replace(DUAL, name="dual_unicast_loss", mode="unicast", stop=4, down_for=150),
    replace(DUAL, name="dual_sync_loss", spacing=0, stop=4, down_for=150),
    replace(DUAL, name="dual_unicast_sync", mode="unicast", spacing=0),
    replace(DUAL, name="dual_mixed", mode="mixed", spacing=5),
    RETURN, replace(RETURN, name="hq_return", stop=HQ),
    GRID, replace(GRID, name="grid20_cold", prekeyed=False),
    replace(SYNC, name="busy", mode="mixed", period=9, spacing=3, rounds=50, cap="priority"),
]}
MAIN_CASES = tuple(CASES)
CASES.update({
    "relay_blocked": replace(RETURN, name="relay_blocked", cut_tail=True),
    "unrelated_return": replace(RETURN, name="unrelated_return", layout="spur", stop=6, cut_tail=True),
})
RECOVERY_CASES = ("relay_return", "hq_return", "relay_blocked", "unrelated_return")
HOURLY_CASES = ("hour60", "hour45", "hour30", "hour45_sync", "hour45_short")
for _case, _period in zip(HOURLY_CASES, (60, 45, 30, 45, 45)):
    CASES[_case] = replace(DUAL, name=_case, period=_period, rounds=3600 // _period, cap="priority",
                           mode="mixed", spacing=0 if _case == "hour45_sync" else _period / 3,
                           size=60 if _case == "hour45_short" else 64)


def _margin_cases():
    good = replace(CASES["hour45"], jitter=2.0, cut_mode="filter", stop_at=START + 900)
    weak = replace(good, margin_db=6.0, shadowing_db=4.0, packet_error_rate=0.05)
    for label, template in (("good", good), ("weak", weak),
                            ("slower", replace(weak, period=60, spacing=20, rounds=60)),
                            ("closer", replace(weak, margin_db=12.0))):
        if label in ("good", "weak"):
            yield replace(template, name=f"hour_{label}")
        for hub in (4, 6):
            yield replace(template, name=f"hour_{label}_{hub}", stop=hub, down_for=1800)


MARGIN_CASES = {c.name: c for c in _margin_cases()}
CASES.update(MARGIN_CASES)


def policies_for(case: Case) -> tuple[str, ...]:
    names = ["base"]
    if case.mode != "unicast":
        names.append("slots")
    if case.mode != "group":
        names.append("feedback")
    if case.mode == "mixed":
        names.append("both")
    if case.layout == "line" and case.mode == "group" and not case.stop:
        names.append("backbone")
    if case.drain > 600:
        names.append("timer")
    if case.name in ("sync_unicast", "mixed", "mixed_short", "busy"):
        names.append("dedup")
    if case.layout == "two_hubs":
        names.extend(("hub_offset", "dual", "dual_offset"))
        if case.mode != "unicast":
            names.extend(("hub_slots_offset", "dual_slots_offset"))
        names.append("dual_assigned")
    if case.layout == "junction":
        names.append("offset")
        if case.mode != "unicast":
            names.append("slots_offset")
        if case.mode != "group":
            names.append("feedback_offset")
        names.extend(("hub", "hub_offset"))
        if case.mode != "unicast":
            names.append("hub_slots_offset")
    return tuple(names)


def layout(case: Case, radio: RadioParams):
    """座標の単位は仮想距離。格子のみマスクなしで、リンクごとの遮蔽を含める。"""
    d = radio.nominal_range_m(margin_db=case.margin_db)
    if case.layout == "grid":
        return {i + 1: (i % 5 * d, i // 5 * d) for i in range(20)}, None
    if case.layout in ("line", "spur"):
        pos = {a: (a * d, 0.0) for a in range(1, 6)}
        edges = [(i, i + 1) for i in range(1, 5)]
        if case.layout == "spur":
            pos[6] = (2 * d, d)
            edges.append((2, 6))
    elif case.layout in ("diamond", "ring"):
        order = (1, 2, 5, 3) if case.layout == "diamond" else (1, 2, 5, 4, 3)
        angle = 2 * math.pi / len(order)
        r = d / (2 * math.sin(angle / 2))
        pos = {a: (r * math.cos(i * angle), r * math.sin(i * angle)) for i, a in enumerate(order)}
        edges = list(zip(order, order[1:] + order[:1]))
    elif case.layout == "junction":
        pos = {1: (-d, 0), 2: (0, d), 3: (0, -d), 4: (0, 0), 5: (d, 0)}
        edges = [(a, 4) for a in (1, 2, 3, 5)]
    elif case.layout == "two_hubs":
        x = math.sqrt(3) * d / 2
        pos = {1: (-x, 0), 2: (-x, d / 4), 3: (-x, -d / 4), 5: (x, 0),
               4: (0, d / 2), 6: (0, -d / 2)}
        edges = [(a, hub) for a in (1, 2, 3, 5) for hub in (4, 6)]
    else:
        raise ValueError(case.layout)
    return pos, set(map(frozenset, edges))


def submissions(case: Case, seed: int):
    """1 局 1 通を助走に使う。以後、各投稿を同じ送信元内の連番で追跡する。"""
    rng = random.Random(seed + 100_000)
    for seq in range(case.rounds + 1):
        for i, src in enumerate(case.sources):
            at = 80 + 18 * i if not seq else START + case.period * (seq - 1) + case.spacing * i
            if seq and case.jitter:
                at += rng.uniform(0, case.jitter)
            group = case.mode == "group" or (case.mode == "mixed" and (seq + i) % 2 == 0)
            yield at, src, seq, BROADCAST if group else HQ


def trial(case: Case, policy_name: str, seed: int) -> tuple[list[dict], dict]:
    """同じ seed は同じ初期配置・乱数列から開始する。経路が変われば消費順は変わる。"""
    policy = POLICIES[policy_name]
    radio = RadioParams(sf=9, bw_hz=125_000, shadowing_sigma_db=case.shadowing_db,
                        packet_error_rate=case.packet_error_rate)
    positions, mask = layout(case, radio)
    params = router_params("routed_v2", sf=radio.sf, hop_limit=3)
    params.update(relay_slotting=policy.relay_slotting, route_feedback=policy.route_feedback,
                  relay_recovery=policy.relay_recovery,
                  role="CLIENT_MUTE" if policy.mute_leaves else "CLIENT",
                  roles={a: "ROUTER" for a in policy.fixed_relays}, airtime_cap_mode=case.cap)
    signals = {}

    def options(ctx):
        def event(name, info):
            addr = ctx.address
            sim.metrics.on_router_event(addr, name, info, sim.now)
            harness.forward_event(addr, name, info)
            if name in ("delivered", "broadcast_relayed"):
                row = harness.stores[addr].outbox_by_mesh_id(info["msg_id"])
                if row is not None:
                    # 送信箱が再送して mesh_msg_id が変わっても、元の投稿をたどる。
                    ident = parse_exp_id(row.payload)
                    signals.setdefault(ident, sim.now)
        offset = dict(zip(case.sources, policy.retry_offsets)).get(ctx.address, 0)
        slot = None
        if policy.assign_slots and ctx.address in policy.fixed_relays:
            slot = policy.fixed_relays.index(ctx.address)
        return dict(params, on_event=event, retry_offset_sec=offset, fixed_relay_slot=slot)

    sim = Simulator(positions, lambda ctx: ReliableRouter(ctx, **options(ctx)), radio, seed=seed,
                    mask=mask, cut_mode=case.cut_mode)
    if case.prekeyed:
        _share_keys(sim)
    harness = GatewayHarness(sim, resend_on_recovery=policy.resend_on_recovery,
                             msg_dedup=policy.msg_dedup)
    try:
        harness.attach_all()
        if case.stop is not None:
            sim.stop_node(case.stop, case.stop_at, case.down_for, _restart_factory(ReliableRouter, options))
        if case.cut_tail:
            faults = FaultSchedule()
            faults.add_down(4, HQ, case.stop_at, float("inf"))
            faults.finalize()
            sim.apply_faults(faults)
        schedule = list(submissions(case, seed))
        for when, src, seq, dest in schedule:
            ident = (seed, src, seq)
            data = exp_payload(*ident, b"x" * case.size)
            sim.schedule(when, lambda s=src, d=dest, p=data, k=ident:
                         _send(sim, s, d, p, repeat=k[2] > 0, exp_id=k, harness=harness))
        sim.run(max(t for t, *_ in schedule) + case.drain)
        return measure(sim, harness, case, policy_name, seed, schedule, signals)
    finally:
        for store in harness.stores.values():
            store.db.close()


def measure(sim, harness, case, policy_name, seed, schedule, signals):
    arrivals = defaultdict(lambda: defaultdict(list))
    for addr, store in harness.stores.items():
        for data, at in store.db.execute("SELECT payload, received_at FROM inbox ORDER BY seq"):
            ident = parse_exp_id(data)
            if ident is None or ident[1] == addr:
                continue    # 送信元での全体あての表示は受信実績に含めない
            arrivals[ident][addr].append(at)
    records = {tuple(r["exp_id"]): r for r in sim.metrics.records()}
    if len(records) != len(schedule):
        raise RuntimeError("投稿と実験 ID が一致しません")
    common = dict(case=case.name, policy=policy_name, seed=seed)
    rows = []
    for at, src, seq, dest in schedule:
        if not seq:
            continue
        ident = (seed, src, seq)
        rec = records[ident]
        received = arrivals[ident]
        times = received.get(HQ, [])
        if rec["receivers"].get(str(HQ)) != (times[0] if times else None):
            raise RuntimeError(f"受信記録と本部の受信箱が不一致: {ident}")
        lag = times[0] - at if times else None
        signal = signals[ident] - at if ident in signals else None
        eligible = set(sim.nodes) - {src} if dest == BROADCAST else {HQ}
        covered = sum(a in received and received[a][0] <= at + 60 for a in eligible)
        restart = case.stop_at + case.down_for if case.down_for is not None else None
        during = case.stop is not None and case.stop_at <= at and (restart is None or at < restart)
        after = int(bool(times) and times[0] <= restart + 120) if during and restart is not None else ""
        batch = START + case.period * (seq - 1)
        rows.append(dict(**common, src=src, seq=seq, mode="group" if dest == BROADCAST else "unicast",
                         outage=int(during),
                         size=case.size, sent_s=at, arrival_s=round(lag, 6) if lag is not None else "",
                         signal_s=round(signal, 6) if signal is not None else "",
                         **{f"d{t}": int(lag is not None and lag <= t) for t in (60, 120, 600)},
                         batch60=int(bool(times) and times[0] <= batch + 60),
                         s60=int(signal is not None and signal <= 60), covered60=covered,
                         targets=len(eligible), by_restart120=after,
                         extra_inbox=len(times[1:]), network_tx=rec["tx_count"],
                         airtime_s=round(rec["airtime"], 8), resends=rec["resends"]))
    m = sim.metrics
    stats = Counter()
    for router in [node.router for node in sim.nodes.values()] + sim.retired_routers:
        stats.update(vars(router.stats))
    totals = dict(**common, n=len(rows), rx=sum(m.rx_results.values()), collisions=m.rx_results["collision"],
                  half_duplex=m.rx_results["half_duplex"], tx=sum(m.tx_by_kind.values()),
                  airtime_s=round(sum(m.airtime_by_node.values()), 8),
                  max60_s=round(m.max_airtime_in_window(60), 8),
                  max3600_s=round(m.max_airtime_in_window(3600), 8),
                  cap_drops=sum(v for k, v in stats.items() if k.startswith("cap_drops_")),
                  **{k: stats[k] for k in ("broadcast_retries", "relay_cancelled", "direct_sent",
                                            "flood_sent", "hop_retries", "budget_drops")})
    return rows, totals


def _run(task):
    return trial(*task)


def _write(out, writer, rows):
    if writer is None:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
    writer.writerows(rows)
    return writer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="結果を入れる新規ディレクトリ")
    parser.add_argument("--cases", nargs="+", choices=CASES)
    study = parser.add_mutually_exclusive_group()
    study.add_argument("--recovery", action="store_true", help="中間局の復帰の追加試験")
    study.add_argument("--hourly", action="store_true", help="1 時間の継続報告の追加試験")
    study.add_argument("--margin", action="store_true", help="遮蔽と片系停止を重ねる 1 時間試験")
    parser.add_argument("--policies", nargs="+", choices=POLICIES, help="省略時は条件ごとの比較対象")
    parser.add_argument("--start", type=int)
    parser.add_argument("--seeds", type=int)
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    if args.margin:
        args.cases = args.cases or tuple(MARGIN_CASES)
        args.policies = args.policies or ("base", "hub_slots_offset", "dual_assigned")
        if args.start is None:
            args.start = 4001
    elif args.hourly:
        args.cases = args.cases or HOURLY_CASES
        args.policies = args.policies or ("base", "hub_slots_offset", "dual_assigned", "dual_dedup")
        if args.start is None:
            args.start = 3001
    if args.seeds is None:
        args.seeds = 50 if args.hourly or args.margin else 100
    if args.start is None:
        args.start = 2001 if args.recovery else 1001
    if args.cases is None:
        args.cases = RECOVERY_CASES if args.recovery else MAIN_CASES
    if args.recovery and not args.policies:
        args.policies = ("base", "feedback", "via_relay")
    if args.start < 1 or args.seeds < 1 or args.start + args.seeds > 65536 or args.jobs < 1:
        parser.error("seed は 1〜65535、試行数と jobs は正の数")
    if len(set(args.cases)) != len(args.cases) or (args.policies and len(set(args.policies)) != len(args.policies)):
        parser.error("同じ条件や方式を二度指定できません")
    names = {k: args.policies or policies_for(CASES[k]) for k in args.cases}
    tasks = [(CASES[k], policy, seed) for k in args.cases for policy in names[k]
             for seed in range(args.start, args.start + args.seeds)]
    args.out.mkdir(parents=True, exist_ok=False)
    stop_times = {CASES[k].stop_at for k in args.cases}
    manifest = dict(first_seed=args.start, seeds=args.seeds, runs=len(tasks), comparisons=names,
                    hq=HQ, start=START, stop=next(iter(stop_times)) if len(stop_times) == 1 else None,
                    cases={k: asdict(CASES[k]) for k in args.cases},
                    policies={k: asdict(p) for k, p in POLICIES.items()})
    with (args.out / "manifest.json").open("w", encoding="utf-8") as out:
        json.dump(manifest, out, indent=2, ensure_ascii=False)
    pool = ProcessPoolExecutor(args.jobs) if args.jobs > 1 else None
    try:
        results = pool.map(_run, tasks, chunksize=4) if pool else map(_run, tasks)
        with (args.out / "messages.csv").open("w", newline="", encoding="utf-8") as msgs, \
                (args.out / "trials.csv").open("w", newline="", encoding="utf-8") as runs:
            mw = tw = None
            for i, (rows, totals) in enumerate(results, 1):
                mw = _write(msgs, mw, rows)
                tw = _write(runs, tw, [totals])
                if i % args.seeds == 0:
                    print(i, "/", len(tasks), totals["case"], totals["policy"], flush=True)
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)


if __name__ == "__main__":
    main()
