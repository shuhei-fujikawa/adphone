"""Validate the sustained-run denominators and report independent radio windows."""
from __future__ import annotations

from .field_data import group, require

SCHEDULE=("direct","first","second","rush")
MODES=("continuous","quiet","dispatch","durable")
SEEDS=(17,23,41)
COLUMNS="""mode seed hour phase posts desk120 desk180 directed180 ack180 expired restarts restored
denials max_bytes admit_tx admit_bytes admit_us admit_over admit60_s admit60_b admit3600_s
desk_admit60_s desk_admit60_b desk_admit3600_s start_tx start_bytes start_us start_over
start60_s start60_b start3600_s desk_start60_s desk_start60_b desk_start3600_s
peers pending records forwarded replay""".split()
SUMS="""posts desk120 desk180 directed180 ack180 expired restarts restored denials
admit_tx admit_bytes admit_us admit_over start_tx start_bytes start_us start_over""".split()
PEAKS=[k for k in COLUMNS[4:] if k not in SUMS]


def check_day(trial):
    trial=sorted(trial,key=lambda row:row["hour"])
    mode=trial[0]["mode"]
    require(mode in MODES and [r["hour"] for r in trial]==list(range(26)),"missing hour")
    for i,r in enumerate(trial):
        phase="warm" if i==0 else "drain" if i==25 else SCHEDULE[(i-1)//6]
        count=0 if phase in ("warm","drain") else 300 if phase=="rush" else 150
        reset=(i in (4,10,16,22) and mode!="continuous")
        require(r["phase"]==phase and r["posts"]==count and r["restarts"]==int(reset)
                and (r["restored"]>0)==(reset and mode=="durable"),"day schedule")
        require(r["desk120"]<=r["desk180"]<=count and r["ack180"]<=r["directed180"]<=r["desk180"]
                and r["ack180"]+r["expired"]==count,"day arrivals or receipts")
        require(r["max_bytes"]<=200 and r["peers"]<=7 and r["pending"]<=12 and r["records"]<=128 and
                max(r["forwarded"],r["replay"])<=1024,"day capacity")
        for k in ("admit","start"):
            require(r[k+"_over"]<=r[k+"_tx"] and r[k+"_bytes"]<=r[k+"_tx"]*200 and
                    r[k+"60_s"]<=r[k+"3600_s"] and
                    all(r["desk_"+k+s]<=r[k+s] for s in ("60_s","60_b","3600_s")),"window maxima")
            over=(r[k+"60_s"]>6 or r[k+"60_b"]>4096 or r[k+"3600_s"]>180)
            require(over==bool(r[k+"_over"]),"inconsistent independent window measurement")
    require(sum(r["start_tx"] for r in trial)<=sum(r["admit_tx"] for r in trial),"unadmitted transmission")


def daily_summary(rows):
    checks=group(rows,["mode","seed"])
    require(set(checks)=={(m,s) for m in MODES for s in SEEDS},"wrong sustained trials")
    for trial in checks.values():
        check_day(trial)
    result=[]
    for m in MODES:
        for phase in ("day",*SCHEDULE):
            part=[r for r in rows if r["mode"]==m and (phase=="day" or r["phase"]==phase)]
            result.append(dict(mode=m,phase=phase,trials=len(SEEDS),
                               **{k:sum(r[k] for r in part) for k in SUMS},
                               **{k:max(r[k] for r in part) for k in PEAKS}))
    return result
