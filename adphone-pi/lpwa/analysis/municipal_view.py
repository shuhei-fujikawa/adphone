"""架空の移動経路と集計をネット接続不要の1ファイルにする。スマホのGPS情報は使わない。"""
from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

from sim.municipal import BATCHES, DISTRICTS, HUB_ONLY, HUBS, OPTIONS, RESTORE_AT, WORKLOADS, plan
from sim.mobility import radio_for


TITLES = {
    "early100": "100局・7分後に分断解除",
    "rejoin100": "100局・9分後に分断解除",
    "late100": "100局・11分後に分断解除",
    "rejoin225": "225局・分断中の報告と再接続",
    "city_all": "1,000局・984局が16の担当局へ各1通",
    "city_notice": "1,000局・通知を受けても担当局を維持",
    "city_choice": "1,000局・通知の届いた受付を選択",
    "city_all_notice": "984局が報告・通知を受けても担当局を維持",
    "city_all_choice": "984局が報告・通知の届いた受付を選択",
    "city_one": "1,000局・移動する1局へ100通",
    "city_local": "1,000局・移動する16の担当局へ100通",
    "city_burst": "1,000局・16の担当局へ5通ずつ同時送信",
    "dense100": "100局を狭い地域に配置", "dense225": "225局を狭い地域に配置",
    "busy100": "100局が別々の宛先へ頻繁に送信", "burst100": "100局が別々の宛先へ同時送信",
    "cold100": "100局が事前登録なしで開始", "center": "100局・中央の本部へ報告",
    "edge": "100局・端の本部へ報告", "steady": "100局・中央の本部へ頻繁に報告",
    "together": "100局・中央の本部へ同時報告", "mobile_hub": "100局・本部も移動",
    "mobile_busy": "100局・移動する本部へ頻繁に報告", "sparse100": "100局が広い地域に分散",
    "fast100": "100局が通常の3倍の速度で移動", "sf7_area100": "100局が移動・SF7",
    "sf7_steady": "100局・中央の本部へ頻繁に報告・SF7", "hub225": "225局・中央の本部へ報告",
    "long100": "100局が長文を分割送信", "cold_hub": "100局・本部と事前登録なしで通信",
    "hub_book": "100局・本部と各局の間のみ登録", "hub_book225": "225局・本部と各局の間のみ登録",
    "reports": "100局・本部へ40バイトで報告", "probes": "100局・本部へ15バイトで確認",
}


def compact(row):
    return {k: round(v, 4) if isinstance(v, float) else v
            for k, v in row.items() if k not in ("case", "policy")}


def sample(rows):
    def lag(t):
        return round(float(t), 4) if t else None
    return [dict(d=lag(r["arrival_s"]), s=lag(r["signal_s"]),
                 path=list(map(int, r["arrival_path"].split("-"))) if r["arrival_path"] else [],
                 kind=r["arrival_kind"], tx=int(r["network_tx"]), again=int(r["resends"]))
            for r in rows]


def pulse_strings(messages):
    """画面では1通だけ展開する。開始、長さ、局番号と応答ビットを各2バイトで保存。"""
    if messages is None:
        return None
    out = []
    for transmissions in messages:
        data = bytearray()
        for start, end, sender, reply in transmissions:
            if not (0 <= start <= 60000 and 0 <= end-start < 65536
                    and 0 < sender < 32768 and reply in (0, 1)):
                raise ValueError("画面に記録できない送信です")
            data.extend(struct.pack("!HHH", start, end-start, sender | (reply << 15)))
        out.append(base64.b64encode(data).decode("ascii"))
    return out


def load_events(paths, grid):
    result = {}
    for path in paths:
        with path.open(encoding="utf-8") as f:
            for line in f:
                data = json.loads(line)
                name, mode, seed = data["case"], data["policy"], data["seed"]
                key = name, mode, seed
                if name not in grid or mode not in grid[name] or seed != min(grid[name][mode]) or key in result:
                    raise ValueError(f"再生対象の試行が不正 {key}")
                totals, rows = grid[name][mode][seed]
                events = data["events"]
                trial = data.get("trial")
                if not isinstance(trial, dict):
                    raise ValueError(f"再生記録に試行の集計がありません {key}")
                for k in ("extra_receipts", "delayed_receipts", "deferred_searches", "early_searches"):
                    if k in totals:
                        trial.setdefault(k, "0")
                if (data["rows"] != rows or data["plan"] != totals["plan"]
                        or trial != totals
                        or len(events) != len(rows)):
                    raise ValueError(f"再生記録と測定結果が異なります {key}")
                for transmissions, row in zip(events, rows):
                    if len(transmissions) > int(row["network_tx"]):
                        raise ValueError(f"再生の送信数が多すぎます {key}")
                    previous = -1
                    for start, end, sender, replying in transmissions:
                        if not (0 <= start <= 60000 and previous <= start <= end
                                and 1 <= sender <= WORKLOADS[name].nodes and replying in (0, 1)):
                            raise ValueError(f"不正な送信記録 {key}")
                        previous = start
                    if transmissions and (transmissions[0][2] != int(row["src"]) or transmissions[0][3]):
                        raise ValueError(f"最初の送信が違います {key}")
                result[key] = events
    return result


def view(out, grid, summary, distance, paired, events=None, districts=(), windows=(), assignments=(),
         choices=(), stations=(), notices=()):
    model = {}
    for name, methods in grid.items():
        c = WORKLOADS[name]
        seed = min(next(iter(methods.values())))
        site, posts = plan(c, seed)
        tracks = [[[round(t, 3), round(x, 2), round(y, 2)]
                   for t, x, y in site.tracks.get(a, [(0, *site.positions[a])])]
                  for a in range(1, c.nodes+1)]
        desc = [
            f"{c.side:.0f} m 四方", f"SF{radio_for(c).sf}",
            "受付16局を登録・約2分ごとに局通知を中継2回まで" if name in OPTIONS else
            "担当局だけ登録・送信者の約2割が市域全体を移動" if name in DISTRICTS else
            "本部と各局の間のみ登録" if name in HUB_ONLY else "全局を事前登録" if c.prekeyed else "事前登録なし",
            "30秒ごとに5通同時" if name in BATCHES else f"{c.interval}秒に1通", f"本文{c.size} B",
        ]
        first = next(iter(methods.values()))[seed][1]
        view_posts = [dict(t=p.t, src=p.src, dest=int(row["target"]), hops=int(row["start_hops"] or 0))
                      for p, row in zip(posts, first)]
        if name in OPTIONS:
            for p, row in zip(view_posts, first):
                p.update(home=int(row["home"]), hint=int(row["hint"] or 0), age=int(row["hint_age_s"] or 0),
                         via=int(row["hint_hops"] or 0))
        values = {}
        for row in summary:
            if row["case"] != name:
                continue
            m = row["policy"]
            values[m] = dict(all=compact(row), sample=sample(methods[m][seed][1]),
                             assignment=next((compact(z) for z in assignments
                                              if name in ("city_one", "city_local") and z["policy"] == m
                                              and z["movement"] == "all"), None),
                             windows=[compact(z) for z in windows if z["case"] == name and z["policy"] == m],
                             stations=[compact(z) for z in stations if z["case"] == name and z["policy"] == m],
                             pulses=pulse_strings((events or {}).get((name, m, seed))),
                             movement={z["movement"]: compact(z) for z in districts
                                       if z["case"] == name and z["policy"] == m},
                             distance={z["start"]: compact(z) for z in distance
                                       if z["case"] == name and z["policy"] == m},
                             diff={p["reference"]: compact(p) for p in paired
                                   if p["case"] == name and p["policy"] == m})
        options = next((compact(z) for z in choices if z["movement"] == "all" and
                        name in (z["choice_case"], z["fixed_case"])), None)
        notice = next((compact(z) for z in notices if z["movement"] == "all" and
                       name in (z["plain_case"], z["notice_case"])), None)
        model[name] = dict(title=TITLES.get(name, f"{c.nodes:,}局が移動・個別通信"),
                           restoreAt=RESTORE_AT.get(name),
                           reception=options, notice=notice,
                           desc=desc, seed=seed, tracks=tracks, posts=view_posts, side=c.side,
                           hub=c.nodes if name in HUBS else None, values=values)
    raw = json.dumps(model, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    template = Path(__file__).with_name("municipal_view.html").read_text(encoding="utf-8")
    out.write_text(template.replace("/*RESULTS*/{}", raw), encoding="utf-8")
