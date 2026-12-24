# -*- coding: utf-8 -*-
"""
mesh/config.py  ―  setting.ini から v2 ルーターを組み立てる

setting.ini [E220-900JP] で使うキー:
    own_address           自ノードのアドレス（必須）
    hop_limit             中継回数の上限（既定 3 = 最大 4 ホップ）
    role                  CLIENT / ROUTER / CLIENT_MUTE（既定 CLIENT）
    node_name             ANNOUNCE で名乗る名前（UTF-8 で 16 バイトまで）
    announce_interval_sec 定期 ANNOUNCE の間隔（既定 900）
    group_key_hex         グループ鍵（64 桁 hex）。空ならブロードキャストを送れない
    group_key_id          グループ鍵の世代（0〜255）
    sf / bw               E220 の拡散率 / 帯域（kHz）。中継の待ち時間の計算に使う
    routing               routed（既定。ACK・経路学習・DIRECT。Phase 4）/ flood（管理型フラッディングのみ。Phase 3）
    airtime_budget_sec    1 時間あたりの送信時間の上限（秒, 既定 360 は仮の値）。80% を超えたら中継を控える
    airtime_cap_mode      legacy（既定。上の「中継を控える」だけ。routing=flood では上限なし）/
                          priority（すべての送信に上限をかけ、ACK を最後まで残す。mesh/airtime_cap.py）
    state_dir             鍵ファイルと NodeDB の置き場所（既定: setting.ini と同じ場所の state/）
    msg_dedup             on にすると、送り直しでも同じメッセージと分かる ID を付けて送る（既定 off。
                          受け取る側は設定によらず ID を見て重複を捨てる。全ノードを更新してから on にする。
                          docs/research/routing_revision_proposals.md R2）
    resend_on_recovery    on にすると、再送待ちの宛先の電波を聞いたら送り直しを前倒しする（既定 off。同 R1）
    relay_slotting        全体あての中継と再送の時刻をずらす（実験用、既定 off）
    fixed_relay_slot      互いに聞こえない固定中継局の枠番号（0〜2、空欄で自動）
    route_feedback        個別あての ACK で実際に通った区間の品質を学ぶ（routed 用、既定 off）
    retry_offset_sec      自局の初回再送を遅らせる秒数（routed 用、0〜30、既定 0）
    relay_recovery        最後の ACK の経路上にある中継局の復帰でも送信箱を前倒し（既定 off）
    mobile_routing        持ち歩き用。off / on（古く弱い区間を回避）/ paced（混雑時に中継量も制御）/ municipal（市街地試験）
    contact_stations      事前に確認した連絡先の局番号。10進数で最大16局、カンマ区切り
    station_area_hops     スマホが確認して送る局の観測区画の中継回数。0〜2、既定1、hop_limit以下
    extended_unicast      municipal で11〜20回の個別中継を試す閉じた試験網のみ on
    return_receipts       municipal の全局対応試験で往路を聞いた局が受領通知を中継（既定 off）
adaptive_receipts     municipal で受領通知の回数と時刻を変える比較試験（既定 off）
    station_announce_hops 周期通知の中継上限。0で共通設定を使用、受付では1〜10回を指定可能
    station_announce_sec  担当局だけ定期局通知を中継可能にする。0で無効、試験値は120秒
    delayed_retries       municipal の短い個別通信で再探索を数分に分散する（既定 off）
    group_carry           一時保管。off / on（局通知で接触を検出）/ checkin（全体短文でも検出）

アプリから変えた設定（いまは hop_limit だけ）は state_dir/overrides.json に残し、起動時に
apply_overrides() で setting.ini の値より優先する。setting.ini の値に戻すとファイルから消える。
"""
from __future__ import annotations

import configparser
import json
import logging
import os
from dataclasses import dataclass
from typing import Callable

from . import packet as P
from .airtime_cap import CAP_MODES
from .identity import ROLES, Identity, load_group_key
from .nodedb import NodeDB
from .reliable import ReliableRouter
from .router import ManagedFloodRouter

log = logging.getLogger("mesh.config")

ROUTING = ("routed", "flood", "map")

SECTION = "E220-900JP"

OVERRIDES_FILE = "overrides.json"


@dataclass
class MeshConfig:
    address: int
    hop_limit: int = 3
    role: str = "CLIENT"
    node_name: str = ""
    announce_interval: float = 900.0
    group_key: bytes | None = None
    group_key_id: int = 0
    sf: int = 7
    bw_hz: int = 125_000
    state_dir: str = "state"
    routing: str = "routed"
    airtime_budget: float = 360.0
    airtime_cap_mode: str = "legacy"
    msg_dedup: bool = False
    resend_on_recovery: bool = False
    outbox_spacing_sec: float = 0.
    relay_slotting: bool = False
    fixed_relay_slot: int | None = None
    route_feedback: bool = False
    retry_offset_sec: float = 0.0
    relay_recovery: bool = False
    mobile_routing: bool = False
    mobile_pacing: bool = False
    group_carry: bool = False
    carry_checkin: bool = False
    contact_stations: tuple[int, ...] = ()
    municipal_routing: bool = False
    extended_unicast: bool = False
    return_receipts: bool = False
    adaptive_receipts: bool = False
    station_announce_sec: float = 0.0
    station_announce_hops: int = 0
    delayed_retries: bool = False
    station_area_hops: int = 1
    map_roster: str = ""
    map_digest: str = ""
    map_listen: bool = False
    map_interval: float = 240.
    map_paths: str = "standard"
    map_quick_fetch: bool = False
    map_economy: bool = False
    map_dense: bool = False
    map_invited: bool = False
    map_priority: bool = False
    map_bytes: int = 4096
    map_service: str = "standard"
    map_accounting: str = "volatile"
    map_offer_signal: bool = False

    @property
    def mobile_mode(self) -> str:
        if self.municipal_routing:
            return "municipal"
        return "paced" if self.mobile_pacing else "on" if self.mobile_routing else "off"

    @property
    def carry_mode(self) -> str:
        return "checkin" if self.carry_checkin else "on" if self.group_carry else "off"

    @property
    def identity_path(self) -> str:
        return os.path.join(self.state_dir, "identity.key")

    @property
    def nodedb_path(self) -> str:
        return os.path.join(self.state_dir, "nodedb.json")


_TRUE = ("1", "true", "on", "yes")
_FALSE = ("", "0", "false", "off", "no")


def _option(value: str) -> str:
    """行末のコメントを無視する（lpwa.sh と同じ書き方を許すため）。"""
    return value.split("#", 1)[0].split(";", 1)[0].strip().lower()


def _flag(value: str, key: str) -> bool:
    v = _option(value)
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    raise ValueError("{} は on / off のどちらか（現在 {}）".format(key, value))


def _stations(value: str, own: int) -> tuple[int, ...]:
    raw = _option(value)
    if not raw:
        return ()
    fields = [s.strip() for s in raw.split(",")]
    if len(fields) > 16 or any(len(s) > 5 or not s.isascii() or not s.isdecimal() for s in fields):
        raise ValueError("contact_stations はカンマ区切りで10進の局番号を最大16件指定してください")
    result = tuple(int(s) for s in fields)
    if (any(not 1 <= n < P.BROADCAST_ADDR for n in result) or own in result
            or len(set(result)) != len(result)):
        raise ValueError("contact_stations は重複・自局を除く1〜65534の局番号です")
    return result


def load_mesh_config(cfg: configparser.ConfigParser, config_path: str) -> MeshConfig:
    g = lambda key, default: cfg.get(SECTION, key, fallback=default)  # noqa: E731
    role = g("role", "CLIENT").strip().upper()
    if role not in ROLES:
        raise ValueError("role は {} のいずれか（現在 {}）".format("/".join(ROLES), role))
    routing = g("routing", "routed").strip().lower()
    if routing not in ROUTING:
        raise ValueError("routing は {} のいずれか（現在 {}）".format("/".join(ROUTING), routing))
    cap_mode = g("airtime_cap_mode", "legacy").strip().lower()
    if cap_mode not in CAP_MODES:
        raise ValueError("airtime_cap_mode は {} のいずれか（現在 {}）".format("/".join(CAP_MODES), cap_mode))
    gk = load_group_key(g("group_key_hex", ""), int(g("group_key_id", "0")))
    state_dir = g("state_dir", "").strip() or os.path.join(
        os.path.dirname(os.path.abspath(config_path)), "state")
    offset = float(g("retry_offset_sec", "0"))
    if not 0 <= offset <= 30:
        raise ValueError("retry_offset_sec は 0〜30 秒")
    slot = g("fixed_relay_slot", "").strip()
    slotting = _flag(g("relay_slotting", "off"), "relay_slotting")
    feedback = _flag(g("route_feedback", "off"), "route_feedback")
    mobile_mode = _option(g("mobile_routing", "off"))
    if mobile_mode not in _TRUE + _FALSE + ("paced", "municipal"):
        raise ValueError("mobile_routing は off / on / paced / municipal から選んでください")
    paced, municipal = mobile_mode == "paced", mobile_mode == "municipal"
    if (paced or municipal) and role != "CLIENT":
        raise ValueError(f"mobile_routing={mobile_mode} には role=CLIENT が必要です")
    if municipal and cap_mode != "priority":
        raise ValueError("mobile_routing=municipal には airtime_cap_mode=priority が必要です")
    extended = _flag(g("extended_unicast", "off"), "extended_unicast")
    if extended and not municipal:
        raise ValueError("extended_unicast には mobile_routing=municipal が必要です")
    returning = _flag(g("return_receipts", "off"), "return_receipts")
    if returning and not municipal:
        raise ValueError("return_receipts には mobile_routing=municipal が必要です")
    receipts = _flag(g("adaptive_receipts", "off"), "adaptive_receipts")
    if receipts and not municipal:
        raise ValueError("adaptive_receipts には mobile_routing=municipal が必要です")
    station_sec = float(g("station_announce_sec", "0"))
    station_hops = int(g("station_announce_hops", "0"))
    if station_hops and not (station_sec and 1 <= station_hops <= P.MAX_HOP_LIMIT):
        raise ValueError("station_announce_hops は0、または窓口通知を有効にした受付だけ1〜10")
    delayed = _flag(g("delayed_retries", "off"), "delayed_retries")
    if delayed and not municipal:
        raise ValueError("delayed_retries には mobile_routing=municipal が必要です")
    if station_sec and (not municipal or not 60 <= station_sec <= 3600):
        raise ValueError("station_announce_sec は 0 または municipal の担当局のみ60〜3600秒")
    mobile = paced or municipal or mobile_mode in _TRUE
    carry_mode = _option(g("group_carry", "off"))
    if carry_mode not in _TRUE + _FALSE + ("checkin",):
        raise ValueError("group_carry は off / on / checkin から選んでください")
    checkin = carry_mode == "checkin"
    carry = checkin or carry_mode in _TRUE
    if mobile:
        if routing != "routed":
            raise ValueError("mobile_routing には routing=routed が必要です")
        slotting = feedback = True
    if carry and not (mobile and role == "CLIENT"):
        raise ValueError("group_carry には mobile_routing が on / paced / municipal、role=CLIENT が必要です")
    recovery = _flag(g("resend_on_recovery", "off"), "resend_on_recovery")
    spacing = float(g("outbox_spacing_sec", "0"))
    if spacing != 0 and (routing != "routed" or not 1 <= spacing <= 60):
        raise ValueError("outbox_spacing_sec は routed で 1〜60 秒、無効にする場合は 0")
    via_relay = _flag(g("relay_recovery", "off"), "relay_recovery")
    if via_relay and not (routing == "routed" and feedback and recovery):
        raise ValueError("relay_recovery には routed、route_feedback=on、resend_on_recovery=on が必要です")
    if slot and (slot not in ("0", "1", "2") or not slotting or role != "ROUTER"):
        raise ValueError("fixed_relay_slot は relay_slotting=on の ROUTER で 0〜2")
    own = int(cfg.get(SECTION, "own_address"))
    if routing == "map" and (not 0 < own < 65535 or recovery or extended or carry or
                             role != "CLIENT" or gk or slotting or feedback):
        raise ValueError("routing=map は専用の CLIENT 局、個別送信、登録済み名簿を使います")
    if routing == "map" and (not _flag(g("transport_frame_enabled","1"), "transport_frame_enabled")
                             or _flag(g("transport_legacy_fallback","0"), "transport_legacy_fallback")):
        raise ValueError("map requires framed transport without legacy fallback")
    map_listen = _flag(g("map_listen", "off"), "map_listen") if routing == "map" else False
    map_paths = g("map_paths", "standard").strip() if routing == "map" else "standard"
    fetch = _option(g("map_quick_fetch","off")) if routing == "map" else "off"
    economical = fetch in ("balanced", "invited", "priority")
    quick_fetch = economical or (fetch != "dense" and _flag(fetch,"map_quick_fetch"))
    map_bytes = int(g("map_bytes_per_minute","4096")) if routing == "map" else 4096
    service = g("map_service", "standard").strip() if routing == "map" else "standard"
    accounting = g("map_accounting", "volatile").strip() if routing == "map" else "volatile"
    if routing == "map":
        if (service not in ("standard", "dispatch", "community", "contact", "notice", "carry", "recall")
                or accounting not in ("volatile", "durable")):
            raise ValueError("unknown map service or accounting mode")
        if service == "recall" and accounting != "durable":
            raise ValueError("recall requires durable accounting")
        if service != "standard" and (not map_listen or map_paths == "alternates" or quick_fetch or fetch == "dense"):
            raise ValueError("service requires map_listen=on, no alternate paths and map_quick_fetch=off")
        if service in ("community","contact","notice","carry","recall") and map_paths != "standard":
            raise ValueError(f"{service} requires map_paths=standard")
        if map_paths not in ("standard", "distances", "compact", "alternates"):
            raise ValueError("unknown map_paths mode")
        if fetch == "priority" and map_paths != "compact":
            raise ValueError("priority requires map_paths=compact")
        if not 512 <= map_bytes <= 65536:
            raise ValueError("invalid map_bytes_per_minute")
        if not map_listen and (map_paths != "standard" or quick_fetch or fetch=="dense"):
            raise ValueError("route hints and short requests require map_listen=on")
        # This adapter has a fixed UART baud rate, TX channel and data
        # envelope. Avoid silently sending to a channel nobody monitors or
        # falling back to an unrelated modulation in config_cui.py.
        if any(int(g(k,str(v))) != v for k,v in (
            ("transmission_method_type",2), ("baud_rate",9600), ("own_channel",0), ("subpacket_size",200),
        )):
            raise ValueError("map needs Fixed Mode, UART 9600, channel 0 and 200 B subpackets")
        if not 7 <= int(g("sf","7")) <= {125:9,250:10,500:11}.get(int(g("bw","125")),0):
            raise ValueError("unsupported SF and BW for the installed E220 adapter")
        if int(g("transmitting_power","13")) not in (0,7,13) or int(g("rssi_byte_flag","1")) not in (0,1):
            raise ValueError("unsupported power or RSSI byte flag for the installed E220 adapter")
    hop = int(g("hop_limit", "3"))
    area = g("station_area_hops", "1").strip()
    if area not in ("0", "1", "2"):
        raise ValueError("station_area_hops は 0〜2 の範囲で指定してください")
    maximum = P.MAX_UNICAST_HOPS if extended else P.MAX_HOP_LIMIT
    if not 0 <= hop <= maximum:
        raise ValueError(f"hop_limit は 0〜{maximum} の範囲で指定してください")
    return MeshConfig(
        address=own, contact_stations=_stations(g("contact_stations", ""), own),
        station_area_hops=int(area),
        map_roster=os.path.join(state_dir, "map-roster.json"),
        map_digest=g("map_roster_sha256", "").strip(),
        map_listen=map_listen, map_paths=map_paths,
        map_quick_fetch=quick_fetch, map_economy=economical, map_dense=fetch=="dense",
        map_invited=fetch=="invited", map_priority=fetch=="priority", map_bytes=map_bytes,
        map_service=service, map_accounting=accounting,
        map_offer_signal=_flag(g("map_offer_signal","off"),"map_offer_signal") if routing == "map" else False,
        map_interval=float(g("map_interval_sec", "240")) if routing == "map" else 240.,
        hop_limit=hop,
        role=role,
        node_name=g("node_name", "").strip(),
        announce_interval=float(g("announce_interval_sec", "900")),
        group_key=gk[0] if gk else None,
        group_key_id=gk[1] if gk else 0,
        sf=int(g("sf", "7")),
        bw_hz=int(float(g("bw", "125")) * 1000),
        state_dir=state_dir,
        routing=routing,
        airtime_budget=float(g("airtime_budget_sec", "360")),
        airtime_cap_mode=cap_mode,
        msg_dedup=_flag(g("msg_dedup", "off"), "msg_dedup"),
        resend_on_recovery=recovery, relay_recovery=via_relay, outbox_spacing_sec=spacing,
        relay_slotting=slotting, fixed_relay_slot=int(slot) if slot else None,
        route_feedback=feedback,
        retry_offset_sec=offset,
        mobile_routing=mobile, mobile_pacing=paced, municipal_routing=municipal,
        extended_unicast=extended, adaptive_receipts=receipts, station_announce_sec=station_sec,
        return_receipts=returning, delayed_retries=delayed, station_announce_hops=station_hops,
        group_carry=carry, carry_checkin=checkin,
    )


def _overrides_path(state_dir: str) -> str:
    return os.path.join(state_dir, OVERRIDES_FILE)


def load_overrides(state_dir: str) -> dict:
    """アプリから変えた設定。ファイルがない・読めないときは空。"""
    try:
        with open(_overrides_path(state_dir), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.warning("%s を読めない（setting.ini の値を使う）: %s", OVERRIDES_FILE, e)
        return {}


def save_hop_override(state_dir: str, hop_limit: int | None) -> None:
    """hop_limit を残す。None なら消す（setting.ini の値に戻す）。書き込みは置き換えで行う。"""
    data = load_overrides(state_dir)
    if hop_limit is None:
        data.pop("hop_limit", None)
    else:
        data["hop_limit"] = int(hop_limit)
    os.makedirs(state_dir, exist_ok=True)
    path = _overrides_path(state_dir)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def apply_overrides(mc: MeshConfig) -> int:
    """overrides.json の値を mc に反映する（ルーターを作る前に呼ぶ）。setting.ini の hop_limit を返す。"""
    ini_hop = mc.hop_limit
    if mc.routing == "map":
        return ini_hop
    hop = load_overrides(mc.state_dir).get("hop_limit")
    limit = P.MAX_UNICAST_HOPS if mc.extended_unicast else P.MAX_HOP_LIMIT
    if type(hop) is int and 0 <= hop <= limit:
        mc.hop_limit = hop
    elif hop is not None:
        log.warning("%s の hop_limit=%r は使えない（setting.ini の %d を使う）", OVERRIDES_FILE, hop, ini_hop)
    return ini_hop


def make_router_factory(mc: MeshConfig, on_event: Callable[[str, dict], None] | None = None):
    """(router_factory, identity, nodedb) を返す。鍵ファイルがなければ作る。"""
    if mc.routing == "map":
        from .mapwire import Roster
        from .maproute import MapRouter
        from .mapdispatch import CarryRouter, CommunityRouter, ContactRouter, DispatchRouter
        from .mapledger import RadioLedger
        from .mapnotice import NoticeRouter
        from .maprecall import RecallRouter
        router_type = {"standard": MapRouter, "dispatch": DispatchRouter,
                       "community": CommunityRouter, "contact": ContactRouter,
                       "notice": NoticeRouter, "carry": CarryRouter, "recall": RecallRouter}[mc.map_service]
        roster = Roster.load(mc.map_roster, mc.map_digest)
        if mc.map_service == "recall" and mc.address not in roster.desk_id:
            raise ValueError("recall requires an enrolled desk")
        if mc.map_paths == "compact" and len(roster.desks) > 256:
            raise ValueError("compact tables require at most 256 desks")
        if not os.path.isfile(mc.identity_path):
            raise ValueError("map identity missing. Provision the registered station before starting.")
        identity = Identity.load_or_create(mc.identity_path)
        roster.check_self(mc.address, identity)
        def map_factory(ctx):
            ledger = RadioLedger(mc.state_dir, mc.address) if mc.map_accounting == "durable" else None
            return router_type(ctx, identity=identity, roster=roster, sf=mc.sf, bw_hz=mc.bw_hz,
                             ledger=ledger, offer_signal=mc.map_offer_signal,
                             hop_limit=mc.hop_limit, interval=mc.map_interval,
                             airtime_budget=mc.airtime_budget, listen=mc.map_listen,
                             gradient=mc.map_paths in ("distances", "compact"),
                             compact=mc.map_paths == "compact", shortlist=mc.map_paths == "alternates",
                             quick_fetch=mc.map_quick_fetch, bytes_per_minute=mc.map_bytes,
                             economy=mc.map_economy, dense=mc.map_dense, invited=mc.map_invited,
                             priority=mc.map_priority,
                             seeds=mc.contact_stations, on_event=on_event)
        return map_factory, identity, NodeDB()
    identity = Identity.load_or_create(mc.identity_path)
    nodedb = NodeDB(mc.nodedb_path)

    common = dict(identity=identity, nodedb=nodedb, role=mc.role, hop_limit=mc.hop_limit,
                  group_key=mc.group_key, group_key_id=mc.group_key_id, node_name=mc.node_name,
                  announce_interval=mc.announce_interval, sf=mc.sf, bw_hz=mc.bw_hz,
                  airtime_budget=mc.airtime_budget, airtime_cap_mode=mc.airtime_cap_mode,
                  relay_slotting=mc.relay_slotting, route_feedback=mc.route_feedback,
                  fixed_relay_slot=mc.fixed_relay_slot,
                  on_event=on_event)

    def factory(ctx):
        if mc.routing == "flood":
            return ManagedFloodRouter(ctx, **common)
        return ReliableRouter(ctx, retry_offset_sec=mc.retry_offset_sec,
                              relay_recovery=mc.relay_recovery, mobile_routing=mc.mobile_routing,
                              municipal_routing=mc.municipal_routing, extended_unicast=mc.extended_unicast,
                              adaptive_receipts=mc.adaptive_receipts, return_receipts=mc.return_receipts,
                              station_announce_sec=mc.station_announce_sec, station_announce_hops=mc.station_announce_hops,
                              delayed_retries=mc.delayed_retries,
                              mobile_pacing=mc.mobile_pacing, group_carry=mc.group_carry,
                              carry_checkin=mc.carry_checkin, **common)

    return factory, identity, nodedb
