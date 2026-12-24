"""Build or independently re-check the local study. Never contact radios or a server."""
from __future__ import annotations

import argparse
import itertools
import json
import tempfile
from pathlib import Path

from .field_data import (ACCESS, COMMON, COPIES, FAULT, GOALS, HOLDOUT, MATRIX, PACING, POST, RECALL, RESTORE, RUN, SHAPES,
                         assigned, copy_table, district_panel, group, key, merge, read, require, save, summarize)
from .field_panels import (access_table, cap_table, compare_versions, contrasts, fault_table, opportunity_outcomes,
                           notice_table, objective_table, plan_table, recall_table, recovery_table, restore_table, version_table)
from .process_audit import BATCHES, MODES as PROCESS_MODES, process_tables, read_experiments
from .day_audit import COLUMNS as DAY, daily_summary
from . import fixed_target, relay_search

STUDY = Path(__file__).resolve().parents[2]/"docs"/"field-study"
AUXILIARY = {"reference":("compat_reference", COMMON), "candidate":("compat_candidate", COMMON),
             "recovery":("compat_recovery", COMMON), "pacing":("reconnect", PACING),
             "objectives":("goals", GOALS), "cap":("cap", GOALS), "recall":("reboot", RECALL),
             "restore":("recoverymatrix",RESTORE), "mixed":("versions",FAULT), "daily":("day",DAY),
             "holdout":("holdout",HOLDOUT)}
TRACE_MODES = ("standard","dispatch","community","contact","notice")
BUILD = "a527044ea0926c7b8a658d490e6caab4d744b2fa"


def new_json(file, value):
    with file.open("x", encoding="utf8",newline="\n") as f:
        f.write(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",",":"),allow_nan=False)+"\n")


def plan_keys(plan):
    expected = []
    for item in plan:
        expected.extend(itertools.product(item["cases"],item["modes"],item["seeds"],[item["sf"]],
                                          [item["radius"]],[240],[item["budget"]]))
    return expected


def make_traces():
    # Independent small trace, never a sample from a larger workload.
    from .map_playback import Demo, SCENES
    return {service:{s:Demo(s,service=service,sf=9).run()["events"] for s in SCENES}
            for service in TRACE_MODES}


def check_traces(traces):
    require(set(traces)==set(TRACE_MODES),"trace modes")
    for service,scenes in traces.items():
        require(set(scenes)=={"direct","relay","change","return","offline"},"trace scenarios")
        for name,trace in scenes.items():
            previous = -1.
            arrived = False
            for step in trace:
                require(set(step) <= {"event","t","dest","addr","size","cost","hops","src","via"},
                        "unexpected trace data")
                require(previous<=step["t"]<=181 and step["event"].replace("_","").isalpha(),"trace")
                previous = step["t"]
                if "size" in step:
                    require(0<step["size"]<=200 and step["dest"] in (1,2,3,4) and
                            step["addr"] in (1,2,3,4) and step["addr"]!=step["dest"],"trace packet")
                if step["event"]=="map_desk":
                    arrived = step["addr"]==3
                if step["event"]=="map_delivered":
                    require(arrived and step["addr"]==1 and name!="offline", "invalid trace receipt")


def fleet_review(file):
    # Rebuild the exact expected schema. Do not publish a real roster or raw checks.
    data = json.loads(file.read_text(encoding="utf8"))
    def expected(size,valid):
        return dict(complete=valid,compatible_reviewed=valid,hardware_checked=False,registered=10000,
                    reviewed=size,missing=10000-size,missing_desks=10000-size,services={"dispatch":size},
                    warnings={"volatile_accounting":size}, errors={} if valid else
                    dict(duplicate_address=1,mixed_modulation=1,roster_mismatch=1,wrong_expected_rx=1))
    example = dict(synthetic=True,members=10000,desks=625,roster_bytes=1798936,check_bytes=5318910,
                   compatible=expected(10000,True),inconsistent=expected(9999,False))
    require(data==example, "unexpected or incomplete fleet rehearsal")
    return example


def inspect_posts(runs, posts, access, copies):
    """Compact drill-down. Only synthetic station IDs and measured scalars."""
    ix = {k:i for i,k in enumerate(runs)}
    packets = []
    for k,r in runs.items():
        rows = posts[key(r)]
        require([p["mid"] for p in rows]==list(range(2,2+len(rows))),"unaligned post index")
        packets.append([[p["src"],p["desk"],assigned(r["case"],p["src"]),p["arrival_s"],p["ack_s"],
                         p["path"],p["moving_m"],p["snapshot_m"],p["optimal_links"],p["optimal_m"]]
                        for p in rows])
    probes = {f"{p['case']}/{p['seed']}/{p['mid']}":[p[f"hops_{d}"] for d in (0,60,120,180)]
              for p in access}
    other = {f"{ix[(p['case'],p['mode'],p['seed'],9,200,240,4096)]}/{p['mid']}":
             [p["other_desk"],p["other_s"],p["other_count"]] for p in copies}
    return dict(packets=packets,probes=probes,other=other)


def assemble(raw, prefix, target, plan):
    def file(name):
        return raw/(prefix+name+".csv")
    folders = [raw/(prefix+r["name"]) for r in plan]
    runs, posts, repeats = merge(folders)
    expected = plan_keys(plan)
    require(set(runs)==set(expected) and repeats==len(expected)-len(runs),"incomplete campaign")
    target.mkdir(parents=True)
    save(target/"runs.csv",(runs[k] for k in sorted(runs)),RUN)
    save(target/"posts.csv",(o for k in sorted(posts) for o in posts[k]),POST)
    for table, schema in (("runs",RUN), ("posts",POST)):
        path = raw/(prefix+"fixed")/(table+".csv")
        save(target/("fixed_"+table+".csv"),read(path,schema),schema)
    for table, schema in (("runs",RUN), ("posts",POST), ("flags",relay_search.FLAGS)):
        path = raw/(prefix+"search")/(table+".csv")
        save(target/("search_"+table+".csv"),read(path,schema),schema)
    for name,(source,fields) in AUXILIARY.items():
        save(target/(name+".csv"),read(file(source),fields),fields)
    save(target/"access.csv",(row for tag in ("access","access10","moreaccess")
                              for row in read(file(tag),ACCESS)),ACCESS)
    save(target/"faults.csv",list(read(file("fault"),FAULT))+list(read(file("contactfault"),FAULT)),FAULT)
    save(target/"matrix.csv",(row for tag in ("matrixfault","matrixload")
                              for row in read(file(tag),MATRIX)),MATRIX)
    save(target/"copies.csv",(row for job,path in zip(plan,folders) if job.get("copies")
                              for row in read(path/"copies.csv",COPIES)),COPIES)
    new_json(target/"traces.json",make_traces())
    new_json(target/"fleet.json",fleet_review(raw/(prefix+"fleet.json")))
    new_json(target/"processes.json",read_experiments(raw,prefix))
    new_json(target/"campaigns.json",plan)
    del runs, posts
    report(target,target)


def report(source, out):
    plan = json.loads((source/"campaigns.json").read_text(encoding="utf8"))
    traces = json.loads((source/"traces.json").read_text(encoding="utf8"))
    check_traces(traces)
    fleet = fleet_review(source/"fleet.json")
    process_runs, process_rows = process_tables(json.loads((source/"processes.json").read_text(encoding="utf8")))
    runs, posts, repeated = merge([source])
    fixed, fixed_posts, fixed_repeated = merge([source], intervals=fixed_target.INTERVALS, prefix="fixed_")
    same = set(runs).intersection(fixed)
    require(len(same)==3 and not fixed_repeated and
            all(runs[k]==fixed[k] and posts[k]==fixed_posts[k] for k in same),
            "mismatching controls in fixed-target study")
    fixed_rows = fixed_target.check(fixed, fixed_posts)
    search, search_posts, search_repeated = merge([source], prefix="search_")
    require(not search_repeated, "repeated relay search trial")
    search_rows = relay_search.check(search, search_posts,
        read(source/"search_flags.csv",relay_search.FLAGS), fixed, fixed_posts)
    expected = plan_keys(plan)
    require(set(runs)==set(expected) and not repeated,"lost trials after merge")
    panels = {k:list(read(source/(k+".csv"),v)) for k,v in (
        [(name,fields) for name,(_,fields) in AUXILIARY.items()]+
        [("access",ACCESS),("faults",FAULT),("matrix",MATRIX)])}
    match = compare_versions(*(panels[k] for k in ("reference","candidate","objectives","recovery","pacing")))
    require(set(group(panels["access"],["case","seed"])) ==
            {(n,s) for n in ("city1000","free1000","wards4096","town4096","wards10000","town10000")
             for s in ((107,109,113) if SHAPES[n][0]==10000 else (83,89,97))}, "missing access panel")
    stats = dict(reference=BUILD, trials=len(runs), agreeing_repeats=len(expected)-len(runs),
                 reports=sum(len(p) for p in posts.values()), comparisons=match["same"], zero_spacing=match["zero"],
                 frames=sum(r["tx"] for r in runs.values()), no_dest=sum(r["all_addr"] for r in runs.values()),
                 max_frame=max(r["max_raw"]+10 for r in runs.values()), fault_trials=len(panels["faults"]),
                 objective_trials=len(panels["objectives"]), cap_trials=len(panels["cap"]),
                 access_rows=len(panels["access"]), fleet_reviewed=fleet["compatible"]["reviewed"],
                 traces=sum(map(len,traces.values())), reboot_trials=len(panels["recall"]),
                 version_trials=len(panels["mixed"]),extra_matrix_trials=len(panels["matrix"]),
                 restore_pairs=len(panels["restore"])//2,process_experiments=len(process_runs),
                 day_trials=len(group(panels["daily"],["mode","seed"])),notice_trials=len(panels["holdout"]),
                 fixed_trials=len(fixed), fixed_controls=len(same),
                 search_trials=len(search), search_controls=len(set(search).intersection(fixed)),
                 process_replays=sum(r["replayed"] for r in process_runs))
    copy_keys = [k[:3] for k in plan_keys([p for p in plan if p.get("copies")])]
    copies = list(read(source/"copies.csv",COPIES))
    carriers = copy_table(copies,posts,copy_keys)
    # Do not silently compare an exploratory single seed with three trials.
    regional = {k:v for k,v in runs.items() if v["seed"]==107 and v["nodes"]==10000}
    region_posts = {k:posts[k] for k in regional}
    regional_access = [v for v in panels["access"] if v["seed"]==107]
    fields = dict(summary=summarize(runs,posts),opportunity=access_table(panels["access"],posts),
                  area107=summarize(regional,region_posts),probes107=access_table(regional_access,region_posts),
                  carriers=carriers,cohorts=opportunity_outcomes(panels["access"],posts),
                  disruption=fault_table(panels["faults"]),deadlines=objective_table(panels["objectives"]),
                  caps=cap_table(panels["cap"],panels["objectives"]),
                  reboot=recall_table(panels["recall"],panels["faults"]),
                  versions=version_table(panels["mixed"],panels["faults"]),
                  process_runs=process_runs,process_summary=process_rows,
                  daily_summary=daily_summary(panels["daily"]),
                  fixed_summary=fixed_rows,
                  search_summary=search_rows,
                  district_summary=district_panel(posts),
                  holdout_summary=notice_table(panels["holdout"]),
                  matrix_summary=plan_table(panels["matrix"],panels["objectives"],panels["cap"]),
                  restore_summary=restore_table(panels["restore"],panels["matrix"],panels["objectives"]),
                  switches=recovery_table(panels["recovery"]),spacing=recovery_table(panels["pacing"],True),
                  paired=contrasts(panels["objectives"],panels["faults"],panels["pacing"]))
    for r in fields["summary"]:
        expected_n = 1 if r["nodes"]==10000 and r["mode"] not in ("quiet","dispatch","dispatch_choice") else 3
        require(r["trials"]==expected_n,"unpaired service coverage")
    for name,data in fields.items():
        save(out/(name+".csv"),data)
    new_json(out/"audit.json",stats)
    payload = json.dumps({**fields,"tests":stats,"traces":traces,"runs":list(runs.values()),"day":panels["daily"],
                          "holdout":panels["holdout"],
                          "fixed_runs":list(fixed.values()),
                          **inspect_posts(runs,posts,panels["access"],copies)},
                         sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)
    template = Path(__file__).with_name("field_view.html").read_text(encoding="utf8")
    require(template.count("__ADREN_FIELD_JSON__")==1, "missing report slot")
    with (out/"index.html").open("x",encoding="utf8",newline="\n") as f:
        f.write(template.replace("__ADREN_FIELD_JSON__",payload.replace("<","\\u003c")))
    print(json.dumps(stats,sort_keys=True))


def verify(folder):
    with tempfile.TemporaryDirectory() as temp:
        out = Path(temp)
        report(folder,out)
        for file in out.iterdir():
            require((folder/file.name).read_bytes()==file.read_bytes(),f"generated content differs: {file.name}")
    print("CSV tables and offline view match.")


def print_commands(plan):
    print("# In a clean reference lpwa/ directory with only sim/compat_campaign.py added")
    print("python -B -m sim.compat_campaign --panel common --seeds 50 --out <absolute-raw-path>/compat_reference.csv")
    print("# In the candidate lpwa/ directory with a new raw/ subdirectory")
    for panel,table in (("common","compat_candidate"),("objectives","goals"),("cap","cap"),
                       ("recovery","compat_recovery"),("pacing","reconnect")):
        print("python -B -m sim.compat_campaign --panel",panel,"--seeds 50 --out raw/"+table+".csv")
    for modes,table in (("quiet dispatch community","fault"),("contact","contactfault")):
        print("python -B -m sim.map_faults --intervals 240 60 --modes",modes,"--seeds 50 --out raw/"+table+".csv")
    print("python -B -m sim.map_recall --seeds 50 --out raw/reboot.csv")
    print("python -B -m sim.plan_matrix --panel faults --seeds 50 --out raw/matrixfault.csv")
    print("python -B -m sim.plan_matrix --panel load --seeds 50 --out raw/matrixload.csv")
    print("python -B -m sim.recovery_matrix --seeds 50 --out raw/recoverymatrix.csv")
    print("python -B -m sim.map_mixed --seeds 50 --out raw/versions.csv")
    print("python -B -m sim.fleet_lab --out raw/fleet.json")
    print("python -B -m sim.map_day --seeds 17 23 41 --out raw/day.csv")
    print("python -B -m sim.notice_holdout --jobs 2 --out raw/holdout.csv")
    print("python -B -m sim.fixed_target run --jobs 2 --out raw/fixed")
    print("python -B -m sim.relay_search --jobs 2 --out raw/search")
    for name,seeds in BATCHES.items():
        print("python -B -m sim.process_lab --modes", " ".join(PROCESS_MODES) if name=="together" else name,
              "--seeds", *seeds, "--out raw/proc_"+name+".jsonl")
    for cases,seeds,table in (("city1000 free1000 wards4096 town4096","83 89 97","access"),
                              ("wards10000 town10000","107","access10"),
                              ("wards10000 town10000","109 113","moreaccess")):
        print("python -B -m sim.map_access --cases",cases,"--seeds",seeds,"--out raw/"+table+".csv")
    for item in plan:
        if item.get("copies"):
            print("python -B -m sim.map_carriers --cases",*item["cases"],"--modes",*item["modes"],
                  "--seeds",*item["seeds"],"--out raw/"+item["name"])
            continue
        print("python -B -m sim.map_campaign --cases",*item["cases"],"--modes",*item["modes"],
              "--seeds",*item["seeds"],"--sf",item["sf"],"--radius",item["radius"],
              "--budget",item["budget"],"--jobs 1 --out raw/"+item["name"])
    print("python -B -m sim.field_report assemble --raw raw --out rebuilt")
    print("python -B -m sim.field_report verify --out rebuilt")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("commands","assemble","verify"))
    cli.add_argument("--out", type=Path, default=STUDY/"results")
    cli.add_argument("--raw", type=Path, default=Path("raw"))
    cli.add_argument("--prefix", default="")
    cli.add_argument("--plan",type=Path,default=STUDY/"campaigns.json")
    args = cli.parse_args()
    if args.action=="verify":
        verify(args.out)
        return
    plan = json.loads(args.plan.read_text(encoding="utf8"))
    if args.action=="commands":
        print_commands(plan)
    else:
        assemble(args.raw,args.prefix,args.out,plan)


if __name__ == "__main__":
    main()
