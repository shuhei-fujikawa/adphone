"""Measure local ADST traffic alongside addressed reports on moving radios.

Run from lpwa with python -m sim.station_area. All walks and reports are
synthetic. The radio and evaluator know the tracks, the routers never do.
"""
from __future__ import annotations

import argparse
import csv
import logging
import math
import random
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from mesh import bleproto as B, packet as P
from mesh.gateway import unwrap_app_mid
from mesh.reliable import ReliableRouter
from mesh.station_area import timestamp
from .defaults import router_params
from .engine import Simulator
from .gateway_harness import GatewayHarness
from .mobility import START, radio_for
from .municipal import WORKLOADS, city_contacts, plan
from .scenarios import _share_keys

# All move, including the recipients. A baseline and all hop budgets use
# identical movement, posts, and candidate observers. Each phone shares once.
CASES = {"walk100": ("mobile_busy", 16, False), "city1000": ("city_local", 32, False),
         "crowd1000": ("city_local", 160, True)}
BUDGETS = {"off": None, "direct": 0, "near": 1, "two": 2, "active": 1, "wide": 7, "adaptive": 1}
EPOCH = 1800000000
RADIUS = 150
WINDOW = 60


def trial(task):
    case_name, mode, seed = task
    name, count, burst = CASES[case_name]
    hops = BUDGETS[mode]
    case = WORKLOADS[name]
    site, posts = plan(case, seed)
    radio = radio_for(case)
    params = router_params("routed_v2", sf=radio.sf, hop_limit=7, announce_sec=case.announce)
    params.update(role="CLIENT", airtime_cap_mode="priority", mobile_routing=True,
                  relay_slotting=True, route_feedback=True, municipal_routing=True)
    receipts, arrivals, reported, observed = {}, {}, {}, {}
    eligible, reached = set(), set()
    counters = dict(area_tx=0, area_air_s=0., all_tx=0, all_air_s=0., origins=0, max_relays=0)
    rng = random.Random(580000 + seed)
    users = list(range(1, case.nodes - (16 if name == "city_local" else 1) + 1))
    observers = rng.sample(users, count)
    # 10 waves of 16 simultaneous requests in the stress case.
    times = [START + (i // 16) * 60 + 1 if burst else START + (i + .5)*600/count
             for i in range(count)]

    def factory(ctx):
        def event(kind, info):
            harness.forward_event(ctx.address, kind, info)
            if kind == "delivered":
                row = harness.stores[ctx.address].outbox_by_mesh_id(info["msg_id"])
                if row is not None and row.payload in reported:
                    receipts.setdefault(row.payload, sim.now)
        return ReliableRouter(ctx, on_event=event, **params)

    sim = Simulator(site.positions, factory, radio, seed=seed, mask=site.mask)
    for addr, track in site.tracks.items():
        sim.medium.set_track(addr, track)
    sim.medium.index_receivers()
    _share_keys(sim, hub=city_contacts(case) if name == "city_local" else case.nodes)
    harness = GatewayHarness(sim, resend_on_recovery=True, msg_dedup=True)

    def send(post):
        body = (f"ADPR|1|{post.seq:08x}|{EPOCH + int(post.t)}|"
                f"{post.src}|{post.target}|MOVING").encode()
        reported[body] = post.t
        frame = B.Frame(B.KIND_MSG, msg_id=post.seq, dest=post.target, payload=body)
        for c in B.chunk(frame.encode(), stream=1):
            harness.gateways[post.src].on_ble_write(c)

    def share(src):
        pos = sim.medium.position_at(src, sim.now)
        for peer in site.positions:
            if peer != src and math.dist(pos, sim.medium.position_at(peer, sim.now)) <= RADIUS:
                eligible.add((src, peer))
        if hops is None:
            return
        # Fake cell index, coarse even in the simulation. Measurement quality,
        # consent and freshness on the phone are tested in the separate walk.
        x, y = 127000 + int(pos[0]/100), 26000 + int(pos[1]/111)
        body = f"ADST|1|{src:08x}|{EPOCH + int(sim.now)}|{src}|{x},{y}|L".encode()
        assert timestamp(body, src) is not None
        observed[src] = sim.now
        router = sim.nodes[src].router
        if mode == "wide":
            router.send(B.BROADCAST, body)
        else:
            try:
                if mode == "adaptive":
                    # Independent trial using the same local receive threshold
                    # used for municipal first attempts. Never inspect positions.
                    router.send_station_area(body, 0 if router._rxlog.used(sim.now) > 7.0 else 1)
                elif mode == "active":
                    router._send_group(body, hops)
                else:
                    router.send_station_area(body, hops)
            except ValueError:
                pass  # still included in the denominator if the airtime cap binds

    def air(tx):
        counters["all_tx"] += 1
        counters["all_air_s"] += tx.end - tx.start
        pkt = P.Packet.decode(tx.pkt)
        if pkt.type == P.TYPE_GROUP_DATA:
            counters["area_tx"] += 1
            counters["area_air_s"] += tx.end - tx.start
            counters["origins"] += int(tx.meta.kind == "origin")
            counters["max_relays"] = max(counters["max_relays"], pkt.hops_taken)
            if hops is None or pkt.hops_taken > hops:
                raise ValueError("area exceeded its relay budget")

    def delivered(addr, d):
        body = unwrap_app_mid(d.payload)[1]
        if addr == d.src:
            return
        if body in reported and addr == d.dest:
            arrivals.setdefault(body, sim.now)
        if timestamp(body, d.src) is not None and sim.now - observed[d.src] <= WINDOW:
            reached.add((d.src, addr))

    try:
        harness.attach_all()
        sim.air_hooks.append(air)
        sim.deliver_hooks.append(delivered)
        for p in posts:
            sim.schedule(p.t, lambda post=p: send(post))
        for src, t in zip(observers, times):
            sim.schedule(t, lambda a=src: share(a))
        sim.run(max(posts[-1].t, times[-1]) + WINDOW)
        arrived = {b for b, t in arrivals.items() if t-reported[b] <= WINDOW}
        confirmed = {b for b, t in receipts.items() if t-reported[b] <= WINDOW}
        if len(reported) != len(posts) or not confirmed <= arrived:
            raise ValueError("report or receipt accounting mismatch")
        for k in ("area_air_s", "all_air_s"):
            counters[k] = round(counters[k], 6)
        return dict(case=case_name, mode=mode, seed=seed, nodes=case.nodes,
                    reports=len(posts), arrived60=len(arrived), ack60=len(confirmed),
                    requested=len(observed), pairs150=len(eligible), near60=len(eligible & reached),
                    far60=len(reached - eligible), **counters)
    finally:
        for store in harness.stores.values():
            store.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cases", nargs="+", choices=CASES, default=list(CASES))
    ap.add_argument("--modes", nargs="+", choices=BUDGETS, default=list(BUDGETS))
    ap.add_argument("--seeds", nargs="+", type=int, default=[41, 43, 47, 53, 59])
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--out", type=Path, default=Path("station-area.csv"))
    args = ap.parse_args(argv)
    logging.disable(logging.WARNING)
    tasks = [(c, m, s) for c in args.cases for s in args.seeds for m in args.modes]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as f, ProcessPoolExecutor(args.jobs) as pool:
        for i, row in enumerate(pool.map(trial, tasks), 1):
            if i == 1:
                writer = csv.DictWriter(f, fieldnames=list(row), lineterminator="\n")
                writer.writeheader()
            writer.writerow(row)
            f.flush()
            print(f"{i}/{len(tasks)} {row['case']} {row['mode']} seed={row['seed']}"
                  f" near={row['near60']}/{row['pairs150']} tx={row['area_tx']}"
                  f" arrived={row['arrived60']} ack={row['ack60']}", flush=True)


if __name__ == "__main__":
    main()
