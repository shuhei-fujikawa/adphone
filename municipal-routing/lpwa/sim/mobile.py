# -*- coding: utf-8 -*-
"""携帯局同士の中継と経路交代を比較。lpwa から python -m sim.mobile --help。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

from mesh import packet as P
from mesh.explog import ExpLog
from mesh.gateway import unwrap_app_mid
from mesh.reliable import ReliableRouter
from .defaults import router_params
from .engine import Simulator
from .gateway_harness import GatewayHarness
from .metrics import exp_payload, parse_exp_id
from .mobility import (CASES, CHECKINS, CONTACTS, DRAIN, HOURLY, LOAD, OVERLAP, RADIO, REJOIN,
                       SHIFT, STANDARD, layout, radio_for, submissions)
from .scenarios import _send, _share_keys

TUNED = dict(relay_slotting=True, route_feedback=True)
POLICIES = {
    "base": {},
    "tuned": TUNED,
    "ttl90": dict(TUNED, route_ttl=90.0),
    "mobile": dict(TUNED, mobile_routing=True),
    "paced": dict(TUNED, mobile_routing=True, mobile_pacing=True),
    "wait30": dict(TUNED, mobile_routing=True, retry_offset_sec=30.0),
    "carry": dict(TUNED, mobile_routing=True, group_carry=True),
    "checkin": dict(TUNED, mobile_routing=True, group_carry=True, carry_checkin=True),
}


def fingerprint(site, posts):
    """方式ごとに同じ移動と同じ投稿を使ったか検査するための識別子。"""
    mask = sorted(sorted(pair) for pair in site.mask) if site.mask is not None else None
    plan = [site.positions, site.tracks, mask, site.stop, [asdict(p) for p in posts]]
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()[:20]


def trial(case_name: str, policy: str, seed: int, trace=None, *, logs=None):
    case = CASES[case_name]
    radio = radio_for(case)
    site = layout(case, seed)
    posts = submissions(case, seed)
    params = router_params("routed_v2", sf=radio.sf, hop_limit=3, announce_sec=case.announce)
    params.update(role="CLIENT", airtime_cap_mode="priority", **POLICIES[policy])
    return run_plan(case, policy, seed, radio, site, posts, params, trace=trace, logs=logs)


def run_plan(case, policy, seed, radio, site, posts, params, *, trace=None, logs=None, detailed=False,
             key_hub=None, events=None, index_receivers=False, station=None, open_at=None, selection=None):
    """外部で固定した移動と投稿でも同じ無線・実装・受信箱を使う。経路計算には地形も位置も渡さない。"""
    signals, first, arrivals, distances = {}, {}, {}, {}
    common = dict(case=case.name, policy=policy, seed=seed)

    def factory(ctx):
        def event(name, info):
            if ctx.explog is not None:
                ctx.explog.router_event(name, info)
            sim.metrics.on_router_event(ctx.address, name, info, sim.now)
            harness.forward_event(ctx.address, name, info)
            if name in ("broadcast_relayed", "delivered"):
                row = harness.stores[ctx.address].outbox_by_mesh_id(info["msg_id"])
                if row is not None:
                    signals.setdefault(parse_exp_id(row.payload), sim.now)
        options = params
        stations = station if isinstance(station, tuple) else (station,)
        if params.get("station_announce_sec") and ctx.address not in stations:
            options = dict(params, station_announce_sec=0)
            if "station_announce_hops" in params:
                options["station_announce_hops"] = 0
        return ReliableRouter(ctx, on_event=event, **options)

    sim = Simulator(site.positions, factory, radio, seed=seed, mask=site.mask)
    for addr, track in site.tracks.items():
        sim.medium.set_track(addr, track)
    if index_receivers:
        sim.medium.index_receivers()
    if case.prekeyed:
        _share_keys(sim, hub=key_hub)
    harness = GatewayHarness(sim, resend_on_recovery=True, msg_dedup=case.dedup)
    if selection is not None:
        selection.setup(sim, posts)

    def observe(tx):
        # 任意の再生用ログ。試行識別子を引き継ぐ送信箱の再送も、同じ投稿に関連付ける。
        if events is not None and tx.meta.kind in ("origin", "retry", "relay", "ack"):
            record = sim.metrics._lookup(tx.meta.key)
            if record is not None and record.exp_id is not None:
                p = P.Packet.decode(tx.pkt)
                if p.type in (P.TYPE_DATA, *P.RECEIPT_TYPES):
                    events.append((record.exp_id[2], round(tx.start, 3), round(tx.end, 3),
                                   tx.sender, int(p.type in P.RECEIPT_TYPES)))
        # 当初のメッシュ ID の初回送信の経路。時間制限で送れず再送だけ通れば none。
        # 仮想無線の情報は Router に返さない。
        if trace is None and tx.meta.kind != "origin":
            return
        rec = sim.metrics.messages.get(tx.meta.key)
        if not rec:
            return
        pkt = P.Packet.decode(tx.pkt)
        if trace is not None:
            trace.append([round(tx.start, 4), round(tx.end, 4), tx.sender, tx.meta.kind,
                          *rec.exp_id[1:], pkt.attempt, pkt.frag_index, list(pkt.path)])
        if tx.meta.kind != "origin" or rec.exp_id in first:
            return
        path = (tx.sender,) + pkt.path + (pkt.dest,)
        if pkt.is_direct:
            # 感度以上の平均受信電力、稼働中、許可区間の全てを満たすか。個別フレームの成否とは別。
            ok = all(sim.nodes[b].alive and not sim.medium.masked(a, b)
                     and sim.medium.mean_rssi(a, b, tx.start) >= radio.sensitivity
                     for a, b in zip(path, path[1:]))
            first[rec.exp_id] = ("-".join(map(str, path)), int(not ok))
        else:
            first[rec.exp_id] = ("group" if pkt.dest == P.BROADCAST_ADDR else "flood", "")

    def delivered(addr, d):
        if addr == d.src:
            return
        ident = parse_exp_id(unwrap_app_mid(d.payload)[1])
        # 分割データは完成に寄与した最後の片。鍵待ち解除の通知そのものを経路に数えない。
        raw = sim.nodes[addr].receiving
        pkt = P.Packet.decode(raw) if raw else None
        path, how = "", "deferred"
        if (pkt and pkt.type in (P.TYPE_DATA, P.TYPE_GROUP_DATA)
                and (pkt.src, pkt.msg_id, pkt.dest) == (d.src, d.msg_id, d.dest)):
            path = "-".join(map(str, (pkt.src, *pkt.path[:pkt.hops_taken], addr)))
            how = "carry" if pkt.is_carried else "direct" if pkt.is_direct else "flood"
        arrivals.setdefault((ident, addr), (d.hops, path, how))

    def send(post):
        if selection is not None:
            post = selection.resolve(post)
        dest = P.BROADCAST_ADDR if post.group else post.target
        key = (seed, post.src, post.seq)
        payload = exp_payload(*key, b"x" * case.size)
        distances[key] = sim.hop_distances(post.src, until=post.target).get(post.target, "")
        _send(sim, post.src, dest, payload, repeat=bool(post.seq), exp_id=key, harness=harness)

    try:
        if logs is not None:
            run_id = f"{case.name}-{policy}-{seed}"
            folder = Path(logs) / run_id
            folder.mkdir(parents=True, exist_ok=False)
            for addr, node in sim.nodes.items():
                node.explog = ExpLog(str(folder / f"{addr}.jsonl"), addr, run_id,
                                     sf=radio.sf, bw_hz=radio.bw_hz, program="sim",
                                     wall=lambda: sim.now, mono=lambda: sim.now, condition=policy)
                node.explog.attach(node)
        harness.attach_all()
        if open_at is not None:
            # 電波モデルだけを切り替える。復旧時刻は局・アプリに知らせない。
            sim.schedule(open_at, lambda: setattr(sim.medium, "mask", None))
        sim.air_hooks.append(observe)
        sim.deliver_hooks.append(delivered)
        if site.stop is not None:
            sim.stop_node(site.stop, 150.0)
        if case.layout == "pass" and case.call_at is not None:
            sim.schedule(case.call_at, sim.nodes[5].router.announce)
        for post in posts:
            sim.schedule(post.t, lambda p=post: send(p))
        sim.run(max(p.t for p in posts if p.seq) + DRAIN)
        boxes = defaultdict(lambda: defaultdict(list))
        for addr, store in harness.stores.items():
            for data, at in store.db.execute("SELECT payload, received_at FROM inbox ORDER BY seq"):
                ident = parse_exp_id(data)
                if ident and ident[1] != addr:
                    boxes[ident][addr].append(at)
        records = {tuple(r["exp_id"]): r for r in sim.metrics.records()}
        if len(records) != len(posts):
            raise ValueError("投稿数と記録数が不一致")
        rows = []
        for p in posts:
            if not p.seq:
                continue
            if selection is not None:
                p = selection.resolve(p)
            ident = (seed, p.src, p.seq)
            rec, received = records[ident], boxes[ident]
            times = received.get(p.target, ())
            if rec["receivers"].get(str(p.target)) != (times[0] if times else None):
                raise ValueError("アプリ到達と受信箱が不一致")
            elapsed = times[0] - p.t if times else None
            signal = signals[ident] - p.t if ident in signals else None
            eligible = set(site.positions) - {p.src} if p.group else {p.target}
            path, weak = first.get(ident, ("none", ""))
            hops, final, how = arrivals.get((ident, p.target), ("", "", ""))
            wake = ""
            if p.phase == "isolated" and p.marker is not None:
                wake = int(bool(times) and times[0] <= p.marker + 120)
            rows.append(dict(**common, src=p.src, target=p.target, seq=p.seq,
                             mode="group" if p.group else "unicast", phase=p.phase,
                             marker_s=p.marker if p.marker is not None else "", sent_s=p.t,
                             arrival_s=round(elapsed, 7) if elapsed is not None else "",
                             signal_s=round(signal, 7) if signal is not None else "",
                             **{f"d{t}": int(elapsed is not None and elapsed <= t) for t in (15, 60, 600)},
                             s60=int(signal is not None and signal <= 60), return120=wake,
                             covered60=sum(a in received and received[a][0] <= p.t + 60 for a in eligible),
                             targets=len(eligible), start_hops=distances[ident],
                             first_path=path, weak_direct=weak, delivered_hops=hops,
                             arrival_path=final, arrival_kind=how,
                             extra_inbox=len(times[1:]), network_tx=rec["tx_count"],
                             air_s=round(rec["airtime"], 8), resends=rec["resends"]))
            if selection is not None:
                rows[-1].update(selection.decisions[p.seq])
        m = sim.metrics
        stats = Counter()
        for node in sim.nodes.values():
            stats.update(vars(node.router.stats))
        totals = dict(**common, plan=fingerprint(site, posts), n=len(rows),
                      rx=sum(m.rx_results.values()), collisions=m.rx_results["collision"],
                      half_duplex=m.rx_results["half_duplex"], tx=sum(m.tx_by_kind.values()),
                      air_s=round(sum(m.airtime_by_node.values()), 8),
                      max3600_s=round(m.max_airtime_in_window(3600), 8),
                      cap_drops=sum(v for k, v in stats.items() if k.startswith("cap_drops_")),
                      announces=m.tx_by_kind["announce"],
                      **{k: stats[k] for k in ("carried", "direct_sent", "flood_sent", "retries", "hop_retries",
                                               "hop_failures", "nacks_received", "relay_cancelled",
                                               "broadcast_retries")})
        if params.get("mobile_pacing"):
            totals["paced_relays"] = stats["paced_relays"]
        if detailed:
            totals.update(ack_tx=m.tx_by_kind["ack"], relay_tx=m.tx_by_kind["relay"],
                          ack_copies=stats["ack_copies"], key_requests=stats["key_requests"],
                          short_searches=stats["short_searches"], bad_packets=stats["bad_packet"],
                          paused=stats["paused_retries"], pressure=stats["pressure_searches"])
            if params.get("adaptive_receipts"):
                totals.update(extra_receipts=stats["extra_receipts"], delayed_receipts=stats["delayed_receipts"])
            if params.get("delayed_retries"):
                totals.update(deferred_searches=stats["deferred_searches"], early_searches=stats["early_searches"])
        return rows, totals
    finally:
        for store in harness.stores.values():
            store.db.close()
        for node in sim.nodes.values():
            if node.explog is not None:
                node.explog.close()


def _run(task):
    case, policy, seed, logs = task
    return trial(case, policy, seed, logs=logs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="未作成の結果フォルダ")
    study = parser.add_mutually_exclusive_group()
    study.add_argument("--hourly", action="store_true")
    study.add_argument("--contacts", action="store_true")
    study.add_argument("--checkins", action="store_true")
    study.add_argument("--load", action="store_true")
    study.add_argument("--radio", action="store_true")
    study.add_argument("--overlap", action="store_true")
    parser.add_argument("--cases", choices=CASES, nargs="+")
    parser.add_argument("--policies", choices=POLICIES, nargs="+")
    parser.add_argument("--start", type=int)
    parser.add_argument("--seeds", type=int)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--logs", action="store_true", help="実機と同じ JSONL も残す。少数の試行用")
    args = parser.parse_args()
    if args.overlap:
        cases, policies, start, n = OVERLAP, ["mobile", "wait30"], 11001, 100
    elif args.radio:
        cases, policies, start, n = RADIO, ["tuned", "mobile"], 10001, 100
    elif args.load:
        cases, policies, start, n = LOAD, ["mobile", "paced"], 9001, 50
    elif args.checkins:
        cases, policies, start, n = CHECKINS, ["mobile", "carry", "checkin"], 8001, 100
    elif args.contacts:
        cases, policies, start, n = CONTACTS, ["mobile", "carry"], 7001, 100
    else:
        cases, start, n = (HOURLY, 6001, 50) if args.hourly else (STANDARD, 5001, 100)
        policies = ["base", "tuned", "ttl90", "mobile"]
    names = args.cases or list(cases)
    methods = args.policies or policies
    count = args.seeds if args.seeds is not None else n
    first = args.start if args.start is not None else start
    if count < 1 or first < 1 or first + count > 65536 or args.jobs < 1:
        parser.error("seed は 1〜65535、試行数と jobs は正の数")
    if len(set(names)) != len(names) or len(set(methods)) != len(methods):
        parser.error("同じ配置・方式を二度指定できません")
    logs = args.out / "logs" if args.logs else None
    tasks = [(c, p, seed, logs) for c in names for p in methods for seed in range(first, first + count)]
    args.out.mkdir(parents=True, exist_ok=False)
    spec = dict(first_seed=first, seeds=count, runs=len(tasks), drain_s=DRAIN, role="CLIENT",
                hop_limit=3, airtime_cap_mode="priority", resend_on_recovery=True,
                cases={k: asdict(CASES[k]) for k in names}, policies={p: POLICIES[p] for p in methods},
                radio={k: asdict(radio_for(CASES[k])) for k in names})
    if any(k in SHIFT for k in names):
        spec["shift_s"] = {k: SHIFT[k][1] for k in names if k in SHIFT}
    with (args.out / "manifest.json").open("w", encoding="utf-8") as f:
        json.dump(spec, f, indent=2, ensure_ascii=False)
    pool = ProcessPoolExecutor(args.jobs) if args.jobs > 1 else None
    try:
        results = pool.map(_run, tasks, chunksize=3) if pool else map(_run, tasks)
        with (args.out / "messages.csv").open("w", encoding="utf-8", newline="") as msgs, \
                (args.out / "trials.csv").open("w", encoding="utf-8", newline="") as trials:
            for i, (rows, totals) in enumerate(results, 1):
                if "paced" in methods:
                    totals.setdefault("paced_relays", 0)
                if i == 1:
                    mw = csv.DictWriter(msgs, fieldnames=list(rows[0]), lineterminator="\n")
                    tw = csv.DictWriter(trials, fieldnames=list(totals), lineterminator="\n")
                    mw.writeheader()
                    tw.writeheader()
                mw.writerows(rows)
                tw.writerow(totals)
                if i % count == 0:
                    print(i, "/", len(tasks), totals["case"], totals["policy"], flush=True)
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)


if __name__ == "__main__":
    main()
