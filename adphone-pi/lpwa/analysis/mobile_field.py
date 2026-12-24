# -*- coding: utf-8 -*-
"""送信元と観測先の実験ログから、送信箱の 1 投稿ごとに到達と経路を照合する。"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

from mesh import bleproto as B, packet as P


def read_node(folder, node):
    """一度の起動で記録した連続ログを使う。再起動、混在、欠落行は黙って集計しない。"""
    events = []
    with (folder / f"{node}.jsonl").open(encoding="utf-8-sig") as f:
        for i, line in enumerate(f):
            r = json.loads(line)
            if (r["v"] != 1 or r["node"] != node or r["seq"] != i or (i == 0) != (r["event"] == "header")
                    or not all(math.isfinite(r[k]) for k in ("t_wall", "t_mono"))
                    or (i and (r["run_id"] != events[0]["run_id"] or r["t_mono"] < events[-1]["t_mono"]))):
                raise ValueError(f"局 {node} の {i + 1} 行目で版・局・試行・連番・時刻を確認してください")
            events.append(r)
    if len(events) < 2 or events[1]["event"] != "run_start":
        raise ValueError(f"局 {node} の記録がありません")
    if not any(e["event"] == "outbox" and e["op"] == "recover" for e in events):
        raise ValueError(f"局 {node} の送受信箱の開始記録がありません")
    return events


def received(events, src=None):
    """受信箱に記録された時刻が基準。配送を完了した受信フレームだけを経路に使う。"""
    packets = defaultdict(list)
    last_rx = None
    delivery = None
    for e in events:
        kind = e["event"]
        if kind == "rx":
            last_rx = e if not e.get("dropped") else None
        elif kind == "deliver":
            delivery = None
            if (last_rx and (src is None or e["src"] == src) and last_rx["type"] in (P.TYPE_DATA, P.TYPE_GROUP_DATA)
                    and all(last_rx[k] == e[k] for k in ("src", "dest", "msg_id"))):
                delivery = last_rx
        elif kind == "outbox" and e["op"] == "inbox" and (src is None or e["src"] == src):
            path, how = "", "deferred"
            if (delivery and delivery["src"] == e["src"] and delivery["msg_id"] == e["mesh_msg_id"]
                    and delivery["dest"] == e["dest"]):
                hops = delivery["hops_taken"]
                path = "-".join(map(str, (e["src"], *delivery["path"][:hops], e["node"])))
                carry = (delivery["type"] == P.TYPE_GROUP_DATA and hops > 0
                         and delivery["attempt"] == P.GROUP_CARRIED and not delivery["direct"])
                how = "carry" if carry else "direct" if delivery["direct"] else "flood"
            key = e["mesh_msg_id"] if src is not None else (e["src"], e["mesh_msg_id"])
            packets[key].append((e, path, how))
            delivery = None
    return packets


def judge(lag, deadline, error, start, end):
    """時計の不確かさ・記録区間が結論に影響する場合は空欄にする。"""
    if error is None or (lag is not None and lag < -error):
        return ""
    if lag is not None and lag + error <= deadline:
        return 1
    if start > -error or end < deadline + error or (lag is not None and lag - error <= deadline):
        return ""
    return 0


def compare(folder, src, target, *, offset_ms=0.0, error_ms=None):
    """offset_ms は観測先の時計が送信元より進んだ分。error_ms は補正後の局間の最大誤差。"""
    if src == target or not all(1 <= a < P.BROADCAST_ADDR for a in (src, target)):
        raise ValueError("送信元と観測先には異なる局番号を指定してください")
    if not math.isfinite(offset_ms) or (error_ms is not None and not 0 <= error_ms < math.inf):
        raise ValueError("時計差と誤差の値を確認してください")
    sender, receiver = (read_node(folder, a) for a in (src, target))
    if sender[0]["run_id"] != receiver[0]["run_id"]:
        raise ValueError("送信元と観測先の試行が異なります")
    offset = offset_ms / 1000
    error = error_ms / 1000 if error_ms is not None else None
    if error is not None:
        for events in (sender, receiver):
            offsets = [e["t_wall"] - e["t_mono"] for e in events]
            if max(offsets) - min(offsets) > error + 1e-6:
                error = None  # 時計の補正等で申告範囲を超えた。経路は残し、秒数による判定を保留
                break
    posts, mids, signals = submitted(sender, target)
    if not posts:
        raise ValueError("指定先への個別あて・全体あてがありません")
    return pair_rows(sender, receiver, src, target, offset, error, posts, mids, signals)


def submitted(sender, target=None):
    """指定先と全体あてを抽出。指定先のない市街地集計では個別通信だけを返す。"""
    posts, mids, signals, owners = {}, defaultdict(list), {}, {}
    for e in sender:
        if e["event"] != "outbox" or e["op"] not in ("add", "update"):
            continue
        key = e["row_id"]
        if e["op"] == "add":
            if (target is None and e["dest"] == P.BROADCAST_ADDR or
                    target is not None and e["dest"] not in (target, P.BROADCAST_ADDR)):
                continue
            # シミュレーションの助走は除外。通常のスマホの本文を実験 ID として扱わない。
            if sender[0].get("program") == "sim" and e.get("exp_id") and e["exp_id"][2] == 0:
                continue
            if key in posts:
                raise ValueError("送信箱の行番号が重複しています")
            posts[key] = e
        elif e["op"] == "update" and key in posts:
            mid = e.get("mesh_msg_id")
            if mid is not None and mid not in mids[key]:
                if owners.setdefault(mid, key) != key:
                    raise ValueError("同じ通信 ID が別の投稿に使われています")
                mids[key].append(mid)
            expected = B.ST_RELAYED if posts[key]["dest"] == P.BROADCAST_ADDR else B.ST_DELIVERED
            if e.get("state") == expected:
                signals.setdefault(key, e["t_mono"] - posts[key]["t_mono"])
    return posts, mids, signals


def pair_rows(sender, receiver, src, target, offset, error, posts, mids, signals):
    boxes = received(receiver, src)
    rows = []
    for key, post in posts.items():
        items = [item for mid in mids[key] for item in boxes[mid] if item[0]["dest"] == post["dest"]]
        saved = sorted((item for item in items if not item[0]["duplicate"]), key=lambda r: r[0]["seq"])
        t = post["t_wall"] + offset
        lag = saved[0][0]["t_wall"] - t if saved else None
        start = receiver[0]["t_wall"] - t
        # 送信側の記録も必要。後から別の通信 ID で送り直した場合に対応できる範囲だけ判定。
        end = min(receiver[-1]["t_wall"] - t, sender[-1]["t_mono"] - post["t_mono"] + (error or 0))
        signal = signals.get(key)
        rows.append(dict(src=src, target=target, row_id=key, sent_wall=post["t_wall"],
                         mode="group" if post["dest"] == P.BROADCAST_ADDR else "unicast",
                         body_bytes=post["len"], mesh_ids=len(mids[key]),
                         inbox=int(bool(saved)), extra_inbox=max(0, len(saved) - 1),
                         dedup_drops=len(items) - len(saved),
                         arrival_s=round(lag, 7) if lag is not None and error is not None and lag >= 0 else "",
                         arrival_path=saved[0][1] if saved else "", arrival_kind=saved[0][2] if saved else "",
                         signal_s=round(signal, 7) if signal is not None else "",
                         **{f"d{n}": judge(lag, n, error, start, end) for n in (15, 60, 600)}))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="局番号.jsonl を集めた同じ試行のフォルダ")
    parser.add_argument("--source", required=True, type=int)
    parser.add_argument("--target", required=True, type=int)
    parser.add_argument("--offset-ms", type=float, default=0, help="観測先の時計が進んでいる分")
    parser.add_argument("--clock-error-ms", type=float, help="補正後の局間の最大誤差。省略時は時間判定なし")
    parser.add_argument("--out", type=Path, required=True, help="新しい CSV ファイル名")
    args = parser.parse_args()
    rows = compare(args.folder, args.source, args.target, offset_ms=args.offset_ms, error_ms=args.clock_error_ms)
    with args.out.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    for n in (15, 60, 600):
        values = [r[f"d{n}"] for r in rows]
        print(f"{n} 秒以内 {values.count(1)} / {len(values)} 通、時間超過・未達 {values.count(0)}、"
              f"判定保留 {values.count('')}")


if __name__ == "__main__":
    main()
