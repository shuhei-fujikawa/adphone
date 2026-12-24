"""Offline E0 worksheet and link-model fit for sim.link_check.

Input is *one row per confirmed direct transmission*, including losses. The
experiment logger alone cannot prove a physical transmission took place.
No serial access, no coordinates or identifiers, no configuration writes.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import math
import random
from statistics import fmean, stdev

from .radio import RadioParams

COLUMNS = ("source", "day", "distance_m", "seq", "sf", "bw_hz", "tx_dbm",
           "frame_bytes", "received", "rssi_dbm")
DEMO_DISTANCES = (10, 35, 90, 195, 300, 400)
DEMO_SEED = 256320
PACKETS = 200
DAYS = {1, 2}


def number(raw, lo, hi, *, integer=False):
    if isinstance(raw, bool):
        raise ValueError("boolean is not a number")
    value = float(raw)
    if not lo <= value <= hi or (integer and not value.is_integer()):
        raise ValueError(f"expected a finite number in [{lo},{hi}]")
    return int(value) if integer else value


def example_model():
    return RadioParams(sf=7, pl0_db=41., path_loss_exponent=3.6, shadowing_sigma_db=3.,
                       fading_sigma_db=2.5, packet_error_rate=.03)


def example():
    """Deterministic example, including censored RSSI near the sensitivity floor."""
    rng = random.Random(DEMO_SEED)
    model = example_model()
    for day in sorted(DAYS):
        for distance in DEMO_DISTANCES:
            mean = model.tx_power_dbm - model.path_loss(distance) + rng.gauss(0, model.shadowing_sigma_db)
            for seq in range(1, PACKETS + 1):
                strength = mean + rng.gauss(0, model.fading_sigma_db)
                ok = strength >= model.sensitivity and rng.random() >= model.packet_error_rate
                yield dict(zip(COLUMNS, ("synthetic", day, distance, seq, 7, 125000, 13, 110,
                                          int(ok), round(strength) if ok else ""), strict=True))


def _links(rows):
    settings = set()
    groups = defaultdict(dict)
    for n, row in enumerate(rows, 1):
        if n > 6*len(DAYS)*PACKETS or set(row) != set(COLUMNS) or None in row.values():
            raise ValueError("wrong E0 columns or too many observations")
        day = number(row["day"], 1, 2, integer=True)
        seq = number(row["seq"], 1, PACKETS, integer=True)
        distance = number(row["distance_m"], 1, 100000)
        sf = number(row["sf"], 7, 9, integer=True)
        power = number(row["tx_dbm"], -30, 30)
        length = number(row["frame_bytes"], 1, 200, integer=True)
        if sf not in (7, 9):
            raise ValueError("worksheet only covers SF7 or SF9, 125 kHz")
        number(row["bw_hz"], 125000, 125000)
        if row["source"] not in ("synthetic", "measured"):
            raise ValueError("explicit source required")
        settings.add((row["source"], sf, power, length))
        received = number(row["received"], 0, 1, integer=True)
        if bool(received) != (row["rssi_dbm"] != ""):
            raise ValueError("record RSSI for successful receptions only")
        group = groups[day, distance]
        if seq in group:
            raise ValueError("duplicate pulse")
        group[seq] = number(row["rssi_dbm"], -200, 0) if received else None
    if len(settings) != 1:
        raise ValueError("use one source, SF, transmit power and frame size per file")
    distances = {d for _, d in groups}
    if not 4 <= len(distances) <= 6 or set(groups) != {(i, d) for i in DAYS for d in distances}:
        raise ValueError("need the same 4 to 6 distances on each of two days")
    if any(len(g) != PACKETS for g in groups.values()):
        raise ValueError("incomplete trial, include losses explicitly")
    return settings.pop(), groups


def fit(rows, *, strong_m):
    """Fit link means on a log-distance axis. Expose loss selection explicitly."""
    (source, sf, power, frame), groups = _links(rows)
    strong_m = number(strong_m, 1, 100000)
    if (1, strong_m) not in groups:
        raise ValueError("pre-designate a sampled strong-link distance")
    base = RadioParams(sf=sf, tx_power_dbm=power)
    samples = []
    x, y = [], []
    df = success = total = 0
    squares = 0.
    for (day, distance), group in sorted(groups.items()):
        rssi = [v for _, v in sorted(group.items()) if v is not None]
        count = len(rssi)
        mean = fmean(rssi) if count else None
        sd = stdev(rssi) if count > 1 else None
        samples.append(dict(day=day, distance_m=distance, tx=PACKETS, rx=count, prr=count/PACKETS,
                            mean_rssi=mean, within_sd=sd, used_for_mean=count > 0))
        if distance <= strong_m:
            if count < 2 or mean < base.sensitivity+10:
                raise ValueError("strong-link set has no reliable margin")
            success += count
            total += PACKETS
        if count:
            x.append(math.log10(distance))
            y.append(mean)
        if sd is not None:
            squares += (count-1)*sd**2
            df += count-1
    if len(set(x)) < 3 or not df:
        raise ValueError("insufficient signal samples")
    mx, my = fmean(x), fmean(y)
    slope = sum((u-mx)*(v-my) for u,v in zip(x,y))/sum((u-mx)**2 for u in x)
    intercept = my-slope*mx
    residual = sum((v-intercept-slope*u)**2 for u,v in zip(x,y))
    if not slope < 0:
        raise ValueError("cannot fit positive path loss")
    estimate = replace(base, pl0_db=power-intercept, path_loss_exponent=-slope/10,
                       shadowing_sigma_db=math.sqrt(residual/(len(x)-2)),
                       fading_sigma_db=math.sqrt(squares/df), packet_error_rate=1-success/total)
    return base, estimate, dict(source=source, observations=len(groups)*PACKETS, frame_bytes=frame,
                                strong_m=strong_m, strong_sent=total, strong_received=success,
                                link_means=len(x), residual_df=len(x)-2, within_df=df,
                                received_rssi_only=True, by_day=samples)
