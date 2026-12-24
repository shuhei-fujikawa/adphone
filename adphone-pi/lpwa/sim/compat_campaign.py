"""A read-only, common simulator driver for two local checkouts of adphone-pi.

Place only this driver in the reference snapshot's sim directory. Run from
each lpwa directory. The common panel uses that tree's unmodified run_one,
definitions and defaults. No logs, identities or packet contents are exported.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import math
from pathlib import Path

from .defaults import router_params
from .experiments import load_definition, run_one
from .faults import load_faults
from .radio import RadioParams
from .scenarios import SCENARIOS, run_scenario

COMMON = [
    "E1-T2-M1-stop", "E1-T2-M2-stop", "E1-T2-M3-none", "E1-T2-M3-stop",
    "E2-T2-D0600-M3", "E2-T2-D0600-M4",
    "E3-T2-I20-M3", "E3-T2-I02-M3",
]


def condition(name):
    path = Path("experiments/sim")/(name.split("-")[0]+".json")
    cfg = load_definition(str(path))
    return next(c for c in cfg["conditions"] if c["condition"] == name)


def recovery(c, seed, resend, dedup, spacing=0.):
    # Variation of E2, NOT a stock E5 run. Keep the PHY and timer SF aligned.
    return run_scenario(
        SCENARIOS[c["scenario"]], c["router"], seed, router_params(c["router"], sf=9),
        radio=RadioParams(sf=9), faults=load_faults(c["faults"]), run_no=seed,
        with_records=True, store_forward=c["store_forward"], resend_on_recovery=resend,
        msg_dedup=dedup, drain=c["drain"], condition=c["condition"], outbox_spacing_sec=spacing)


def reduce_result(c, seed, r):
    messages = r["messages"]
    if not messages or len(messages) != r["unicast_count"] or any(m["broadcast"] for m in messages):
        raise ValueError("unicast-only experiment required")
    delays = [m["latency"] for m in messages if m["latency"] is not None]
    fault = r.get("fault_start")
    post = [m for m in messages if fault is not None and m["sent_at"] >= fault]
    digest = hashlib.sha256(json.dumps(c, sort_keys=True, separators=(",",":")).encode()).hexdigest()
    return dict(condition=c["condition"], seed=seed, sf=r["router_params"]["sf"], nodes=r["nodes"],
                posts=len(messages), delivered=len(delays), within180=sum(t <= 180 for t in delays),
                after_start=len(post), delivered_after=sum(m["latency"] is not None for m in post),
                app_extra=sum(max(0, sum(m["delivery_counts"].values())-1) for m in messages),
                inbox_extra=r.get("inbox_unicast_extra"), resends=sum(m.get("resends",0) for m in messages),
                attributed_tx=sum(m["tx_count"] for m in messages), all_tx=sum(r["tx_by_kind"].values()),
                air_s=round(sum(m["airtime"] for m in messages), 6),
                peak_hour_s=round(r["max_airtime_any_hour"], 6),
                duration_s=round(r["duration"], 6), definition_sha256=digest)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--panel", choices=("common","objectives","cap","recovery","pacing"), default="common")
    cli.add_argument("--seeds", type=int, default=50)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.seeds < 1:
        cli.error("positive seed count required")
    logging.disable(logging.WARNING)
    groups = [(name, None, None, 0.) for name in COMMON]
    if args.panel == "objectives":
        # Re-use exactly the repository's T2 definitions (including the
        # actual E3 M1, not a different relay set inferred from prose).
        groups = [(c["condition"],None,None,0.) for panel in ("E1","E2","E3")
                  for c in load_definition(f"experiments/sim/{panel}.json")["conditions"]
                  if "-T2-" in c["condition"]]
    if args.panel == "cap":
        groups = [(c["condition"],None,None,0.) for c in
                  load_definition("experiments/sim/E3cap.json")["conditions"]
                  if "-T2-" in c["condition"] and c["condition"].endswith("-M3")]
    if args.panel == "recovery":
        groups = [("E2-T2-D0600-M4", resend, dedup, 0.) for resend in (False,True) for dedup in (False,True)]
    if args.panel == "pacing":
        groups = [("E2-T2-D0600-M4", True, dedup, gap) for gap in (0.,6.,12.,24.) for dedup in (False,True)]
    with args.out.open("x", encoding="utf8", newline="") as stream:
        writer = None
        for name, resend, dedup, spacing in groups:
            c = condition(name)
            meta = c if resend is None else dict(c, sf=9, resend_on_recovery=resend, msg_dedup=dedup)
            if spacing:
                meta["outbox_spacing_sec"] = spacing
            for seed in range(1, args.seeds+1):
                if resend is None:
                    r = run_one((c,seed))[2]
                else:
                    r = recovery(c,seed,resend,dedup,spacing)
                row = reduce_result(meta, seed, r)
                row.update(resend_on_recovery=resend, msg_dedup=dedup)
                if args.panel in ("objectives","cap"):
                    for limit in (120,3600,86400):
                        hits = sum(m["latency"] is not None and m["latency"] <= limit
                                   for m in r["messages"])
                        # A missed message is censored if the experiment
                        # stopped before its deadline. Keep it in the
                        # denominator, and report this limitation separately.
                        censored = sum(m["latency"] is None and r["duration"]-m["sent_at"] < limit
                                       for m in r["messages"])
                        row[f"within{limit}"] = hits
                        row[f"censored{limit}"] = censored
                if args.panel == "pacing":
                    gap = r["min_resend_interval"]
                    if gap is not None and gap+1e-6 < spacing:
                        raise ValueError("overlapping outbox releases")
                    row.update(spacing=spacing, peak_resends_30s=r["peak_resends_30s"],
                               min_gap_s=round(gap,6) if gap is not None else None)
                    start = r["fault_start"]
                    end = start+c["faults"][0]["duration"]
                    during = [m for m in r["messages"] if start <= m["sent_at"] < end]
                    waits = sorted(max(0., m["sent_at"]+m["latency"]-end)
                                   for m in during if m["latency"] is not None)
                    row.update(during_cut=len(during), after_cut=len(waits),
                               within120_of_reconnect=sum(t <= 120 for t in waits),
                               reconnect_p95_s=round(waits[math.ceil(.95*len(waits))-1],4) if waits else None,
                               reconnect_max_s=round(max(waits),4) if waits else None,
                               sum_wait_s=round(sum(waits),4))
                if writer is None:
                    writer = csv.DictWriter(stream, fieldnames=list(row), lineterminator="\n")
                    writer.writeheader()
                writer.writerow(row)
                if seed%10 == 0 or seed == args.seeds:
                    stream.flush()
                    print(name, resend, dedup, spacing, seed, flush=True)


if __name__ == "__main__":
    main()
