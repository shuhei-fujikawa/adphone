# -*- coding: utf-8 -*-
"""市街地の比較を実行し、生データ・集計・先頭試行の再生画面をまとめて作る。"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import logging
from pathlib import Path

from .municipal import STANDARD, main as simulate
from analysis.municipal import analyze


@dataclass(frozen=True)
class Run:
    label: str
    cases: str
    modes: str
    start: int
    count: int


GROUPS = {
    "smoke": (Run("sample", "area9 area25", "mobile municipal", 41003, 2),),
    "standard": (
        Run("baseline", " ".join(STANDARD), "mobile hop7 municipal receipt7", 41003, 24),
        Run("return", "area100 area225 edge steady busy100 together", "return7 adaptive7", 41003, 24),
    ),
    "moving": (
        Run("moving", "mobile_hub mobile_busy hub_book hub_book225 reports probes cold_hub sparse100 fast100 sf7_area100 sf7_steady long100 hub225", "mobile municipal", 46009, 8),
        Run("desk", "mobile_hub mobile_busy hub_book hub_book225 cold_hub", "desk7", 46009, 8),
        Run("delayed", "mobile_hub mobile_busy hub_book225 sparse100 fast100 reports long100", "retry7", 46009, 8),
    ),
    "large": (Run("large", "area400 area1000",
                  "mobile municipal municipal10 wide16 wide20 return20 adaptive20", 51005, 8),),
    "districts": (Run("districts", "city_local city_one city_burst", "mobile municipal", 55001, 8),),
    "choices": (Run("choices", "city_notice city_choice", "district7", 55001, 8),),
    "recovery": (Run("recovery", "rejoin100 rejoin225 early100 late100",
                     "mobile municipal desk7 retry7 retrydesk7", 58001, 8),),
    "load": (Run("load", "city_all", "municipal3 municipal mobile return7 adaptive7", 60001, 4),),
    "load_choices": (Run("crowd", "city_all_notice city_all_choice", "district7", 60001, 4),),
}
FULL = tuple(g for g in GROUPS if g != "smoke")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True, help="新しい出力ディレクトリ")
    p.add_argument("--profile", choices=[*GROUPS, "full"], default="smoke")
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--previous", type=Path, help="従来の比較ディレクトリ。standard と full で照合可能")
    p.add_argument("--reference-radio", action="store_true", help="受信候補の絞り込みを無効化")
    args = p.parse_args(argv)
    names = FULL if args.profile == "full" else (args.profile,)
    if args.jobs < 1:
        p.error("jobsは1以上です")
    if args.previous is not None and ("standard" not in names or not args.previous.is_dir()):
        p.error("previous には既存の比較ディレクトリと standard または full が必要です")
    if args.out.exists():
        p.error("新しい出力先を指定してください")
    args.out.mkdir(parents=True)
    folders = []
    for name in names:
        for run in GROUPS[name]:
            raw = args.out / "results" / run.label
            print(f"開始 {run.label}　{run.count} 試行ずつ", flush=True)
            simulate(["--cases", *run.cases.split(), "--policies", *run.modes.split(),
                      "--start", str(run.start), "--seeds", str(run.count),
                      "--jobs", str(args.jobs), "--out", str(raw), "--record-first",
                      *(["--reference-radio"] if args.reference_radio else [])])
            folders.append(raw)
    report = args.out / "report"
    analyze(folders, report, args.previous, [folder / "events.jsonl" for folder in folders])
    print(report / "index.html")


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    main()
