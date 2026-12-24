"""Reproducible mobile incident service on the existing collision/capture radio."""
from __future__ import annotations

import argparse
import csv
import logging
import random
from functools import lru_cache
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

from mesh import mapwire as W, packet as P
from mesh.identity import Identity, AnnounceInfo
from mesh.maproute import MapRouter
from mesh.mapdispatch import CarryRouter, CommunityRouter, ContactRouter, DispatchRouter
from mesh.mapnotice import NoticeRouter
from mesh.reliable import ReliableRouter
from .defaults import router_params
from .engine import Simulator
from .map_handoff import RelaySearch
from .map_spread import ReachPilot, SpreadRouter, SustainPilot
from .mobility import START, Post, layout, radio_for
from .municipal import WORKLOADS, city_contacts, plan

EPOCH = 1800000000
CASES = {"walk100": "mobile_busy", "city1000": "city_local", "rush1000": "city_burst",
         "all1000": "city_all", "one1000": "city_local", "extra1000":"city_local",
         "free1000":"city_local", "town4096":"city_local", "blind1000":"city_local", "roam1000":"city_local",
          "crowd256":"city_local", "wards4096":"city_local", "notice4096":"city_local",
          "wards10000":"city_local", "town10000":"city_local"}
SINGLE = ("one1000", "notice4096")
REGIONAL = ("town10000", "wards10000")
LARGE = ("town4096", "wards4096", "notice4096", *REGIONAL)
MODES = ("map", "listen", "adaptive", "nearby", "paced", "choice", "quiet", "auto", "hints", "best",
         "gradient", "compact", "eleven", "direct", "group", "fast", "fastauto", "lean", "leanchoice",
         "dense", "densechoice", "retain", "invited", "priority", "dispatch", "dispatch_choice", "reach",
         "community", "community_choice", "dispatch_compact", "dispatch_distances",
         "dispatch_local", "dispatch_signal", "contact", "notice", "carry", "spread", "sustain", "search")


def choose_desk(router, target, mode):
    """Simulate explicit approval before signing. No position or cohort input."""
    if mode in ("retain", "dispatch_choice", "community_choice"):
        if router.route_for(target) is not None:
            return target
    elif mode not in ("nearby", "choice", "auto", "best", "fastauto", "leanchoice", "densechoice",
                      "dispatch_local", "dispatch_signal"):
        return target
    near = router.closest()
    return near[-1] if near else target


class _TestIdentity(Identity):
    # Multiple simulated monitors process the exact same public, signed
    # vector. Cache successful verification of identical immutable inputs
    # for this process only. Each receiver still checks freshness, membership
    # and replay state separately. No private traffic or failed checks cached.
    @staticmethod
    @lru_cache(maxsize=128)
    def verify_map(public, domain, message, signature):
        return Identity.verify_map(public, domain, message, signature)


def make_book(desks, seed):
    # Only public identity/address assignments are given to the routers.
    # Keys and locations here are synthetic. Never install these on hardware.
    rng = random.Random(87000000 + seed)
    ids = {a: _TestIdentity.from_seed(rng.randbytes(64)) for a in sorted(desks)}
    rows = [W.Member(a, desks[a], i.ed_pub, i.dh_pub) for a, i in ids.items()]
    return ids, W.Roster(rows, rng.randbytes(32))


def shortest_observed(medium, path, when):
    """Post-hoc audit, never a source for routing. Mean power ignores collisions."""
    if any(medium.masked(a,b) or medium.mean_rssi(a,b,when)<medium.params.sensitivity
           for a,b in zip(path,path[1:])):
        return None
    src,dest=path[0],path[-1]
    step=0
    frontier, visited={src}, {src}
    while step<len(path)-2:
        frontier={n for a in frontier for n in medium.neighbors(a,at=when) if n not in visited}
        step+=1
        if dest in frontier:
            return step
        visited.update(frontier)
    return len(path)-1


def city_walker(name, addr):
    if name == "wards10000":
        # 625 is divisible by five, so address % 5 alone would select
        # every user in some wards and no users at all in the others.
        ordinal, ward = divmod(addr-1, 625)
        return (ordinal+ward) % 5 == 0
    if name in ("city1000", "wards4096", "all1000", "rush1000"):
        return addr % 5 == 0
    raise ValueError("not a mixed-district workload")


def deployment(name,case,seed):
    if name == "roam1000":
        # Match city1000 exactly, including 16 assigned mobile desks, the
        # hundred submitters and their intended recipients. Only tracks vary.
        _, posts = plan(case, seed)
        return case, layout(case, seed), posts, city_contacts(case)
    if name not in (*LARGE, "free1000", "blind1000", "crowd256"):
        site,posts=plan(case,seed)
        districts=city_contacts(case) if name!="walk100" else {}
        return case,site,posts,districts
    # The free-roaming benchmark deliberately has no relation between
    # registered address and location. Keep the identical senders, desks,
    # workload and site size when testing a neighbourhood deployment.
    n,desks,posts=(4096,256,400) if name in LARGE else (1000,16 if name=="blind1000" else 64,100)
    if name in REGIONAL:
        n, desks, posts = 10000, 625, 1000
    if name=="crowd256":
        n,desks,posts=256,16,25
    side=350 if name=="crowd256" else 230*(n/9)**.5
    case=replace(case,nodes=n,side=side,rounds=posts,interval=600/posts)
    site=layout(case,seed)
    contacts={a:n-desks+(a-1)%desks+1 for a in range(1,n-desks+1)}
    users=random.Random(718000+seed).sample(list(contacts),posts)
    if name in ("wards4096", "wards10000"):
        # Each catchment has a walking desk and 15 assigned radios. Three
        # of those 15 walk the entire city on their original trajectories.
        # Do not scale walking speed, leak positions, or move any sender to
        # a better destination after seeing the link measurements.
        across = 25 if name in REGIONAL else 16
        width = side / across
        local = layout(replace(case, side=width), seed)
        for addr in site.positions:
            if addr in contacts and city_walker(name, addr):
                continue
            ward = contacts.get(addr, addr) - (n-desks+1)
            dx, dy = (ward % across)*width, (ward // across)*width
            track = [(t, x+dx, y+dy) for t,x,y in local.tracks[addr]]
            site.positions[addr] = track[0][1:]
            site.tracks[addr] = track
    return case,site,[Post(START+i*case.interval,a,i+1,contacts[a],False) for i,a in enumerate(users)],contacts


def trial(task, *, bytes_per_minute=4096, capacity=False, audit=None, outcomes=None, first_receptions=None):
    name, mode, seed, sf, radius, interval = task
    if name in REGIONAL and mode in ("group", "compact", "eleven", "priority", "dispatch_compact"):
        raise ValueError("regional trials require a directed profile supporting over 256 desks")
    if first_receptions is not None and name not in SINGLE:
        raise ValueError("first-reception times require exactly one report")
    base = WORKLOADS[CASES[name]]
    case = replace(base, radius=radius)
    case, site, posts, districts = deployment(name,case,seed)
    if name in SINGLE:
        posts = posts[:1]
    radio = radio_for(replace(case, name="sf7_map") if sf == 7 else case)
    radio.sparse_shadow = name in REGIONAL
    assert radio.sf == sf
    assigned = {a: districts.get(a, a if districts else case.nodes) for a in site.positions}
    if name == "extra1000":
        # Keep exactly the same users, tracks, addresses and 100 submissions.
        # Train three additional non-posting mobile receivers per district.
        # They are still 48 of the original 1000 moving terminals.
        senders = {p.src for p in posts}
        for desk in sorted(set(districts.values())):
            candidates = [n for n, d in districts.items() if d==desk and n not in senders and n%5]
            for addr in candidates[:3]:
                assigned[addr] = addr
    ids, book = make_book(assigned, seed)
    authors = Counter(p.src for p in posts)
    received, ack, arrived, reports, sent, at_desk, learned = {}, {}, {}, {}, {}, {}, set()
    counts = Counter()
    chosen = {}
    age_limit = 180
    until = posts[-1].t + (899 if name in SINGLE else age_limit)
    wait = 0 if mode == "direct" else interval

    def create(ctx):
        def event(what, info):
            if what == "map_accounting_fault":
                raise RuntimeError("unexpected ledger failure during simulation")
            mid = info["msg_id"]
            if what == "map_delivered":
                ack.setdefault(mid, sim.now)
            if what == "map_sent":
                sent.setdefault(mid, sim.now)
            if what == "map_desk":
                at_desk.setdefault(mid, sim.now)
                if audit is not None and sim.now-reports[mid][1]<=age_limit:
                    audit.arrived(mid,sim.nodes[ctx.address].receiving)
        if mode == "group":
            args = router_params("routed_v2", sf=sf, hop_limit=7, announce_sec=0)
            args.update(identity=ids[ctx.address], airtime_cap_mode="priority",
                        mobile_routing=True, municipal_routing=True, relay_slotting=True, route_feedback=True)
            return ReliableRouter(ctx, **args)
        router_type = DispatchRouter if mode.startswith("dispatch") else MapRouter
        if mode in ("community", "community_choice"):
            router_type = CommunityRouter
        if mode == "contact":
            router_type = ContactRouter
        if mode == "notice":
            router_type = NoticeRouter
        if mode == "spread":
            router_type = SpreadRouter
        if mode == "reach":
            router_type = ReachPilot
        if mode == "sustain":
            router_type = SustainPilot
        if mode == "carry":
            router_type = CarryRouter
        if mode == "search":
            router_type = RelaySearch
        return router_type(ctx, identity=ids[ctx.address], roster=book, wall=lambda: EPOCH+int(sim.now),
                         interval=interval, sf=sf, hop_limit=10 if mode=="eleven" else 7, on_event=event,
                         listen=mode not in ("map","direct"),responsive=mode != "listen",
                         paced=mode not in ("listen","adaptive","nearby"),
                         quiet=mode not in ("listen","adaptive","nearby","paced","choice"),
                         shortlist=mode in ("hints","best"),
                         gradient=mode in ("gradient","compact","eleven","priority","dispatch_compact","dispatch_distances","search"),
                         compact=mode in ("compact","eleven","priority","dispatch_compact"), priority=mode=="priority",
                         quick_fetch=mode in ("fast","fastauto","lean","leanchoice"),
                         economy=mode in ("lean","leanchoice"),
                         dense=mode in ("dense","densechoice"), invited=mode == "invited",
                         offer_signal=mode=="dispatch_signal",
                         bytes_per_minute=bytes_per_minute)

    sim = Simulator(site.positions, create, radio, seed=seed, mask=site.mask)
    for addr, track in site.tracks.items():
        sim.medium.set_track(addr, track)
    sim.medium.index_receivers()
    if mode == "group":
        # Give baseline receivers the same origin public keys ahead of time.
        # This avoids making key lookup overhead look like an algorithm gain.
        for a in authors:
            info = AnnounceInfo(ids[a].ed_pub, ids[a].dh_pub, "CLIENT", "")
            for b, n in sim.nodes.items():
                if b != a:
                    n.router.nodedb.learn(a, info, 0)
    if mode == "direct":
        # Disable discovery only in this comparison. No topology oracle.
        for node in sim.nodes.values():
            node.router._poll_timer.cancel()
            node.router._schedule = lambda delay: None

    def post(p):
        key = p.seq+1
        # Fictional event coordinates, never used to choose a radio path.
        router = sim.nodes[p.src].router
        dest = choose_desk(router, p.target, mode)
        row = W.Point(p.src, dest, key, EPOCH+int(p.t), key%5+1,
                      265500+(key*17)%1000, 1279200+(key*29)%1600)
        reports[key] = row, p.t
        if mode == "group":
            router.send(P.BROADCAST_ADDR, row.pack())
        else:
            selected=router.route_for(dest)
            if selected:
                learned.add(key)
                chosen[key]=(selected,p.t)
            router.submit(row)

    def receive(addr, d):
        row = W.Point(*W.POINT.unpack(d.payload)) if mode == "group" else W.Point.from_phone(d.payload)
        if row.src == addr:
            raise AssertionError("radio delivered a local echo")
        assert row == reports[row.nonce][0]
        received.setdefault((addr,row.nonce), sim.now)
        if addr == row.dest:
            arrived.setdefault(row.nonce, sim.now)
            if d.hops is not None or mode == "group":
                at_desk.setdefault(row.nonce, sim.now)

    def observe(tx):
        counts["tx"] += 1
        counts["bytes"] += len(tx.pkt)+10
        counts["air"] += tx.end - tx.start
        counts["longest"] = max(counts["longest"], len(tx.pkt))
        if capacity:
            counts[("bytes", tx.sender)] += len(tx.pkt)+10
            counts[("frames", tx.sender)] += 1
            counts["fetch"] += int(tx.meta.kind == "map_fetch")
        if tx.meta.next_hop is None:
            counts["all_addr"] += 1
        if mode != "group":
            magic, kind, last, peer, _, _ = W.HEADER.unpack_from(tx.pkt)
            assert magic == W.MAGIC and last == tx.sender and W.address(peer)
            assert peer == tx.meta.next_hop and not peer == last and len(tx.pkt) <= P.MAX_PACKET
            if kind in (W.ASK, W.ANSWER, W.VECTOR, W.FETCH):
                counts["control"] += 1
            if tx.meta.kind == "map_delta":
                counts["deltas"] += 1
            if kind == W.REPORT:
                counts["legs"] += 1
                if tx.meta.kind == "map_forward":
                    counts["relay"] += 1

    sim.air_hooks.append(observe)
    if audit is not None:
        sim.air_hooks.append(audit.on_air)
        sim.rx_observer = getattr(audit, "on_reception", None)
    sim.deliver_hooks.append(receive)
    for p in posts:
        sim.schedule(p.t, lambda p=p: post(p))
    sim.run(until)
    for key,(path,when) in chosen.items():
        optimum=shortest_observed(sim.medium,path,when)
        if optimum is not None:
            counts["viable"]+=1
            counts["shortest"]+=int(optimum==len(path)-1)
            counts["excess"]+=len(path)-1-optimum
    for addr,node in sim.nodes.items():
        if mode!="group":
            counts["repairs"]+=node.router.stats["repairs"]
            counts["limited"]+=node.router.stats["air_limited"]
            counts["byte_limited"]+=node.router.stats["byte_limited"]

    def within(which, limit):
        return sum(t-reports[k][1] <= limit for k,t in which.items())

    def audience(limit):
        return len({a for (a,k),t in received.items() if t-reports[k][1] <= limit})

    assert len(reports) == len(posts)
    assert all(k in arrived and t >= arrived[k] for k,t in ack.items())
    if mode != "group":
        assert not counts["all_addr"] and counts["legs"] <= 3*(11 if mode=="eleven" else 8)*len(posts)
    result = dict(case=name, mode=mode, seed=seed, sf=sf, radius=radius, interval=wait if mode not in ("group","direct") else 0,
                nodes=case.nodes, posts=len(posts), seconds=round(until, 2), desks=len(book.desks),
                switched=sum(reports[p.seq+1][0].dest != p.target for p in posts),
                known=len(learned), desk60=within(arrived,60), ack60=within(ack,60),
                desk180=within(arrived,180), directed180=within(at_desk,180), ack180=within(ack,180),
                receivers60=audience(60), receivers180=audience(180), receivers=len({a for a,_ in received}),
                pairs=len(received), tx=counts["tx"], all_addr=counts["all_addr"], control=counts["control"],
                deltas=counts["deltas"], legs=counts["legs"], relays=counts["relay"],
                max_raw=counts["longest"], wire_bytes=counts["bytes"], air_s=round(counts["air"],3),
                peak60_s=round(sim.metrics.max_airtime_in_window(60),3),
                viable=counts["viable"], shortest=counts["shortest"], extra_links=counts["excess"],
                repairs=counts["repairs"], limited=counts["limited"],
                posts10=sum(t-reports[k][1]<=10 for k,t in arrived.items()),
                all_pairs=sum(n>=len(posts)-authors[a]
                              for a,n in Counter(a for a,k in received).items()))
    if capacity:
        import math
        used = sorted(counts["bytes",a] for a in sim.nodes)
        peaks = [n.router.stats["max_bytes60"] for n in sim.nodes.values()]
        assert max(peaks) <= bytes_per_minute and sum(used) == result["wire_bytes"]
        result.update(budget60=bytes_per_minute, blocked=counts["byte_limited"], peak_bytes60=max(peaks),
                      mean_total=round(sum(used)/len(used),2), p95_total=used[math.ceil(.95*len(used))-1],
                      max_total=used[-1], max_frames=max(counts["frames",a] for a in sim.nodes),
                      short_fetch=counts["fetch"])
    if audit is not None:
        audit.measure(sim.medium,result)
        if hasattr(audit, "finish"):
            audit.finish(sim, result, reports, arrived, ack, received)
    if first_receptions is not None:
        # The receiver table contains just the first acceptance per radio per
        # signed report. The sender never receives its own point as an echo.
        first_receptions.extend(sorted(at-reports[key][1] for (_,key),at in received.items()))
    if outcomes is not None:
        # Export only after the radio clock stops. The observations are
        # unavailable to the sender, desk selection and intermediate nodes.
        for p in posts:
            mid=p.seq+1
            def timely(table):
                return mid in table and table[mid]-p.t <= age_limit
            outcomes.append(dict(src=p.src, mid=mid, switched=reports[mid][0].dest!=p.target,
                                 desk180=timely(arrived), directed180=timely(at_desk),
                                 ack180=timely(ack)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", nargs="+", choices=CASES, default=["walk100"])
    parser.add_argument("--modes", nargs="+", choices=MODES, default=["map","direct"])
    parser.add_argument("--seeds", nargs="+", type=int, default=[41])
    parser.add_argument("--sf", nargs="+", type=int, choices=(7,9), default=[9])
    parser.add_argument("--radius", nargs="+", type=int, default=[100])
    parser.add_argument("--interval", type=int, default=240)
    parser.add_argument("--budgets", nargs="+", type=int, help="per-radio bytes per sliding 60 s (capacity audit)")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--out", type=Path, default=Path("map-trial.csv"))
    args = parser.parse_args()
    if (not 5 <= args.interval <= 300 or min(args.radius) < 1 or args.jobs < 1 or
            (args.budgets and ("group" in args.modes or min(args.budgets)<512 or max(args.budgets)>65536))):
        parser.error("invalid interval, radius, concurrency or byte budget (map modes only)")
    logging.disable(logging.WARNING)
    tasks = [((n,m,s,f,r,args.interval),budget) for n in args.cases for s in args.seeds
             for f in args.sf for r in args.radius for m in args.modes for budget in args.budgets or (None,)]
    args.out.parent.mkdir(exist_ok=True, parents=True)
    with args.out.open("w", newline="", encoding="utf8") as output, ProcessPoolExecutor(args.jobs) as pool:
        for i, row in enumerate(pool.map(_run, tasks), 1):
            if i == 1:
                writer = csv.DictWriter(output, fieldnames=list(row), lineterminator="\n")
                writer.writeheader()
            writer.writerow(row)
            output.flush()
            print(i, len(tasks), *(row[k] for k in ("case","mode","seed","sf","radius","desk60","ack60",
                  "desk180","ack180","receivers","tx","air_s")), flush=True)


def _run(args):
    task,budget=args
    return trial(task,bytes_per_minute=budget or 4096,capacity=budget is not None)


if __name__ == "__main__":
    main()
