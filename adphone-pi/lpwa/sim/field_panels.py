"""Compare software versions and compute trial-level paired intervals."""
from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter
from pathlib import Path
from statistics import fmean

from .field_data import (ACCESS, COMMON, FAULT, GOALS, PACING, PROBES, SHAPES, assigned,
                         at_most, group, pct, read, region, require)


def totals(rows, fields):
    out = {}
    for field in fields.split():
        values = [x[field] for x in rows if x[field] != ""]
        require(len(values) in (0,len(rows)), f"partial {field}")
        out[field] = sum(values) if values else ""
    return out


def trial_groups(rows, fields, expected):
    grouped = group(rows,fields)
    require(len(grouped)==expected, f"expected {expected} conditions")
    for trial in grouped.values():
        trial.sort(key=lambda r:r["seed"])
        require([r["seed"] for r in trial] == list(range(1,51)), "expected 50 paired trials")
    return grouped


def compare_versions(ref, local, objectives, recovery, pacing):
    base = trial_groups(ref, ["condition"], 8)
    variant = trial_groups(local, ["condition"], 8)
    goals = trial_groups(objectives, ["condition"], 32)
    standard = trial_groups(recovery, ["resend_on_recovery","msg_dedup"], 4)
    paced = trial_groups(pacing, ["spacing","msg_dedup"], 8)
    cross_checks = Counter()
    require(base.keys()==variant.keys() and base.keys() <= goals.keys(),"wrong version selection")
    for k in base:
        for r,c,g in zip(base[k],variant[k],goals[k]):
            for f in COMMON:
                if f != "inbox_extra":
                    require(r[f]==c[f], f"changed metric {k} {f}")
                require(c[f]==g[f], f"unreproducible metric {k} {f}")
            cross_checks["same"] += 1
    for k,g in paced.items():
        require(k[0] in (0,6,12,24) and k[1] in (0,1), "unknown pacing")
        for row,orig in zip(g,standard[1,k[1]]):
            require(row["resend_on_recovery"]==1 and
                    (row["min_gap_s"]=="" or row["min_gap_s"]+.000001 >= k[0]) and
                    0<=row["within120_of_reconnect"]<=row["after_cut"]<=row["during_cut"]<=row["posts"],
                    "invalid reconnect data")
            if not k[0]:
                require(all(row[f]==orig[f] for f in COMMON),"zero spacing changed")
                cross_checks["zero"] += 1
    for row in objectives+recovery+pacing:
        require(re.fullmatch(r"E[123]-T2-[A-Za-z0-9+]+-[A-Za-z0-9+]+",row["condition"]) and
                re.fullmatch("[a-f0-9]{64}",row["definition_sha256"]) and
                row["nodes"]==4 and 0 <= row["within180"] <= row["delivered"] <= row["posts"],
                "wrong condition or denominator")
    check_deadlines(objectives)
    for r in recovery+pacing:
        require(r["sf"]==9 and r["condition"]=="E2-T2-D0600-M4", "wrong recovery panel")
    return cross_checks


def check_deadlines(rows,nodes=4):
    for r in rows:
        require(r["sf"]==7 and r["nodes"]==nodes and 0<=r["within120"]<=r["within180"]<=
                r["within3600"]<=r["within86400"]<=r["delivered"]<=r["posts"] and
                0<=r["censored120"]<=r["censored3600"]<=r["censored86400"]<=r["posts"]-r["delivered"],
                "wrong deadlines")


def cap_table(rows, objectives):
    check_deadlines(rows)
    reference = {(r["condition"],r["seed"]):r for r in objectives}
    for r in rows:
        m = re.fullmatch(r"E3cap-([HP])-T2-I(60|20|05|02)-M3",r["condition"])
        require(m and re.fullmatch("[a-f0-9]{64}",r["definition_sha256"]), "unknown airtime cap")
        control = reference.get((f"E3-T2-I{m[2]}-M3",r["seed"]))
        require(control is not None and control["posts"]==r["posts"] and
                control["definition_sha256"]!=r["definition_sha256"],"missing paired cap control")
    return objective_table(rows,8)


def objective_table(rows,expected=32):
    result = []
    for (name,),grouped in sorted(trial_groups(rows,["condition"],expected).items()):
        result.append(dict(condition=name,seeds=len(grouped),
            **totals(grouped,"posts within120 within180 within3600 delivered censored120 censored3600 "
                    "censored86400 after_start delivered_after app_extra inbox_extra resends all_tx"),
            highest_hour=max(r["peak_hour_s"] for r in grouped),
            delivery_mean_pct=round(100*fmean(r["delivered"]/r["posts"] for r in grouped),3)))
    return result


def plan_table(matrix,objectives,caps):
    """All stock E1, E2, E3 rows plus the M3 subset of E3cap."""
    folder = Path(__file__).resolve().parents[1]/"experiments"/"sim"
    definitions = {}
    for panel in ("E1","E2","E3","E3cap"):
        items = json.loads((folder/(panel+".json")).read_text(encoding="utf8"))["conditions"]
        for item in items:
            if panel!="E3cap" or item["condition"].endswith("-M3"):
                definitions[item["condition"]] = item
    controls = [r | dict(group_messages=0,group_attributed=0) for r in objectives+caps]
    all_rows = matrix+controls
    cases = trial_groups(all_rows,["condition"],102)
    require(set(definitions)=={k[0] for k in cases}, "experiment matrix does not match source")
    result = []
    for (name,),trial in sorted(cases.items()):
        spec = definitions[name]
        digest = hashlib.sha256(json.dumps(spec,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        nodes = {"line3":3, "diamond4":4, "ladder6":6, "random20":20}[spec["scenario"]]
        check_deadlines(trial,nodes)
        for r in trial:
            require(r["definition_sha256"]==digest and r["posts"]>0 and
                    r["posts"]+r["group_messages"]==spec.get("messages",60 if nodes==20 else 20) and
                    (nodes==20 or not r["group_messages"]) and
                    r["delivered_after"]<=min(r["after_start"],r["delivered"]) and
                    r["after_start"]<=r["posts"],"experiment definition or denominator changed")
        result.append(dict(condition=name,nodes=nodes,seeds=len(trial),
                           **totals(trial,"posts group_messages within120 within180 within3600 delivered "
                                          "censored120 censored3600 censored86400 after_start delivered_after "
                                          "app_extra inbox_extra resends all_tx attributed_tx group_attributed"),
                           peak_hour_s=max(r["peak_hour_s"] for r in trial),
                           delivery_mean_pct=round(100*fmean(r["delivered"]/r["posts"] for r in trial),3)))
    return result


def restore_table(rows, matrix, objectives):
    """M4 is regenerated for waiting-time data, then checked against stock E2."""
    from .field_data import MATRIX
    folder = Path(__file__).resolve().parents[1]/"experiments"/"sim"
    defs = json.loads((folder/"E2.json").read_text(encoding="utf8"))["conditions"]
    spec = {c["condition"]:c for c in defs if c["condition"].endswith("-M4")
            and c["scenario"] in ("diamond4","random20")}
    stock = {(r["condition"],r["seed"]):r for r in matrix+objectives}
    cases = trial_groups(rows,["condition","resend_on_recovery"],20)
    require(set(cases)=={(k,on) for k in spec for on in (0,1)}, "incomplete recovery pairs")
    result=[]
    for (name,on),trial in sorted(cases.items()):
        base = spec[name]
        variant = dict(base,resend_on_recovery=True) if on else base
        digest = hashlib.sha256(json.dumps(variant,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        single = base["scenario"]=="diamond4"
        check_deadlines(trial, 4 if single else 20)
        for r,control in zip(trial,cases[(name,0)]):
            ref=stock.get((name,r["seed"]))
            require(ref and all(control[k]==ref.get(k,0) for k in MATRIX), "M4 repeat differs from E2")
            require(r["definition_sha256"]==digest and re.fullmatch("[a-f0-9]{64}",r["traffic_sha256"])
                    and control["traffic_sha256"]==r["traffic_sha256"]
                    and all(r[k]==control[k] for k in ("posts","group_messages","duration_s","during_cut"))
                    and r["peak_resends_30s"]<=r["resends"], "recovery pair mismatch")
            if single and base.get("faults"):
                require(r["within120_of_reconnect"]<=r["after_cut"] and
                        r["after_cut"]+r["before_end"]<=min(r["delivered"],r["during_cut"]) and
                        r["during_cut"]<=r["posts"] and r["sum_wait_s"]!="", "invalid recovery waits")
            else:
                require(all(r[k]=="" for k in ("during_cut","after_cut","before_end","sum_wait_s",
                        "within120_of_reconnect")), "no unique restoration time")
        s=totals(trial,"posts group_messages within120 within180 within3600 censored3600 delivered "
                 "app_extra inbox_extra resends all_tx air_s during_cut after_cut before_end "
                 "within120_of_reconnect sum_wait_s")
        s["air_s"]=round(s["air_s"],6)
        if s["sum_wait_s"]!="":
            s["sum_wait_s"]=round(s["sum_wait_s"],6)
        result.append(dict(condition=name,resend_on_recovery=on,seeds=len(trial),**s,
                           max_peak_30=max(r["peak_resends_30s"] for r in trial),
                           recovery_mean=round(s["sum_wait_s"]/s["after_cut"],3) if s["after_cut"] else ""))
    return result


def notice_table(rows):
    cases=group(rows,["radius","mode"])
    modes=("quiet","community","notice","reach","sustain")
    require(set(cases)=={(d,m) for d in (100,200,400) for m in modes},"missing notice modes")
    result=[]
    for d in (100,200,400):
        for m in modes:
            part=cases[(d,m)]
            require(sorted(r["seed"] for r in part)==[131,137,139,149,151],"incomplete notice trials")
            for r in part:
                counts=[r[f"n{t}"] for t in (60,180,300,600,899)]
                require(r["case"]=="one1000" and r["sf"]==9 and r["interval"]==240 and
                        r["posts"]==1 and r["nodes"]==1000 and r["desks"]==16 and
                        r["listeners"]==999 and counts==sorted(counts) and counts[-1]<=999 and
                        r["ack180"]<=r["directed180"]<=r["desk180"]<=min(1,r["n180"]) and
                        not r["all_addr"] and r["peak_bytes60"]<=4096 and r["max_raw"]+10<=200
                        and r["short_fetch"]+r["deltas"]<=r["tx"],"notice denominator or framing")
                for p in (50,90,99,100):
                    t=r[f"t{p}_s"]
                    require((t=="" or 0<t<=899) and all((t!="" and t<=limit)==
                            (r[f"n{limit}"]*100>=999*p) for limit in (60,180,300,600,899)),
                            "notice threshold timing")
            sumrow=totals(part,"listeners n60 n180 n300 n600 n899 desk180 directed180 ack180 "
                          "tx wire_bytes deltas short_fetch air_s")
            sumrow["air_s"]=round(sumrow["air_s"],3)
            result.append(dict(radius=d,mode=m,seeds=len(part),**sumrow,
                               min899=min(r["n899"] for r in part),max899=max(r["n899"] for r in part),
                               half=sum(r["t50_s"]!="" for r in part),all999=sum(r["n899"]==999 for r in part),
                               peak_bytes60=max(r["peak_bytes60"] for r in part)))
    return result


def recovery_table(rows, spacing=False):
    fields = ["resend_on_recovery","msg_dedup"]+(["spacing"] if spacing else [])
    result = []
    for k,trial in sorted(trial_groups(rows,fields,8 if spacing else 4).items()):
        record = dict(zip(fields,k))
        record.update(seeds=len(trial), **totals(trial,"posts delivered within180 inbox_extra app_extra resends all_tx"))
        if spacing:
            record.update(totals(trial,"during_cut after_cut within120_of_reconnect"))
            record.update(max_peak_30=max(r["peak_resends_30s"] for r in trial),
                          recovery_mean=round(sum(r["sum_wait_s"] for r in trial)/record["after_cut"],3)
                          if record["after_cut"] else "")
        result.append(record)
    return result


def fault_table(rows):
    fields = ["interval","scenario","mode"]
    cases = {"stable","change","return45","return85","return180","isolated","sender_restart",
             "desk_restart","desk_slow10","desk_fast10","desk_fast5"}
    result = []
    for k,trial in sorted(trial_groups(rows,fields,88).items()):
        require(k[0] in (240,60) and k[1] in cases and k[2] in ("quiet","dispatch","community","contact"),
                "fault condition")
        for r in trial:
            require(r["sf"]==9 and r["attempts"]<=3 and
                    0<=r["ack180"]<=r["directed180"]<=r["desk180"]<=1 and
                    all(at_most(r[t],180)==r[c] for t,c in
                        [("arrived_s","desk180"),("directed_s","directed180"),("ack_s","ack180")]),
                    "invalid fault record")
            times = [r[t] for t in ("arrived_s","directed_s","ack_s") if r[t]!=""]
            require(times==sorted(times) and (r["ack_s"]=="" or r["directed_s"]!="") and
                    (r["directed_s"]=="" or r["arrived_s"]!=""), "impossible receipt")
        row = dict(zip(fields,k))
        row.update(seeds=len(trial),**totals(trial,"known desk180 directed180 ack180 attempts tx retained210"))
        result.append(row)
    return result


def version_table(rows, faults):
    profiles = ("SSS","OOO","OON","ONO","ONN","NOO","NON","NNO","NNN")
    scenarios = ("stable","change","return85","isolated")
    controls = {(r["scenario"],r["mode"],r["seed"]):r for r in faults if r["interval"]==240}
    outputs = []
    for (scenario,profile),trial in sorted(trial_groups(rows,["scenario","mode"],36).items()):
        require(scenario in scenarios and profile in profiles, "unknown mixed-version trial")
        for r in trial:
            require(r["sf"]==9 and r["interval"]==240 and r["attempts"]<=3 and
                    0<=r["ack180"]<=r["directed180"]<=r["desk180"]<=1 and
                    (scenario!="isolated" or not r["desk180"]) and
                    all(at_most(r[t],180)==r[c] for t,c in
                        [("arrived_s","desk180"),("directed_s","directed180"),("ack_s","ack180")]),
                    "mixed-version delivery or deadline")
            if profile in ("SSS","OOO","NNN"):
                mode = "contact" if profile=="NNN" else "quiet"
                control = controls[scenario,mode,r["seed"]]
                require((r|dict(mode=mode))==control,"unexpected cross-version control change")
        outputs.append(dict(scenario=scenario,mode=profile,seeds=len(trial),
                            **totals(trial,"desk180 directed180 ack180 attempts tx")))
    return outputs


def recall_table(rows, faults):
    controls = {r["seed"]:r for r in faults if r["interval"]==240 and r["scenario"]=="desk_restart"
                and r["mode"]=="dispatch"}
    result = []
    groups = trial_groups(rows,["scenario","mode"],15)
    for scenario in ("same","gap85","changed","isolated","all_reboot"):
        for mode in ("dispatch","roster","recall"):
            entries = groups.get((scenario,mode))
            require(entries is not None,"missing reboot trial")
            for row in entries:
                before = controls[row["seed"]]
                require((row["before"],row["confirmed"])==(before["desk180"],before["ack180"])
                        and row["restored_charges"]>0 and row["sent"]<=row["requests"]<=4
                        and row["tx_after"]>=row["sent"] and (mode!="dispatch" or not row["requests"])
                        and row["visible"]==int(at_most(row["return_s"],180))
                        and (row["return_s"]=="" or
                             row["visible"] and (scenario!="gap85" or row["return_s"]>=85))
                        and (not row["visible"] or scenario not in {"isolated","all_reboot"}),
                        "invalid desk restart result")
                if mode=="recall" and scenario in ("isolated","all_reboot"):
                    baseline=groups[scenario,"dispatch"][row["seed"]-1]
                    require(not row["requests"] and baseline["tx_after"]==row["tx_after"],
                            "unnecessary pulls after complete loss")
            result.append(dict(scenario=scenario,mode=mode,seeds=len(entries),
                           **totals(entries,"before confirmed visible requests sent tx_after"),
                           regained=sum(r["before"]*r["visible"] for r in entries),
                           regained_confirmed=sum(r["confirmed"]*r["visible"] for r in entries),
                           within30=sum(at_most(r["return_s"],30) for r in entries),
                           within120=sum(at_most(r["return_s"],120) for r in entries),
                           peak_sent=max(r["sent"] for r in entries)))
    return result


def access_table(rows, posts):
    source = {}
    for k,items in posts.items():
        case,_,seed,sf,radius,_,budget = k
        if (sf,radius,budget)==(9,200,4096):
            for o in items:
                source[case,seed,o["mid"]] = o["src"]
    seen, result = set(), []
    cases = {"city1000","free1000","wards4096","town4096","wards10000","town10000"}
    for (case,seed), cohort in sorted(group(rows,["case","seed"]).items()):
        require(case in cases and len(cohort)==SHAPES[case][1],"access panel")
        for o in cohort:
            k = case,seed,o["mid"]
            require(k not in seen and source.get(k)==o["src"] and
                    assigned(case,o["src"])==o["target"] and region(case,o["src"])==o["walkers"] and
                    o["sf"]==9 and o["radius"]==200, "access and actual submissions disagree")
            for dt in PROBES:
                h = o["hops_"+str(dt)]
                require((h=="" or 1<=h<=8) and o["direct_desks_"+str(dt)]<=SHAPES[case][2],
                        "invalid snapshot")
            seen.add(k)
    for (case,walkers),subset in sorted(group(rows,["case","walkers"]).items()):
        result.append(dict(case=case,walkers=walkers,posts=len(subset),
                    seeds=len({r["seed"] for r in subset}),
                    initial=sum(bool(r["hops_0"]) for r in subset),
                    any_probe=sum(any(r["hops_"+str(t)] for t in PROBES) for r in subset),
                    some_desk=sum(any(r["direct_desks_"+str(t)] for t in PROBES) for r in subset)))
    return result


def opportunity_outcomes(rows, posts):
    """Theoretical snapshots versus delivered messages. No feedback to routers."""
    probes = {(r["case"],r["seed"],r["mid"]):r for r in rows}
    counts = {}
    for (case,mode,seed,sf,radius,_,budget),items in posts.items():
        if (sf,radius,budget)!=(9,200,4096) or (case,seed,items[0]["mid"]) not in probes:
            continue
        for o in items:
            p = probes[case,seed,o["mid"]]
            require(p["src"]==o["src"] and (p["target"]!=o["desk"])==bool(o["switched"]),
                    "opportunity join changed recipient")
            state = "initial" if p["hops_0"] else (
                "later" if any(p[f"hops_{dt}"] for dt in PROBES) else "unobserved")
            key = case,mode,p["walkers"],state
            c = counts.setdefault(key,Counter(posts=0,switched=0,original=0,original_ack=0,
                                              alternate=0,alternate_ack=0,some_direct_desk=0))
            c["posts"] += 1
            c["switched"] += o["switched"]
            which = "alternate" if o["switched"] else "original"
            c[which] += o["desk180"]
            c[which+"_ack"] += o["ack180"]
            c["some_direct_desk"] += int(any(p[f"direct_desks_{dt}"] for dt in PROBES))
    return [dict(case=c,mode=m,walkers=w,snapshots=t,**counts[c,m,w,t])
            for c,m,w,t in sorted(counts)]


def paired(label, previous, current, score, draws=10000):
    """Resample whole trials. Each pair of rows has one shared seed."""
    require([o["seed"] for o in previous]==[o["seed"] for o in current], "trial order")
    delta = [score(b)-score(a) for a,b in zip(previous,current)]
    rng = random.Random(231223)
    reps = [sum(rng.choices(delta,k=len(delta)))/len(delta) for _ in range(draws)]
    return dict(comparison=label,trials=len(delta),mean=round(fmean(delta),5),
                lower=round(pct(reps,2.5),5),upper=round(pct(reps,97.5),5))


def contrasts(goals, faults, pacing):
    g = trial_groups(goals,["condition"],32)
    f = trial_groups(faults,["interval","scenario","mode"],88)
    p = trial_groups(pacing,["spacing","msg_dedup"],8)
    rows = []
    for a,b in (("M1","M2"),("M1","M1+"),("M2","M3")):
        rows.append(paired(f"E1 stop {b} minus {a} percentage points",
            g[f"E1-T2-{a}-stop",],g[f"E1-T2-{b}-stop",],
            lambda r:100*r["delivered_after"]/r["after_start"]))
    for metric in ("within120","within3600","delivered"):
        rows.append(paired(f"E2 600s M4 minus M3 {metric} percentage points",
            g["E2-T2-D0600-M3",],g["E2-T2-D0600-M4",],lambda r:100*r[metric]/r["posts"]))
    rows.append(paired("E3 M3 2s minus 20s percentage points",
                g["E3-T2-I20-M3",],g["E3-T2-I02-M3",],lambda r:100*r["delivered"]/r["posts"]))
    for gap in (6,12,24):
        rows.append(paired(f"R1 on R2 off {gap}s minus 0s frames",p[0,0],p[gap,0],lambda r:r["all_tx"]))
    for interval in (60,240):
        for case in ("change","return45","return85"):
            for mode in ("quiet","dispatch"):
                rows.append(paired(f"{interval}s {case} contact minus {mode} desk180 percentage points",
                    f[interval,case,mode],f[interval,case,"contact"],lambda r:100*r["desk180"]))
    return rows
