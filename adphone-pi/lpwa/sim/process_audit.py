"""Cross-check station-specific outcomes from the local process integration test."""
from __future__ import annotations

import json

from .field_data import require

MODES=("steady","change","cut","rejoin","restart")
BATCHES={name:(17,23) for name in MODES}
BATCHES["together"]=(17,23,41)
HEAD=set("seed processes modes warm stop tx directed_frames max_bytes unavailable replayed restarts paths stations".split())
STATION=set("addr desk ready status copies directed cached restored duplicates peak_bytes sent_errors".split())


def read_experiments(raw,prefix):
    out=[]
    for name in BATCHES:
        path=raw/(prefix+"proc_"+name+".jsonl")
        out.extend(json.loads(line) for line in path.read_text(encoding="utf8").splitlines())
    process_tables(out)
    return out


def inspect(x):
    n=x["processes"]
    warm=x["warm"]
    modes=x["modes"]
    sig=(tuple(modes),x["seed"])
    require(set(x)==HEAD and n==len(modes)*4 and warm==120 and x["stop"]==315 and
            10<x["max_bytes"]<=200 and x["tx"]>=x["directed_frames"]==len(x["paths"]) and
            x["unavailable"]<=x["tx"] and x["replayed"]<=x["directed_frames"],"station run header")
    require([z["addr"] for z in x["stations"]]==list(range(1,n+1)), "station roster")
    after={z["addr"]:z for z in x["stations"]}
    resets={z["addr"]:z for z in x["restarts"]}
    require(set(resets)=={i*4+3 for i,mode in enumerate(modes) if mode=="restart"} and
            len(resets)==len(x["restarts"]),"reboot is limited to enrolled desks")
    restarts=[]
    for addr,v in resets.items():
        a,b=v["before"],v["after"]
        require(set(v)=={"addr","before","after","at"} and v["at"]==warm+40 and
                a["addr"]==b["addr"]==addr and not b["cached"] and b["restored"]>0 and
                not b["copies"] and not b["directed"] and not b["duplicates"] and
                b["restored"]==after[addr]["restored"],"ledger restoration with empty map")
        restarts.extend((a,b))
    for row in x["stations"]+restarts:
        addr=row["addr"]
        require(set(row)==STATION and row["ready"] is True and not row["sent_errors"] and
                row["desk"]==((addr-1)//4)*4+3 and 0<=row["peak_bytes"]<=4096 and
                (addr in resets or not row["restored"]) and len(row["copies"])==
                len({tuple(p[1:]) for p in row["copies"]}),"invalid station state")
        for at,source,dest in row["copies"]:
            require(warm<=at<=x["stop"] and source in after and after[source]["desk"]==dest and
                    source!=addr,"unknown copy or altered destination")
        for at,source,hops in row["directed"]:
            require(warm<=at<=x["stop"] and source in after and after[source]["desk"]==addr and
                    1<=hops<=8,"invalid directed arrival")
    require(sum(r["duplicates"] for r in x["stations"]+restarts)==x["replayed"],
            "replay was not discarded once")
    for at,src,dst,label in x["paths"]:
        require(warm<=at<=x["stop"] and src in after and dst in after and src!=dst and
                label in ("report","receipt"),"invalid station hop")
    rows=[]
    for i,mode in enumerate(modes):
        own=i*4+1
        desk=own+2
        operator=after[own]
        resets_at=resets.get(desk)
        initial=resets_at["before"] if resets_at else after[desk]
        displayed=[t-warm for t,s,d in initial["copies"] if s==own and d==desk]
        arrived=[t-warm for t,s,_ in initial["directed"] if s==own]
        received=[t-warm for t,v in operator["status"] if v=="received"]
        expired=[t-warm for t,v in operator["status"] if v=="expired"]
        sent=[t-warm for t,v in operator["status"] if v=="sent"]
        require(operator["status"][0]==[warm,"queued"] and 1<=len(sent)<=3 and
                len(received)+len(expired)==1 and (not received or
                (arrived and max(0,min(arrived))<received[0]<180)) and
                (not expired or expired[0]>=180),"invalid origin receipt or status")
        require(mode!="cut" or not (received or arrived or displayed),"delivery across permanent cut")
        regained=restored=""
        if resets_at:
            restored=resets_at["after"]["restored"]
            refreshed=[t-resets_at["at"] for t,s,d in after[desk]["copies"] if s==own and d==desk]
            regained=refreshed[0] if refreshed and displayed else ""
        rows.append(dict(seed=x["seed"],processes=n,scenario=mode,source=own,desk=desk,
                         attempts=len(sent),display_s=min(displayed,default=""),
                         directed_s=min(arrived,default=""),receipt_s=min(received,default=""),
                         expired_s=min(expired,default=""),restored_charges=restored,regained_s=regained))
    totals={k:x[k] for k in ("seed","processes","tx","directed_frames","max_bytes","unavailable","replayed")}
    return sig,dict(scenario="together" if n>4 else modes[0],**totals),rows


def process_tables(runs):
    expected={(MODES if name=="together" else (name,),seed)
              for name,seeds in BATCHES.items() for seed in seeds}
    collected=[]
    rows=[]
    for x in runs:
        sig,overview,details=inspect(x)
        require(sig in expected,"unexpected or duplicate process experiment")
        expected.remove(sig)
        collected.append(overview)
        rows.extend(details)
    require(not expected,"missing process experiment")
    return collected,rows
