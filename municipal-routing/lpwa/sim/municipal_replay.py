# -*- coding: utf-8 -*-
"""指定試行をもう一度動かし、DATAとACKの送信時刻だけを保存する。"""
from __future__ import annotations

import argparse
import itertools
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .municipal import MODES, STANDARD, WORKLOADS, trial


def replay(task):
    events = []
    rows, totals = trial(task, events=events)
    return pack_record(task, rows, totals, events)


def pack_record(task, rows, totals, events):
    """再実行と、比較実験と同時に保存する場合で同じ形式を使う。"""
    starts = {r["seq"]: r["sent_s"] for r in rows}
    per_post = [[] for _ in rows]
    for seq, start, end, sender, ack in events:
        t = starts[seq]
        if start-t <= 600:
            # 0.01 秒単位の相対時刻。集計は丸め前のシミュレーターで行う。
            per_post[seq-1].append([round(100*(start-t)), round(100*(end-t)), sender, ack])
    return {"case": task[0], "policy": task[1], "seed": task[2], "plan": totals["plan"],
            "trial": {k: str(v) for k, v in totals.items()},
            "rows": [{k: str(v) for k, v in row.items()} for row in rows], "events": per_post}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cases", nargs="+", choices=WORKLOADS, default=list(STANDARD))
    p.add_argument("--policies", nargs="+", choices=MODES, default=["mobile", "hop7", "municipal"])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--seed", type=int, default=41003)
    p.add_argument("--jobs", type=int, default=2)
    args = p.parse_args()
    if len(args.cases) != len(set(args.cases)) or len(args.policies) != len(set(args.policies)):
        p.error("条件と方式の重複を除いてください")
    if not 0 <= args.seed <= 65535 or args.jobs < 1:
        p.error("seedは0〜65535、jobsは1以上です")
    tasks = list(itertools.product(args.cases, args.policies, [args.seed]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as f, ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for i, result in enumerate(pool.map(replay, tasks), 1):
            f.write(json.dumps(result, separators=(",", ":")) + "\n")
            f.flush()
            print(f"{i}/{len(tasks)} {result['case']} {result['policy']}", flush=True)


if __name__ == "__main__":
    main()
