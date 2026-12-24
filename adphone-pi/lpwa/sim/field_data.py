"""Read, cross-check and aggregate the synthetic field-study CSV files.

This module is deliberately independent of the radio. No geometry, private
cards, device logs, or phone locations are required to inspect the outputs.
"""
from __future__ import annotations

import csv
import math
from collections import defaultdict
from pathlib import Path

KEY = "case mode seed sf radius interval budget60".split()
RUN = """case mode seed sf radius interval nodes posts seconds desks switched known
desk60 ack60 desk180 directed180 ack180 receivers60 receivers180 receivers pairs
tx all_addr control deltas legs relays max_raw wire_bytes air_s peak60_s viable
shortest extra_links repairs limited posts10 all_pairs budget60 blocked peak_bytes60
mean_total p95_total max_total max_frames short_fetch started_bytes60 monitor_rx60
monitor_bytes other_private_bytes vectors retry ack_frames rx_candidates rx_ok rx_collision
report_ok report_collision report_half_duplex air_hour_s p50_arrival_s p95_arrival_s
p95_ack_s pairs180 held resumed expired paced_polls deferred suppressed ack_wait""".split()
POST = KEY + """src mid switched desk180 directed180 ack180 desk arrival_s ack_s
path start_s links moving_m snapshot_m optimal_links optimal_m excess_m""".split()
PROBES = (0,60,120,180)
ACCESS = "case seed radius sf mid src target walkers start_s".split()+[
    name+str(dt) for dt in PROBES for name in ("hops_","direct_desks_")]
COPIES = "case mode seed src mid target other_desk other_s other_count original ack".split()
FAULT = """scenario mode seed sf interval known desk180 directed180 ack180 arrived_s
directed_s ack_s expired_s attempts tx retained210""".split()
RECALL = "scenario mode seed before confirmed visible return_s requests sent restored_charges tx_after".split()
COMMON = """condition seed sf nodes posts delivered within180 after_start delivered_after
app_extra inbox_extra resends attributed_tx all_tx air_s peak_hour_s duration_s
definition_sha256 resend_on_recovery msg_dedup""".split()
GOALS = COMMON + "within120 censored120 within3600 censored3600 within86400 censored86400".split()
MATRIX = COMMON[:-2] + GOALS[len(COMMON):] + ["group_messages","group_attributed"]
RESTORE = MATRIX + """resend_on_recovery traffic_sha256 peak_resends_30s during_cut
after_cut within120_of_reconnect before_end sum_wait_s""".split()
HOLDOUT = """case mode seed sf radius interval listeners n60 n180 n300 n600 n899
t50_s t90_s t99_s t100_s posts nodes desks desk180 directed180 ack180 all_addr tx deltas
short_fetch wire_bytes air_s peak60_s peak_bytes60 max_frames max_raw""".split()
PACING = COMMON + """spacing peak_resends_30s min_gap_s during_cut after_cut within120_of_reconnect
reconnect_p95_s reconnect_max_s sum_wait_s""".split()
TEXT = set("case mode path scenario phase walkers condition definition_sha256 traffic_sha256".split())
FLOAT = set("""seconds air_s peak60_s mean_total air_hour_s p50_arrival_s p95_arrival_s p95_ack_s
arrival_s ack_s start_s moving_m snapshot_m optimal_m excess_m arrived_s directed_s expired_s
peak_hour_s duration_s spacing min_gap_s reconnect_p95_s reconnect_max_s sum_wait_s other_s return_s
admit60_s admit3600_s desk_admit60_s desk_admit3600_s start60_s start3600_s desk_start60_s desk_start3600_s""".split())
SHAPES = {"city1000":(1000,100,16), "rush1000":(1000,100,16), "all1000":(1000,984,16),
          "roam1000":(1000,100,16),
          "one1000":(1000,1,16), "crowd256":(256,25,16), "free1000":(1000,100,64),
          "wards4096":(4096,400,256), "town4096":(4096,400,256),
          "wards10000":(10000,1000,625), "town10000":(10000,1000,625)}
SWITCH = {"retain", "dispatch_choice", "dispatch_signal", "dispatch_local"}
FIXED = {"quiet","dispatch","community","contact","dispatch_distances","dispatch_compact",
         "compact","priority","notice","carry","invited","spread","reach","search"}
MIXED = {"city1000", "all1000", "rush1000", "one1000", "wards4096", "wards10000"}


def require(ok, detail):
    if not ok:
        raise ValueError(f"field audit: {detail}")


def key(item):
    return tuple(item[k] for k in KEY)


def group(rows, names):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row[n] for n in names)].append(row)
    return result


def read(path, fields):
    with Path(path).open(encoding="utf-8",newline="") as f:
        reader = csv.DictReader(f)
        require(reader.fieldnames == fields, f"schema {path}")
        for row in reader:
            require(None not in row and None not in row.values(), f"row width {path}")
            for name, value in row.items():
                if name in TEXT or not value:
                    continue
                if value in ("True","False"):
                    require(name in {"desk180","directed180","ack180","switched",
                                     "msg_dedup","resend_on_recovery"}, f"flag {name}")
                    row[name] = int(value == "True")
                    continue
                v = (float if name in FLOAT else int)(value)
                require(math.isfinite(v) and v >= 0, f"number {name}")
                row[name] = v
            yield row


def save(path, rows, fields=None):
    if fields is None:
        fields = list(rows[0])
    with Path(path).open("x",encoding="utf8",newline="") as f:
        w = csv.DictWriter(f,fieldnames=fields,lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def pct(xs, p):
    return sorted(xs)[math.ceil(len(xs)*p/100)-1] if xs else ""


def assigned(case, src):
    n,_,desks = SHAPES[case]
    require(0 < src <= n-desks, "origin outside user list")
    return n-desks+(src-1)%desks+1


def region(case, src):
    if case == "wards10000":
        return "city" if sum(divmod(src-1,625))%5 == 0 else "local"
    if case in MIXED:
        return "city" if src%5 == 0 else "local"
    return "city"


def at_most(t, limit):
    return int(t != "" and t <= limit)


def validate_post(r, o):
    n,_,desks = SHAPES[r["case"]]
    require(key(r) == key(o), "wrong post context")
    target = assigned(r["case"],o["src"])
    require(n-desks < o["desk"] <= n and o["switched"] == (target != o["desk"]), "wrong desk")
    require(r["mode"] in SWITCH or not o["switched"], "unauthorized switch")
    require(0 <= o["ack180"] <= o["directed180"] <= o["desk180"] <= 1, "false confirmation")
    for field, flag in (("arrival_s","desk180"),("ack_s","ack180")):
        require((o[field] != "") == bool(o[flag]) and (not o[flag] or o[field] <= 180), "deadline flag")
    if o["ack180"]:
        require(o["arrival_s"] <= o["ack_s"], "ack before arrival")
    audit = "path start_s links moving_m snapshot_m".split()
    optimum = "optimal_links optimal_m excess_m".split()
    require(all((o[k] != "") == bool(o["directed180"]) for k in audit), "missing or extra path")
    require(all((o[k] != "") == (o["optimal_links"] != "") for k in optimum), "incomplete optimum")
    if not o["directed180"]:
        require(o["optimal_links"] == "", "optimum without delivery")
        return
    path = list(map(int,o["path"].split("-")))
    require(o["path"] == "-".join(map(str,path)), "noncanonical route")
    require(1 <= o["links"] <= 8 and len(path) == len(set(path)) == o["links"]+1 and
            all(1 <= node <= n for node in path) and (path[0],path[-1]) == (o["src"],o["desk"]),
            "invalid traced path")
    require(180 <= o["start_s"] <= r["seconds"], "path start")
    if o["optimal_links"] != "":
        require(0 < o["optimal_links"] <= o["links"] and
                abs(o["snapshot_m"]-o["optimal_m"]-o["excess_m"]) <= .0011, "distance")


def validate(r, rows, *, intervals=(240,)):
    case = r["case"]
    require(r["mode"] in FIXED | SWITCH and r["sf"] in (7,9) and case in SHAPES and
            r["radius"] in (100,200,400) and r["interval"] in intervals and r["budget60"] in (512,4096),
            "unsupported profile")
    n,total,desks = SHAPES[case]
    require((n,total,desks) == (r["nodes"],r["posts"],r["desks"]), "wrong deployment")
    require(len(rows)==total and {o["mid"] for o in rows}==set(range(2,total+2)) and
            len({o["src"] for o in rows})==total, "missing or duplicate reports")
    require(r["all_addr"]==0 and r["max_raw"]+10 <= 200 and r["peak_bytes60"] <= r["budget60"],
            "destination or budget")
    require(r["receivers60"]<=r["receivers180"]<=r["receivers"]<=n and
            r["receivers180"]<=r["pairs180"]<=r["pairs"]<=total*(n-1) and
            r["other_private_bytes"]<=r["monitor_bytes"], "audience")
    for o in rows:
        validate_post(r,o)
    for k in ("desk180","ack180","directed180","switched"):
        require(sum(o[k] for o in rows)==r[k], f"post mismatch {k}")
    for t,k,p in (("arrival_s","p50_arrival_s",50),("arrival_s","p95_arrival_s",95),("ack_s","p95_ack_s",95)):
        require(pct([o[t] for o in rows if o[t]!=""],p)==r[k], f"percentile {k}")


def merge(campaigns, *, intervals=(240,), prefix=""):
    runs, posts, repeats = {}, {}, 0
    schedule = {}
    for directory in campaigns:
        by_run = group(read(Path(directory)/(prefix+"posts.csv"),POST),KEY)
        for r in read(Path(directory)/(prefix+"runs.csv"),RUN):
            k = key(r)
            rows = sorted(by_run.pop(k, []), key=lambda o:o["mid"])
            validate(r, rows, intervals=intervals)
            order = tuple((o["mid"],o["src"]) for o in rows)
            trial = r["case"],r["seed"]
            require(schedule.setdefault(trial,order) == order, "unpaired population")
            if k in runs:
                require(runs[k] == r and posts[k] == rows, f"duplicate changed {k}")
                repeats += 1
            runs[k], posts[k] = r, rows
        require(not by_run,"posts without run")
    require(runs,"no runs")
    return runs, posts, repeats


def copy_table(copies, posts, expected):
    """Other enrolled desks are observers, never the confirmation authority."""
    found = group(copies,("case","mode","seed"))
    require(set(found)==set(expected), "carrier observation matrix")
    for (case,mode,seed),rows in found.items():
        require(mode in ("dispatch","carry"), "copy trial has no fixed address")
        ref = posts[(case,mode,seed,9,200,240,4096)]
        n,total,desks = SHAPES[case]
        require(len(rows)==len(ref)==total,"missing carrier rows")
        for sample,post in zip(sorted(rows,key=lambda x:x["mid"]),ref):
            require((sample["src"],sample["mid"],sample["target"],sample["original"],sample["ack"])
                   ==(post["src"],post["mid"],post["desk"],post["desk180"],post["ack180"])
                   and not post["switched"], "carrier or original desk mismatch")
            other,arrival,count = sample["other_desk"],sample["other_s"],sample["other_count"]
            require((count == 0 and other==arrival=="") or
                    (0 < count < desks and other!="" and n-desks < other <= n and
                     other!=post["desk"] and arrival!="" and 0<=arrival<=180), "other desk claim")
    result = []
    for (case,mode),rows in sorted(group(copies,("case","mode")).items()):
        origin = sum(o["original"] for o in rows)
        other_only = sum(not o["original"] and o["other_count"]>0 for o in rows)
        result.append(dict(case=case,mode=mode,trials=len({o["seed"] for o in rows}),
                           posts=len(rows),original=origin,ack=sum(o["ack"] for o in rows),
                           other_only=other_only,
                           both=sum(o["original"] and o["other_count"]>0 for o in rows),
                           nowhere=len(rows)-origin-other_only))
    return result


def desk_load(items, reference):
    """Match submitted posts against fixed-address dispatch, never against successes only."""
    require(len(items)==len(reference)>0, "empty or incomplete desk comparison")
    groups = group(items, ("seed","desk"))
    result = dict(posts=len(items), targeted=len(groups),
                  max_for_one=max(map(len,groups.values())))
    for metric in ("desk180","ack180"):
        result[metric+"_none"] = sum(not any(i[metric] for i in g) for g in groups.values())
        result[metric+"_max"] = max(sum(i[metric] for i in g) for g in groups.values())
        for outcome in ("gain","loss","both","neither","switched_gain","switched_loss"):
            result[metric+"_"+outcome] = 0
    seen = set()
    for item,prior in zip(items,reference,strict=True):
        identity = item["seed"],item["mid"]
        require(identity not in seen and not prior["switched"] and
                all(item[k]==prior[k] for k in ("case","seed","mid","src","sf","radius","budget60","interval")),
                "unpaired comparison or changed control")
        seen.add(identity)
        for metric in ("desk180","ack180"):
            current,old = item[metric],prior[metric]
            change = (("neither","gain"),("loss","both"))[old][current]
            result[metric+"_"+change] += 1
            if item["switched"] and change in ("gain","loss"):
                result[metric+"_switched_"+change] += 1
    return result


def district_panel(posts):
    # A receipt counts once per submission, irrespective of how many radio
    # frames or copies of the report reached the same or another desk.
    rows = []
    for case in ("wards10000","town10000"):
        for mode in ("quiet","dispatch","dispatch_choice"):
            items, reference = [], []
            for seed in (107,109,113):
                profile = (seed,9,200,240,4096)
                k,ref = (case,mode,*profile),(case,"dispatch",*profile)
                require(k in posts and ref in posts and len(posts[k])==1000,"district trial missing")
                items.extend(posts[k])
                reference.extend(posts[ref])
            rows.append(dict(case=case,mode=mode,trials=3,possible=3*625,**desk_load(items,reference)))
    return rows


def summarize(runs, posts):
    result = []
    profile = [x for x in KEY if x != "seed"]
    base = "posts known viable shortest desk180 directed180 ack180 switched tx wire_bytes control legs retry deltas short_fetch receivers180 receivers pairs180 pairs all_pairs monitor_bytes other_private_bytes held resumed limited blocked rx_collision report_collision ack_wait".split()
    maximum = "peak60_s peak_bytes60 started_bytes60 monitor_rx60 air_hour_s max_raw".split()
    for k,trials in sorted(group(runs.values(),profile).items()):
        total = dict(zip(profile,k))
        total.update(nodes=trials[0]["nodes"],desks=trials[0]["desks"],trials=len(trials))
        total.update({f:sum(r[f] for r in trials) for f in base})
        total.update({f:max(r[f] for r in trials) for f in maximum})
        total["air_s"] = round(sum(r["air_s"] for r in trials),3)
        total["stations"] = (total["nodes"]-int(trials[0]["posts"]==1))*len(trials)
        total["opportunities"] = (total["nodes"]-1)*total["posts"]
        items = [o for t in trials for o in posts[key(t)]]
        for name,grouped in (("original",[r for r in items if not r["switched"]]),
                             ("alternate",[r for r in items if r["switched"]]),
                             ("city",[r for r in items if region(r["case"],r["src"])=="city"]),
                             ("local",[r for r in items if region(r["case"],r["src"])=="local"])):
            total[name+"_posts"] = len(grouped)
            total[name+"_arrived"] = sum(o["desk180"] for o in grouped)
            total[name+"_ack"] = sum(o["ack180"] for o in grouped)
        auditable = [o for o in items if o["optimal_links"]!=""]
        total.update(auditable=len(auditable),
                     shortest_links=sum(o["optimal_links"]==o["links"] for o in auditable),
                     shortest_m=sum(o["excess_m"]==0 for o in auditable),
                     p95_excess_m=pct([o["excess_m"] for o in auditable],95),
                     desk120=sum(at_most(o["arrival_s"],120) for o in items),
                     ack120=sum(at_most(o["ack_s"],120) for o in items),
                     arrival_p50=pct([o["arrival_s"] for o in items if o["desk180"]],50),
                     arrival_p95=pct([o["arrival_s"] for o in items if o["desk180"]],95),
                     min_arrived=min(r["desk180"] for r in trials),
                     max_arrived=max(r["desk180"] for r in trials))
        result.append(total)
    return result
