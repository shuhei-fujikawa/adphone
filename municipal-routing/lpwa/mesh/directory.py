# -*- coding: utf-8 -*-
"""BLE 局一覧の転送。無線のパケットや中継には使わない。"""
from __future__ import annotations

import json
from collections.abc import Iterator

from . import bleproto as B

PAGE_SIZE = 40
MAX_ROWS = 1024
MAX_BATCH = 32
MAX_PAYLOAD = B.MAX_CHUNKS * B.CHUNK_DATA - B.FRAME_HEADER
COLUMNS = ("addr", "name", "role", "hops", "heard_sec", "seen_sec", "direct_sec", "t_ok", "known")


def _json(data) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _rank(row: dict, stations: dict[int, int]) -> tuple:
    # 自局で設定した連絡先を先に、その後は直近の直接受信・他の受信・記録なしの順。
    direct = row["direct_sec"]
    seen = row["seen_sec"]
    return (stations.get(row["addr"], len(stations)),
            direct is None or direct > 120, seen if seen is not None else float("inf"), row["addr"])


def node_frames(addr: int, nodes: list[dict], stations: tuple[int, ...],
                request: int = 0, *, batch: tuple[int, ...] = (),
                hint: tuple[int, int, int] | None = None) -> Iterator[B.Frame]:
    """同じ時点の情報を返す。旧アプリに複数の NODES を送ると末尾で上書きされる。"""
    if not request:
        plain = _json(nodes)
        if len(plain) <= MAX_PAYLOAD:
            yield B.Frame(B.KIND_NODES, src=addr, payload=plain)
            return

    order = {a: i for i, a in enumerate(stations)}
    ranked = sorted(nodes, key=lambda r: _rank(r, order))
    if not request:
        # 旧アプリでは完全な行だけを1フレームに収める。文字数ではなくUTF-8バイト数で数える。
        rows = []
        used = 2
        for node in ranked:
            row = _json(node)
            if used + len(row) + bool(rows) > MAX_PAYLOAD:
                break
            used += len(row) + bool(rows)
            rows.append(row)
        yield B.Frame(B.KIND_NODES, src=addr, payload=b"[" + b",".join(rows) + b"]")
        return

    # 受信通知が長時間ほかの端末を塞がないよう1回の更新に上限を設ける。
    # 局名は通常16バイト以内。既存のローカル登録も表示だけに長さ制限をかける。
    selected = ranked[:MAX_ROWS]
    pages = max(1, (len(selected) + PAGE_SIZE - 1) // PAGE_SIZE)
    for index in range(pages):
        entries = []
        for row in selected[index * PAGE_SIZE:(index + 1) * PAGE_SIZE]:
            entry = [row[c] for c in COLUMNS]
            entry[1] = entry[1][:16]
            if entry[2] is not None:
                entry[2] = entry[2][:16]
            entries.append(entry)
        data = {"v": 1, "i": index, "pages": pages, "total": len(nodes), "rows": entries}
        if index == 0 and hint and hint[0] in stations:
            data["signal"] = hint
        if len(batch) > 1:
            data["ids"] = batch  # 同じ局のBLE通知を共有。各スマホは自分の要求番号を照合する。
        yield B.Frame(B.KIND_NODE_PAGE, msg_id=request, src=addr, payload=_json(data))
