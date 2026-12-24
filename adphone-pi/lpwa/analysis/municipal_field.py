"""市街地の実機試験で局ごとに残したJSONLを、送信箱の個別投稿単位で集計する。"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
import math
from pathlib import Path

from mesh.packet import BROADCAST_ADDR
from .field_routing import save
from .mobile_field import judge, read_node, received, submitted


@dataclass
class Node:
    start: float
    end: float
    stop: float
    skew: float
    sent: tuple
    inbox: dict


def collect(folder, expected=None):
    """大きな受信ログは1局ずつ読み、照合に使う受信箱・送信箱と観察時間だけを残す。"""
    nodes, run = {}, None
    for path in sorted(folder.glob("*.jsonl")):
        stem = path.stem
        if not stem.isascii() or not stem.isdecimal():
            continue
        addr = int(stem)
        if (not 1 <= addr < BROADCAST_ADDR or str(addr) != stem or
                expected is not None and addr not in expected):
            raise ValueError(f"対象外または重複する局番号です {stem}")
        events = read_node(folder, addr)
        if not events[0].get("run_id") or run is not None and events[0]["run_id"] != run:
            raise ValueError(f"試行番号が違います　局 {addr}")
        run = events[0]["run_id"]
        offsets = [e["t_wall"] - e["t_mono"] for e in events]
        nodes[addr] = Node(events[0]["t_wall"], events[-1]["t_wall"], events[-1]["t_mono"],
                           max(offsets) - min(offsets), submitted(events), received(events))
        del events
    if not nodes:
        raise ValueError("局番号.jsonl がありません")
    return nodes


def messages(nodes, clock_error_ms=None):
    if clock_error_ms is not None and not 0 <= clock_error_ms < math.inf:
        raise ValueError("時計誤差の上限は0以上の有限値にしてください")
    bound = clock_error_ms / 1000 if clock_error_ms is not None else None
    for src, sender in sorted(nodes.items()):
        posts, ids, signals = sender.sent
        for key, post in posts.items():
            dest = post["dest"]
            if not 1 <= dest < BROADCAST_ADDR or src == dest:
                raise ValueError(f"送信局 {src} の宛先が不正です")
            receiver = nodes.get(dest)
            stop = sender.stop - post["t_mono"]
            ack = signals.get(key)
            row = dict(src=src, target=dest, row_id=key, mesh_ids=len(ids[key]),
                       inbox="", extra_inbox="", dedup_drops="", arrival_s="", arrival_path="",
                       signal_s=round(ack, 7) if ack is not None else "", d60="", d600="",
                       s60=judge(ack, 60, 0, 0, stop), s600=judge(ack, 600, 0, 0, stop), issue="")
            if receiver is None:
                row["issue"] = "no_receiver_log"
                yield row
                continue
            items = [item for mid in ids[key] for item in receiver.inbox.get((src, mid), ())
                     if item[0]["dest"] == dest]
            saved = sorted((x for x in items if not x[0]["duplicate"]), key=lambda x: x[0]["seq"])
            row.update(inbox=int(bool(saved)), extra_inbox=max(0, len(saved)-1),
                       dedup_drops=len(items)-len(saved), arrival_path=saved[0][1] if saved else "")
            lag = saved[0][0]["t_wall"] - post["t_wall"] if saved else None
            if not saved and (ack is not None or items):
                # ACKまたは重複の記録だけで受信箱の時刻を補完しない。
                row["issue"] = "inbox_not_observed"
            elif bound is None:
                row["issue"] = "no_clock_bound"
            elif max(sender.skew, receiver.skew) > bound + 1e-6:
                row["issue"] = "clock_changed"
            elif lag is not None and (lag < -bound or ack is not None and lag > ack + bound + 1e-6):
                row["issue"] = "clock_order"
            else:
                start = receiver.start - post["t_wall"]
                end = min(receiver.end - post["t_wall"], stop + bound)
                if lag is not None and lag >= 0:
                    row["arrival_s"] = round(lag, 7)
                for deadline in (60, 600):
                    row["d"+str(deadline)] = judge(lag, deadline, bound, start, end)
                if "" in (row["d60"], row["d600"]):
                    row["issue"] = "clock_or_window"
            yield row


def count(group, rows):
    data = dict(station=group, posts=len(rows))
    for k in ("d60", "s60", "d600", "s600"):
        values = [r[k] for r in rows]
        data.update({k: values.count(1), k+"_miss": values.count(0), k+"_unknown": values.count("")})
    data["duplicates"] = sum(r["extra_inbox"] or 0 for r in rows)
    return data


def evaluate(folder, out, clock_error_ms=None, expected=None):
    nodes = collect(folder, expected)
    rows = list(messages(nodes, clock_error_ms))
    if not rows:
        raise ValueError("個別の送信記録がありません")
    by_target = defaultdict(list)
    for r in rows:
        by_target[r["target"]].append(r)
    summary = [count("all", rows)] + [count(a, group) for a, group in sorted(by_target.items())]
    roster = sorted(set(expected or ()) | set(nodes) | set(by_target))
    coverage = [dict(station=a, log=int(a in nodes),
                     posts=len(nodes[a].sent[0]) if a in nodes else "",
                     targeted=len(by_target.get(a, []))) for a in roster]
    out.mkdir(parents=True, exist_ok=False)
    save(out / "contacts.csv", rows)
    save(out / "stations.csv", summary)
    save(out / "coverage.csv", coverage)
    return rows, summary, coverage


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--clock-error-ms", type=float, help="同期した局間の時計差の上限。省略時は到達時刻を保留")
    p.add_argument("--expect", type=int, nargs=2, metavar=("FIRST", "LAST"), help="試験局番号の範囲")
    args = p.parse_args()
    if args.expect and not 1 <= args.expect[0] <= args.expect[1] < BROADCAST_ADDR:
        p.error("局番号の範囲が不正です")
    expected = range(args.expect[0], args.expect[1]+1) if args.expect else None
    _, summary, logs = evaluate(args.folder, args.out, args.clock_error_ms, expected)
    total = summary[0]
    lost = sum(1 for r in logs if not r["log"])
    print(f"記録できた個別投稿 {total['posts']} 通　ログのない局 {lost} 局")
    for label, key in (("宛先に到達", "d"), ("送信者が受領を確認", "s")):
        for deadline in ("60", "600"):
            k = key + deadline
            print(f"{deadline}秒以内に{label}　{total[k]} 通　時間超過・未確認 {total[k+'_miss']} 通　判定保留 {total[k+'_unknown']} 通")


if __name__ == "__main__":
    main()
