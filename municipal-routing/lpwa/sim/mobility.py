# -*- coding: utf-8 -*-
"""携帯端末だけの試験配置と投稿予定。座標は無線シミュレーターだけが使う。"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, replace

from .radio import RadioParams


@dataclass(frozen=True)
class Case:
    name: str
    layout: str
    mode: str = "unicast"
    size: int = 64
    interval: float = 45
    rounds: int = 18
    prekeyed: bool = True
    fade: float = 2
    shadow: float = 0
    error: float = 0.01
    speed: float = 1.0
    side: float = 230
    nodes: int = 9
    radius: float = 100
    dedup: bool = False
    announce: int = 900
    call_at: float | None = None
    depart: float = 400.0
    carriers: int = 1
    spacing: float = 0


@dataclass(frozen=True)
class Post:
    t: float
    src: int
    seq: int
    target: int          # 全体あても送信前に採点先を決めておく。宛先としては送らない
    group: bool
    phase: str = "normal"
    marker: float | None = None


@dataclass
class Layout:
    positions: dict[int, tuple[float, float]]
    tracks: dict[int, list[tuple[float, float, float]]]
    mask: set[frozenset[int]] | None = None
    stop: int | None = None


# 交代予定の 30 秒前と 15 秒後を含む 45 秒周期。中央を通る時刻は無線の成否と独立に固定。
CROSSINGS = (240, 510, 780)
REJOIN = 540
START = 180
DRAIN = 600
_WALK = Case("walk", "walk", "mixed", interval=30, rounds=30, shadow=3, error=0.03)
_SWAP = Case("swap", "swap")
CASES = {c.name: c for c in (
    Case("line", "line", "group"),
    Case("ring_down", "ring_down", "group"),
    Case("fork", "fork", "group"),
    Case("fork_cold", "fork", "group", prekeyed=False),
    Case("simultaneous", "junction", "unicast", rounds=10),
    Case("simultaneous_group", "junction", "group", rounds=10),
    Case("staggered", "junction", "unicast", rounds=10, spacing=15),
    Case("staggered_group", "junction", "group", rounds=10, spacing=15),
    _SWAP, replace(_SWAP, name="swap_group", mode="group"),
    replace(_SWAP, name="swap_long", mode="group", size=100),
    replace(_SWAP, name="swap_fast", speed=2),
    replace(_SWAP, name="swap_weak", shadow=4, error=0.05),
    replace(_SWAP, name="downstream", layout="downstream"),
    replace(_SWAP, name="downstream_long", layout="downstream", size=160),
    replace(_SWAP, name="moving_source", layout="source"),
    replace(_SWAP, name="moving_target", layout="target"),
    replace(_SWAP, name="moving_group", layout="source", mode="group"),
    _WALK, replace(_WALK, name="stationary", speed=0),
    replace(_WALK, name="walk_fast", speed=2),
    replace(_WALK, name="walk_sparse", side=340),
    replace(_WALK, name="walk_cold", prekeyed=False),
    replace(_WALK, name="walk_70", radius=70),
    replace(_WALK, name="walk_140", radius=140),
    replace(_WALK, name="walk_dedup", dedup=True),
    replace(_WALK, name="walk_short", size=60),
    replace(_WALK, name="walk_short_dedup", size=60, dedup=True),
    replace(_WALK, name="walk_dense", side=155, nodes=12, interval=10, rounds=60),
    Case("rejoin", "gap", rounds=5), Case("quiet", "quiet", rounds=5),
    Case("separate", "separate", rounds=5), Case("pass", "pass", "group", rounds=5),
)}
STANDARD = tuple(CASES)
HOURLY = {f"hour_{period}": replace(_WALK, name=f"hour_{period}", interval=period, rounds=3600 // period)
          for period in (60, 30, 15, 6)}
CASES.update(HOURLY)
_PASS = CASES["pass"]
CONTACTS = {c.name: c for c in (
    replace(_PASS, name="meet_900"), replace(_PASS, name="meet_300", announce=300),
    replace(_PASS, name="meet_120", announce=120),
    replace(_PASS, name="meet_call", call_at=580),
    replace(_PASS, name="meet_many", call_at=580, carriers=3),
    replace(_PASS, name="meet_late", call_at=820, depart=640),
    replace(_PASS, name="meet_long", call_at=580, size=100),
    replace(_PASS, name="meet_cold", call_at=580, prekeyed=False),
    replace(_PASS, name="meet_unicast", call_at=580, mode="unicast"),
    replace(_WALK, name="meet_walk"), replace(_WALK, name="meet_walk_120", announce=120),
    replace(_WALK, name="meet_dense", announce=120, side=155, nodes=12),
)}
CASES.update(CONTACTS)
_CHECK = replace(_PASS, name="check", layout="checkin", call_at=580)
CHECKINS = {c.name: c for c in (
    _CHECK, replace(_CHECK, name="check_many", carriers=3),
    replace(_CHECK, name="check_weak", shadow=4, error=0.05),
    replace(_CHECK, name="check_late", call_at=820, depart=640),
    replace(_CHECK, name="check_cold", prekeyed=False),
    replace(_CHECK, name="check_unicast", mode="unicast"),
    replace(_CHECK, name="check_dedup", dedup=True),
    replace(_CHECK, name="check_short_dedup", size=60, dedup=True),
    replace(_WALK, name="check_walk"), replace(_WALK, name="check_sparse", side=340),
    replace(_WALK, name="check_dense", side=155, nodes=12, interval=10, rounds=60),
)}
CASES.update(CHECKINS)
LOAD_HOURS = {c.name: c for c in (
    replace(_WALK, name="load_6", interval=6, rounds=600, size=60, dedup=True),
    replace(_WALK, name="load_9", interval=9, rounds=400, size=60, dedup=True),
    replace(_WALK, name="load_15", interval=15, rounds=240, size=60, dedup=True),
)}
CASES.update(LOAD_HOURS)
CASES["star"] = Case("star", "star", interval=48, rounds=16, spacing=12)
LOAD = ("hour_6", "hour_15", "hour_30", *LOAD_HOURS, "star", "staggered", "staggered_group",
        "fork", "swap", "downstream_long", "walk", "walk_sparse", "walk_dense")

# 主試験と損失の切片を揃えたとき、感度の差から決まる SF7 の基準距離。
EXPONENT = 3.7
_SF7_RADIUS = 100 * 10 ** ((RadioParams(sf=9).sensitivity - RadioParams(sf=7).sensitivity) / (10 * EXPONENT))
RADIO_PAIRS = ("walk", "swap", "swap_group", "downstream_long", "fork", "walk_short_dedup", "hour_30")
RADIO = {f"sf{sf}_{k}": replace(CASES[k], name=f"sf{sf}_{k}", radius=_SF7_RADIUS if sf == 7 else 100)
         for k in RADIO_PAIRS for sf in (7, 9)}
RADIO["sf7_walk_matched"] = replace(_WALK, name="sf7_walk_matched")
CASES.update(RADIO)
CASES["sf7_swap_weak"] = replace(CASES["sf7_swap"], name="sf7_swap_weak", shadow=4, error=0.05)
OVERLAP_BASES = ("sf7_swap_group", "sf7_swap", "sf7_downstream_long", "sf7_swap_weak", "sf9_swap_group")
# 交代予定時刻に対する各人の移動開始の前倒し / 後ろ倒し。名目の時差と実際の電波の重なりは別。
SHIFT = {f"{k}_shift{n}": (k, n) for k in OVERLAP_BASES for n in (30, 45, 60)}
CASES.update({name: replace(CASES[k], name=name) for name, (k, _) in SHIFT.items()})
OVERLAP = (*OVERLAP_BASES, *SHIFT, "sf7_walk", "sf9_walk", "sf7_hour_30")


def radio_for(case: Case) -> RadioParams:
    """比較用の空間スケールを設定。実測した通信半径ではない。"""
    sf = 7 if case.name.startswith("sf7_") else 9
    p = RadioParams(sf=sf, bw_hz=125_000, path_loss_exponent=EXPONENT, shadowing_sigma_db=case.shadow,
                    fading_sigma_db=case.fade, packet_error_rate=case.error)
    p.pl0_db = p.tx_power_dbm - p.sensitivity - 10 * p.path_loss_exponent * math.log10(case.radius)
    return p


def _walk(case: Case, seed: int) -> Layout:
    """局ごとに独立した行先、待ち時間と歩速。最後の 600 秒も移動を続ける。"""
    start = random.Random(110_000 + seed)
    pos = {a: (start.uniform(0, case.side), start.uniform(0, case.side)) for a in range(1, case.nodes + 1)}
    tracks = {}
    if case.speed:
        for a, (x, y) in pos.items():
            rng = random.Random(200_000 + seed * 100 + a)
            t = 0.0
            track = tracks[a] = [(t, x, y)]
            while t < START + case.interval * case.rounds + DRAIN:
                u, v = rng.uniform(0, case.side), rng.uniform(0, case.side)
                speed = rng.uniform(0.8, 1.6) * case.speed
                t += max(0.01, math.hypot(x - u, y - v) / speed)
                x, y = u, v
                track.append((t, x, y))
                t += rng.uniform(5, 25)
                track.append((t, x, y))
    return Layout(pos, tracks)


def _oscillate(case: Case, a, b):
    points = [(0, *a)]
    half = 60 / case.speed
    shift = SHIFT[case.name][1] if case.name in SHIFT else 0
    for cross in CROSSINGS:
        middle = cross + (shift if a[1] == 0 else -shift)
        points.extend([(middle - half, *a), (middle + half, *b)])
        a, b = b, a
    return points


def layout(case: Case, seed: int) -> Layout:
    kind = case.layout
    if kind == "walk":
        return _walk(case, seed)
    if kind == "line":
        return Layout({a: (65 * a, 0) for a in range(1, 6)}, {})
    if kind == "ring_down":
        # 五角形の 3 番が停止。主経路 1–2–5、もう一方は 1–3–4–5。
        order = (1, 2, 5, 4, 3)
        p = {a: (59 * math.cos(i * math.tau / 5), 59 * math.sin(i * math.tau / 5))
             for i, a in enumerate(order)}
        return Layout(p, {}, stop=3)
    if kind == "fork":
        # 2 と 3 は互いを聞けるが、5 に届くのはほぼ 3 だけ。
        return Layout({1: (0, 0), 2: (12, 50), 3: (65, 0), 5: (134, 0)}, {})
    if kind == "junction":
        return Layout({1: (-78, 0), 2: (0, 78), 3: (0, -78), 4: (0, 0), 5: (78, 0)}, {})
    if kind == "star":
        # 4 だけが 5 人全員から聞こえる。端同士を地形で遮断し、代替のない条件を確かめる。
        leaves = (1, 2, 3, 5, 6)
        pos = {a: (67 * math.cos(i * math.tau / 5), 67 * math.sin(i * math.tau / 5))
               for i, a in enumerate(leaves)}
        return Layout({**pos, 4: (0, 0)}, {}, {frozenset((4, a)) for a in leaves})
    if kind in ("swap", "downstream"):
        first, second = (2, 3) if kind == "swap" else (3, 4)
        tracks = {first: _oscillate(case, (63, 0), (63, 156)),
                  second: _oscillate(case, (63, -156), (63, 0))}
        pos = {1: (0, 0), first: (63, 0), second: (63, -156), 5: (126, 0)}
        if kind == "downstream":
            pos.update({1: (-63, 0), 2: (0, 0)})
        return Layout(pos, tracks)
    if kind in ("source", "target"):
        moving = 1 if kind == "source" else 5
        return Layout({moving: (45, 0), 6 - moving: (0, 0), 2: (73, 25)},
                      {moving: _oscillate(case, (45, 0), (155, 0))})
    if kind in ("gap", "quiet", "separate"):
        # 両端を直接つなげない地形を想定。2 は離れ、別の端末 3 がやって来る。
        tracks = {2: [(0, 63, 0), (120, 63, 0), (240, 63, 156)]}
        if kind != "separate":
            tracks[3] = [(0, 63, -156), (REJOIN - 60, 63, -156), (REJOIN + 60, 63, 0)]
        links = {frozenset((a, b)) for a in (1, 5) for b in (2, 3)}
        return Layout({1: (0, 0), 2: (63, 0), 3: (63, -156), 5: (126, 0)}, tracks, mask=links)
    if kind in ("pass", "checkin"):
        pos, tracks = {1: (0, 0), 5: (330, 0)}, {}
        for addr, y in zip(range(2, 2 + case.carriers), (0, 25, -25)):
            pos[addr] = (45, y)
            tracks[addr] = [(0, 45, y), (case.depart, 45, y), (case.depart + 200, 285, y)]
        return Layout(pos, tracks)
    raise ValueError(f"未知の配置 {kind}")


def submissions(case: Case, seed: int) -> list[Post]:
    """seq=0 は助走・背景通信。どの方式でも同じ投稿を同じ時刻に投入する。"""
    group = case.mode == "group"
    if case.layout == "walk":
        # 保持している鍵や電波状況を参照せず、相手を先に決める。隣にいない人も対象。
        rng = random.Random(320_000 + seed)
        result = []
        sources = list(range(1, case.nodes + 1))
        for i in range(case.rounds):
            if i % case.nodes == 0:
                rng.shuffle(sources)
            src = sources[i % case.nodes]
            dst = rng.choice([a for a in sources if a != src])
            result.append(Post(START + i * case.interval, src, i + 1, dst,
                               group or (case.mode == "mixed" and i % 2 == 0)))
        return result
    sources = {"junction": (1, 2, 3), "star": (1, 2, 3, 6)}.get(case.layout, (1,))
    result = [Post(80 + 18 * i, src, 0, 5, group) for i, src in enumerate(sources)]
    if case.layout in ("gap", "quiet", "separate", "pass", "checkin"):
        # すべて切断中に投稿。再接続予定時刻の後に端末 5 が全体に一度だけ状況を知らせる条件も置く。
        for i in range(case.rounds):
            result.append(Post(240 + 30 * i, 1, i + 1, 5, group,
                               "isolated", REJOIN if case.layout in ("gap", "quiet") else None))
        if case.layout == "gap":
            result.append(Post(REJOIN + 25, 5, 0, 1, True))
        if case.layout == "checkin":
            result.append(Post(case.call_at, 5, 0, 1, True))
        return result
    changing = case.layout in ("swap", "downstream", "source", "target")
    for i in range(case.rounds):
        cross = CROSSINGS[i // 6] if changing else None
        when = cross - 30 + 45 * (i % 6) if changing else START + i * case.interval
        phase = ("before" if i % 6 == 0 else "switch" if i % 6 == 1 else "steady") if changing else "normal"
        for j, src in enumerate(sources):
            result.append(Post(when + j * case.spacing, src, i + 1, 5, group, phase, cross))
    return result
