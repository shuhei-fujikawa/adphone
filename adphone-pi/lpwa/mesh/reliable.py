# -*- coding: utf-8 -*-
"""
mesh/reliable.py  ―  ACK・経路学習・ソースルーティング（ROUTING_PLAN.md 3.2・3.3・3.5, Phase 4）

ManagedFloodRouter（Phase 3）に次を足したもの（名前: routed_v2）:

ユニキャストの送り方
    - 宛先への経路を知っていれば DIRECT（path に経路を入れ、経路上のノードだけが転送する）
    - 知らなければ WANT_ACK つきでフラッディング
    - 宛先は ACK を「届いた経路の逆順」で DIRECT で返す。ACK の中身（ペア鍵で暗号化）に
      経路を入れるので、送信元はそれを経路キャッシュに入れ、次からは DIRECT で送る
    - ACK が来なければ再送（最大 max_attempts 回）。DIRECT で direct_attempts 回失敗したら
      経路を捨ててフラッディングに戻る

経路の決め方（mesh/links.py）
    受信したパケットの path には、各中継ノードが受信したときのリンク品質（電波の余裕 dB）が
    入っている。フラッディングの全コピー（重複も含む）・DIRECT・ACK から「リンク a–b の品質」の
    表を作り、送るたびにその上で最小コスト経路（リンクごとのコストの和。ETX に近い）を求める。
    失敗したリンクは品質を 0 にし、以後の観測で戻す。
    管理型フラッディングは「電波の弱い遠いノードが先に中継する」ため、最初に届いたコピーの
    道筋をそのまま経路にすると、不安定な長いリンクを通って DIRECT が失敗し続ける

区間ごとの再送（hop-by-hop）
    DIRECT で送ったノードは、次のノードがさらに転送するのを聞いたら「届いた」とみなす
    （次が宛先なら宛先の ACK を聞いたら）。聞こえなければその区間だけ hop_retries 回送り直し、
    それでもだめなら送信元へ NACK を返し、その隣を経由する経路を捨てる。
    E220 は受信したかを返さないので、Meshtastic と同じく「立ち聞き」で確かめる。
    前の区間のノードが立ち聞きに失敗して送り直してきたときは、データを転送し直さず
    （下流へ再送が連鎖するため）、短い HOP_ACK を前のノードにだけ返す。
    ACK は必ずデータが通った経路を逆にたどる（最後の区間のノードが ACK を聞けるように）。

ブロードキャストの暗黙の ACK
    送信元は、隣のだれかが中継するのを聞けば届いたとみなす。聞こえなければ 1 回だけ再送する。
    再送は重複判定で試行回数を無視するので、すでに受け取ったノードは中継しない。

送信予算（ARIB STD-T108）
    既定（airtime_cap_mode="legacy"）: 直近 1 時間の自分の送信時間が airtime_budget × budget_ratio を
    超えたら、フラッディングの中継をやめる（自分のメッセージと DIRECT の転送・ACK・再送は続けるので、
    送信時間は予算を超えうる。docs/research/results_sim.md §5.3）。
    airtime_cap_mode="priority": すべての送信に上限をかけ、ACK を最後まで残す（mesh/airtime_cap.py）。
    上限で捨てた送信はリンクの失敗とみなさない（_send_tracked・_on_hop_timeout・_attempt）。
    既定の 360 秒/時は仮の値。E220-900JP の設定と ARIB の区分を確認して決めること。
"""
from __future__ import annotations

import math
import struct
from collections import OrderedDict
from dataclasses import dataclass, replace

from . import packet as P
from .carry import GroupCarry
from .core import MessageKey, NodeContext, TimerHandle, TxMeta
from .identity import DATA_OVERHEAD, CryptoError
from .links import LinkTable
from .router import ManagedFloodRouter, RouterStats

NACK_ROUTE_BROKEN = 1


def mobile_quality(q: float, age: float) -> float | None:
    """試験用。最近の品質に余裕を持たせ、古く弱い道は再探索する。観測値自体は変えない。"""
    margin = q - max(0.0, age - 15.0) / 6.0
    return margin if age <= 90.0 and margin >= 2.5 else None


def link_cost(q: int) -> float:
    """リンク品質（感度からの余裕 dB）→ コスト。1 回で届く見込みが低いほど高い。"""
    if q == P.LINK_Q_UNKNOWN:
        return 3.0          # 分からないリンクは弱めに見積もる（楽観すると弱いリンクを選んでしまう）
    if q >= 10:
        return 1.0
    if q >= 6:
        return 1.5
    if q >= 3:
        return 3.0
    return 6.0


@dataclass
class ReliableStats(RouterStats):
    acked: int = 0
    send_failed: int = 0
    retries: int = 0
    direct_sent: int = 0
    flood_sent: int = 0
    hop_retries: int = 0
    hop_failures: int = 0
    nacks_sent: int = 0
    nacks_received: int = 0
    acks_sent: int = 0
    hop_acks_sent: int = 0
    links_failed: int = 0
    broadcast_retries: int = 0
    budget_drops: int = 0
    carried: int = 0
    paced_relays: int = 0


@dataclass
class MunicipalStats(ReliableStats):
    ack_copies: int = 0
    short_searches: int = 0
    pressure_searches: int = 0
    paused_retries: int = 0
    delayed_receipts: int = 0
    extra_receipts: int = 0
    deferred_searches: int = 0
    early_searches: int = 0


@dataclass
class _Outgoing:
    dest: int
    msg_id: int
    payload: bytes
    attempt: int = 0
    direct_tries: int = 0
    last_route: tuple[int, ...] | None = None      # 直前の試行で使った経路（フラッディングなら None）
    timer: TimerHandle | None = None
    waiting_final: bool = False
    started_at: float = 0.
    wake_at: float | None = None
    advanced: bool = False


@dataclass
class _HopWait:
    pkt: P.Packet
    meta: TxMeta
    expect_forward: bool        # True: 次のノードの転送を待つ / False: 宛先の ACK を待つ
    tries: int = 0
    timer: TimerHandle | None = None


class ReliableRouter(ManagedFloodRouter):
    name = "routed_v2"

    def __init__(self, ctx: NodeContext, max_attempts: int = 4, direct_attempts: int = 2,
                 hop_retries: int = 2, route_ttl: float = 1800.0,
                 airtime_budget: float = 360.0, budget_ratio: float = 0.8,
                 broadcast_retry: bool = True, max_avg_link_cost: float = 3.0,
                 node_silent_sec: float = 60.0, track_ack_hops: bool = True,
                 retry_offset_sec: float = 0.0, relay_recovery: bool = False,
                 mobile_routing: bool = False, mobile_pacing: bool = False,
                 group_carry: bool = False, carry_checkin: bool = False,
                 municipal_routing: bool = False, extended_unicast: bool = False,
                 adaptive_receipts: bool = False, station_announce_sec: float = 0.0,
                 return_receipts: bool = False, station_announce_hops: int = 0,
                 delayed_retries: bool = False, **kw):
        if delayed_retries and not municipal_routing:
            raise ValueError("delayed_retries には municipal_routing が必要です")
        self.delayed_retries = delayed_retries
        if station_announce_sec:
            if not municipal_routing or not 60 <= station_announce_sec <= 3600:
                raise ValueError("station_announce_sec は municipal の担当局のみ60〜3600秒")
            # 窓口では通常の定期通知を置き換える。別のタイマーで全局通知を増やさない。
            kw["announce_interval"] = station_announce_sec
        self.station_announce_sec = station_announce_sec
        if station_announce_hops and not (station_announce_sec and 1 <= station_announce_hops <= P.MAX_HOP_LIMIT):
            raise ValueError("station_announce_hops には窓口通知の有効化と1〜10の指定が必要です")
        self.station_announce_hops = station_announce_hops
        self._stations: tuple[int, ...] = ()
        self._primary_station: int | None = None
        self._station_signals: dict[int, tuple[float, int]] = {}
        if adaptive_receipts and not municipal_routing:
            raise ValueError("adaptive_receipts には municipal_routing が必要です")
        self.adaptive_receipts = adaptive_receipts
        if return_receipts and not municipal_routing:
            raise ValueError("return_receipts には municipal_routing が必要です")
        self.return_receipts = return_receipts
        self._return_distances: dict[tuple[int, int, int], tuple[int, float]] = {}
        self._pending_receipts: dict[tuple[int, int], TimerHandle] = {}
        if extended_unicast and not municipal_routing:
            raise ValueError("extended_unicast には municipal_routing が必要です")
        self.extended_unicast = extended_unicast
        if extended_unicast:
            self.max_hop_limit = P.MAX_UNICAST_HOPS
        self.mobile_routing = mobile_routing
        if mobile_routing:
            kw.update(relay_slotting=True, route_feedback=True)
        super().__init__(ctx, airtime_budget=airtime_budget, budget_ratio=budget_ratio, **kw)
        if mobile_pacing and not (mobile_routing and self.role == "CLIENT"):
            raise ValueError("混雑時の中継制御には mobile_routing と CLIENT が必要です")
        if municipal_routing and not (mobile_routing and not mobile_pacing and self.role == "CLIENT"
                                      and self.airtime_cap_mode == "priority"):
            raise ValueError("municipal_routing には mobile_routing、CLIENT、priority が必要です（paced と排他）")
        self.municipal_routing = municipal_routing
        self.local_beacons = municipal_routing and not station_announce_sec
        self.mobile_pacing = mobile_pacing
        self._other_relay_at: float | None = None
        if group_carry and not mobile_routing:
            raise ValueError("group_carry には mobile_routing が必要です")
        if carry_checkin and not group_carry:
            raise ValueError("全体連絡の検出には group_carry が必要です")
        if group_carry and self.role == "CLIENT":
            self._carry = GroupCarry(ctx, self.nodedb, self.seen_ttl, self.slot_time(P.MAX_PACKET),
                                     self._send_carried, checkin=carry_checkin)
        if not 1 <= max_attempts <= P.MAX_ATTEMPT + 1:
            raise ValueError("max_attempts は 1〜{}".format(P.MAX_ATTEMPT + 1))
        # 広域探索を連続させず、長期の再試行は送信箱に戻す。
        self.max_attempts = min(max_attempts, 2) if municipal_routing else max_attempts
        self._total_attempts = max_attempts if delayed_retries else self.max_attempts
        self.direct_attempts = direct_attempts
        self.hop_retries = hop_retries
        if municipal_routing:
            route_ttl = min(route_ttl, 90.0)   # mobile_quality が採用できる期間に合わせる
        self.route_ttl = route_ttl
        self._gc_after = 90.0
        self.broadcast_retry = broadcast_retry
        if not 0 <= retry_offset_sec <= 30:
            raise ValueError("retry_offset_sec は 0〜30 秒")
        self.retry_offset_sec = retry_offset_sec
        if relay_recovery and not self.route_feedback:
            raise ValueError("relay_recovery には route_feedback が必要です")
        self.relay_recovery = relay_recovery
        self._acked_paths: dict[int, tuple[float, tuple[int, ...]]] = {}
        self._probed_at: dict[int, float] = {}
        self.max_avg_link_cost = max_avg_link_cost
        self.node_silent_sec = node_silent_sec
        self.track_ack_hops = track_ack_hops
        self.stats = MunicipalStats() if municipal_routing else ReliableStats()

        self.links = LinkTable(ttl=route_ttl, alpha=0.65 if mobile_routing else 0.3)
        self._outgoing: dict[int, _Outgoing] = {}                 # msg_id → 送信中
        self._hop_waits: dict[tuple, _HopWait] = {}
        self._ack_index: dict[tuple[int, int], tuple] = {}         # (データの宛先, msg_id) → hop wait キー
        self._fwd_count: dict[tuple, int] = {}
        self._delivered: OrderedDict[tuple[int, int], float] = OrderedDict()
        self._ack_sent: dict[tuple[int, int], float] = {}
        self._bcast_waits: dict[tuple, TimerHandle] = {}

    # ════════════════════════════════════════════════════════
    #  経路（リンク品質表の上の最小コスト経路）
    # ════════════════════════════════════════════════════════
    def route_for(self, dest: int) -> tuple[int, ...] | None:
        """DIRECT に使う経路（中継ノード列）。知らない・弱すぎる（平均リンクコストが高い）なら None。"""
        found = self.links.best_path(self.addr, dest, self.ctx.now(), link_cost,
                                     (self.hop_limit if self.municipal_routing else P.MAX_HOP_LIMIT) + 1,
                                     quality_fn=mobile_quality if self.mobile_routing else None)
        if found is None:
            return None
        path, cost = found
        if cost > self.max_avg_link_cost * (len(path) + 1):
            return None
        return path

    def _recent_path(self, dest: int) -> tuple[int, ...]:
        """回復の合図を絞るための往路。失敗済みのリンクを送信経路に戻すことはない。"""
        entry = self._acked_paths.get(dest)
        return entry[1] if entry and self.ctx.now() - entry[0] <= self.route_ttl else ()

    def quiet_relays(self, dest: int, quiet_sec: float) -> tuple[int, ...]:
        """最後の ACK で確認した経路の途中で、失敗時にしばらく聞こえていない局。"""
        cutoff = self.ctx.now() - quiet_sec
        heard = self.nodedb.presence
        return tuple(a for a in self._recent_path(dest)[1:]
                     if a not in heard or heard[a].last_seen < cutoff)

    def consume_relay_restart(self, dest: int, quiet: tuple[int, ...], since: float) -> bool:
        """経路の先がまだ切れている場合に備え、一度の再起動で宛先ごとに 1 通だけ前倒しする。"""
        path = self._recent_path(dest)
        since = max(since, self._probed_at.get(dest, -1.0))
        if not any(a in path and self._peer_restart.get(a, -1.0) > since for a in quiet):
            return False
        self._probed_at[dest] = self.ctx.now()
        return True

    def _observe_chain(self, nodes: tuple[int, ...], quals: tuple[int, ...]) -> None:
        """nodes[i] → nodes[i+1] のリンクを品質 quals[i] で使えたと記録する。"""
        now = self.ctx.now()
        for a, b, q in zip(nodes, nodes[1:], quals):
            self.links.observe(a, b, q, now)

    def _observe_packet(self, pkt: P.Packet, my_q: int) -> None:
        """受信したパケットが通ってきたリンク（送信元 → 中継 → … → 自分）を記録する。"""
        if self.municipal_routing and self.ctx.now() >= self._gc_after:
            self.links.expire(self.ctx.now())
            if self._return_distances:
                oldest = self.ctx.now() - 75
                while self._return_distances:
                    key = next(iter(self._return_distances))
                    if self._return_distances[key][1] >= oldest:
                        break
                    del self._return_distances[key]
            self._gc_after = self.ctx.now() + 90.0
        if pkt.is_carried:
            self.links.observe(pkt.last_hop, self.addr, my_q, self.ctx.now())
            return
        h = pkt.hops_taken if pkt.is_direct else len(pkt.path)
        senders = (pkt.src,) + tuple(pkt.path[:h])
        self._observe_chain(senders + (self.addr,), tuple(pkt.link_q[:h]) + (my_q,))

    def _link_failed(self, a: int, b: int) -> None:
        """a から b へ届かなかった。b がしばらく何も送っていなければ、止まったとみなす。"""
        now = self.ctx.now()
        self.links.fail(a, b, now)
        self.stats.links_failed += 1
        if self.mobile_routing:
            # 歩いて a から離れても、別の局から b には届きうる。期限の判定は区間ごとに行う。
            return
        heard = self.links.last_heard(b)
        if heard is None or now - heard > self.node_silent_sec:
            self.links.fail_node(b, now)

    def _on_copy(self, pkt: P.Packet, rssi: int | None) -> None:
        # フラッディングのコピー（重複も含む）は、それぞれ別の道筋のリンクを教えてくれる
        self._observe_packet(pkt, self.link_quality(rssi))
        if (self.return_receipts and pkt.type == P.TYPE_DATA and not pkt.is_direct
                and self.addr not in (pkt.src, pkt.dest) and self.addr not in pkt.path
                and pkt.hops_taken == len(pkt.path)):
            # 観測した最短の往路だけを短期保存。本文・位置は保存しない。
            key = (pkt.src, pkt.msg_id, pkt.dest)
            now = self.ctx.now()
            old = self._return_distances.get(key)
            if old is None or now - old[1] > 75 or pkt.hops_taken < old[0]:
                self._return_distances.pop(key, None)
                self._return_distances[key] = (pkt.hops_taken, now)
                if len(self._return_distances) > 1024:
                    del self._return_distances[next(iter(self._return_distances))]
        if (self.mobile_pacing and pkt.type in (P.TYPE_DATA, P.TYPE_GROUP_DATA)
                and not pkt.is_direct and not pkt.is_carried and pkt.hops_taken and pkt.path
                and self.addr not in pkt.path and pkt.src != self.addr and pkt.src != pkt.last_hop
                and self.nodedb.get(pkt.last_hop) is not None):
            self._other_relay_at = self.ctx.now()

    def _tx(self, pkt: P.Packet, meta: TxMeta) -> bool:
        # 混雑した局でも、自局発・経路指定・制御・分割データは追加制限を受けない。
        if (self.mobile_pacing and meta.kind == "relay" and pkt.src != self.addr
                and pkt.type in (P.TYPE_DATA, P.TYPE_GROUP_DATA)
                and not pkt.is_direct and not pkt.is_fragment and self._other_relay_at is not None):
            now = self.ctx.now()
            window = min(self._airlog.window, 300.0)
            limit = self.airtime_budget * self.budget_ratio * window / self._airlog.window
            if (now - self._other_relay_at <= 120 and self._recent_neighbors() >= 5
                    and self._airlog.since(now, window) >= limit):
                self.stats.paced_relays += 1
                return False
        return super()._tx(pkt, meta)

    # ════════════════════════════════════════════════════════
    #  送信
    # ════════════════════════════════════════════════════════
    def send(self, dest: int, payload: bytes) -> MessageKey:
        if dest != P.BROADCAST_ADDR:
            if self.municipal_routing:
                P.body_hop_limit(len(payload) + DATA_OVERHEAD)  # 鍵待ちに入る前に長さを検査
            return super().send(dest, payload)
        return self._send_group(payload)

    def send_station_area(self, payload: bytes, hops: int = 1) -> MessageKey:
        """Single local broadcast. Do not alter the hop budget for ordinary traffic."""
        if hops not in (0, 1, 2):
            raise ValueError("位置共有は中継2回以内です")
        key = self._send_group(payload, hops, passive=True)
        # Send the ordinary public station announcement within the same
        # neighbourhood. Never include the observation itself here.
        self._announce(P.BROADCAST_ADDR, local=hops == 0, announcement_hops=hops)
        return key

    def _send_group(self, payload: bytes, local_limit: int | None = None, *, passive=False) -> MessageKey:
        if self.group_key is None:
            raise ValueError("グループ鍵が未設定のためブロードキャストできません")
        mid = self._next_msg_id()
        key = MessageKey(self.addr, mid)
        base = self._base(P.TYPE_GROUP_DATA, P.BROADCAST_ADDR, mid)
        if local_limit is not None:
            hops = min(base.hop_limit, local_limit)
            base = replace(base, hop_limit=hops, hop_start=hops,
                           flags=P.FLAG_PASSIVE if passive else 0)
        body = self.identity.seal_group(base.aad(), payload, self.group_key, self.group_key_id)
        frags = P.fragment(base, body)
        for f in frags:
            self._mark_seen(self._dkey(f))
            if not self._tx(f, TxMeta("origin", key)) and local_limit is not None:
                raise ValueError("位置共有の送信時間上限を超えています")
        if local_limit is None and self.broadcast_retry and self._my_neighbors():
            k = self._dkey(frags[0])
            self._bcast_waits[k] = self.ctx.call_later(
                self._bcast_wait(frags[0]) + self.retry_offset_sec,
                lambda: self._broadcast_retry(k, frags, key))
        return key

    def _bcast_wait(self, pkt: P.Packet) -> float:
        if self.mobile_routing:
            return (pkt.frag_total + 11 + self._retry_spread()) * self.slot_time(P.MAX_PACKET)
        if self.relay_slotting:
            return self._group_retry_delay(pkt)
        return self._flood_hop_time(len(pkt.encode())) + 2 * self.slot_time(P.MAX_PACKET)

    def _broadcast_retry(self, k: tuple, frags: list[P.Packet], key: MessageKey) -> None:
        if self._bcast_waits.pop(k, None) is None:
            return
        self.stats.broadcast_retries += 1
        for f in frags:
            self._tx(f.with_attempt(1), TxMeta("retry", key))
        # 再送の後も聞こえなければ「中継を確認できなかった」と知らせる
        self._bcast_waits[k] = self.ctx.call_later(
            self._bcast_wait(frags[0]), lambda: self._broadcast_unconfirmed(k))

    def _broadcast_unconfirmed(self, k: tuple) -> None:
        if self._bcast_waits.pop(k, None) is not None:
            self._event("broadcast_unconfirmed", msg_id=k[1])

    def _send_data(self, dest: int, mid: int, payload: bytes) -> None:
        """宛先の鍵がある状態で呼ばれる（鍵待ちの保留から呼ばれることもある）。"""
        out = _Outgoing(dest, mid, payload, started_at=self.ctx.now())
        self._outgoing[mid] = out
        self._attempt(out)

    def _near_target(self, dest: int) -> bool:
        """ごく最近この局を直接聞いた。到達や登録の保証には使わない。"""
        entry = self.nodedb.presence.get(dest)
        return (entry is not None and entry.last_direct is not None
                and 0 <= self.ctx.now() - entry.last_direct <= 30.0)

    def _search_hops(self, out: _Outgoing) -> int:
        # 初回だけ近隣宛てを絞る。移動や一方通行なら次回は設定上限まで探索する。
        if self.municipal_routing and not out.attempt and self.max_attempts > 1:
            if self.hop_limit > 2 and self._near_target(out.dest):
                self.stats.short_searches += 1
                return 2
            # 直近1分に復調できた受信時間。衝突で聞けない時間は含まず、チャネル占有率ではない。
            if self.hop_limit > 3 and self._rxlog.used(self.ctx.now()) > 7.0:
                self.stats.pressure_searches += 1
                return 3
        return self.hop_limit

    def _attempt(self, out: _Outgoing) -> None:
        route = self.route_for(out.dest) if out.direct_tries < self.direct_attempts else None
        if self.mobile_routing and out.attempt and route == out.last_route:
            route = None      # 確認できなかった同じ道へ直ちに戻さず、周囲に探してもらう
        cap = P.body_hop_limit(len(out.payload) + DATA_OVERHEAD) if self.municipal_routing else P.MAX_HOP_LIMIT
        if route is not None and len(route) > cap:
            route = None
        direct = route is not None
        hops = len(route) if direct else min(self._search_hops(out), cap)
        flags = P.FLAG_WANT_ACK | (P.FLAG_DIRECT if direct else 0) | P.extension_flag(hops)
        base = P.Packet(P.TYPE_DATA, self.addr, out.dest, out.msg_id, hops, hops,
                        flags=flags, path=route if direct else ()).with_attempt(out.attempt)
        body = self.identity.seal_data(base.aad(), out.payload, self.nodedb.get(out.dest).dh_pub)
        frags = P.fragment(base, body)
        key = MessageKey(self.addr, out.msg_id)
        kind = "origin" if out.attempt == 0 else "retry"
        sent = False
        for f in frags:
            self._mark_seen(self._dkey(f))
            sent = self._send_tracked(f, TxMeta(kind, key)) or sent
        if not sent:
            # 送信時間の上限で 1 つも送れなかった: 経路のせいではないので、DIRECT の失敗に数えず、
            # 経路のリンクも悪く見積もらない。タイマーは張り、空いたら送り直す
            out.last_route = None
        else:
            out.last_route = route
            if direct:
                out.direct_tries += 1
                self.stats.direct_sent += 1
            else:
                self.stats.flood_sent += 1
        timeout = self._e2e_timeout(direct, hops, len(frags[-1].encode()), len(frags))
        if self.mobile_routing and (direct or self._recent_neighbors()):
            legs = hops + 1
            # 先の区間で NACK も戻らない場合、長文でも再探索を始められるよう待ちを制限する。
            # 何も聞こえなければ通常の間隔で試行を残し、移動で再び届く機会を待つ。
            window = (legs * (3 * len(frags) + 2) + 3 if direct
                      else legs * (len(frags) + 3) + self._retry_spread())
            timeout = min(timeout, window * self.slot_time(P.MAX_PACKET))
        timeout *= 1.5 ** out.attempt
        if out.attempt == 0:
            # DIRECT では最初の区間確認の延長分を見込む。FLOOD では最初の再送をずらす。
            timeout += self.retry_offset_sec
        timeout += self.ctx.random().uniform(0, self.slot_time(P.MAX_PACKET))
        out.timer = self.ctx.call_later(timeout, lambda: self._on_e2e_timeout(out.msg_id))

    def _e2e_timeout(self, direct: bool, hops: int, pkt_len: int, nfrags: int) -> float:
        slot = self.slot_time(pkt_len)
        legs = hops + 1
        if direct:
            # データの各区間（区間ごとの再送込み）+ ACK の戻り
            per_hop = (self.hop_retries + 1) * 3.5 * slot
            return legs * per_hop * nfrags + legs * per_hop
        wait = legs * self._flood_hop_time(pkt_len) * nfrags + legs * (self.hop_retries + 1) * 3.5 * slot
        if self.municipal_routing and nfrags == 1 and self._recent_neighbors():
            # 未達時、経路情報が古くなる前に別の局を試す。低速の設定は1往復に必要な時間を残す。
            window = max(21.0, (2 * legs + 2) * slot) + self.ctx.random().uniform(0, 9)
            return min(wait, window)
        return wait

    def _flood_hop_time(self, pkt_len: int) -> float:
        """フラッディングで 1 ホップ進むのにかかる時間の目安（中継の待ち窓）。"""
        n = max(1, len(self._my_neighbors()))
        return self.slot_time(pkt_len) * (self.slots_per_neighbor * n * 2 + 2)

    def _on_e2e_timeout(self, mid: int) -> None:
        out = self._outgoing.get(mid)
        if out is None or out.waiting_final:
            return
        if out.last_route is not None:
            # どこで失敗したか分からないので、使った経路のリンクを少し悪く見積もる
            nodes = (self.addr,) + out.last_route + (out.dest,)
            for a, b in zip(nodes, nodes[1:]):
                self.links.degrade(a, b, self.ctx.now())
        self._retry(out)

    def _finish_attempt(self, out: _Outgoing) -> None:
        if out.timer is not None:
            out.timer.cancel()
        if self.route_feedback:
            # 別経路への切り替え後や認証済み ACK の後で、古い断片が失敗を報告しないようにする。
            for k in tuple(self._hop_waits):
                if k[:2] == (self.addr, out.msg_id):
                    self._clear_hop_wait(k)

    def _retry(self, out: _Outgoing) -> None:
        if out.waiting_final:
            return
        self._finish_attempt(out)
        if out.attempt + 1 >= self.max_attempts:
            if self.delayed_retries and self._defer_search(out):
                return
            if self.municipal_routing and out.attempt and self._recent_neighbors():
                # 本部の電波を多数の局が聞いても、全員の送信箱がすぐ再探索しないようにする。
                # 元のIDで遅いACKを待つ間は無送信。検証できたら通常どおりタイマーを解除する。
                out.waiting_final = True
                out.last_route = None
                self.stats.paused_retries += 1
                wait = self.ctx.random().uniform(100.0, 170.0)
                out.timer = self.ctx.call_later(wait, lambda: self._fail_outgoing(out))
            else:
                self._fail_outgoing(out)
            return
        out.attempt += 1
        self.stats.retries += 1
        self._attempt(out)

    def _defer_search(self, out: _Outgoing) -> bool:
        """1フレームに収まる個別通信だけ、同じ投稿の試行を時間方向に分ける。"""
        if (out.attempt not in (1, 2) or out.attempt + 1 >= self._total_attempts or
                len(out.payload) + DATA_OVERHEAD > P.max_body(self.hop_limit) or
                sum(o.wake_at is not None for o in self._outgoing.values()) >= 32):
            return False
        now = self.ctx.now()
        window = (180., 270.) if out.attempt == 1 else (360., 510.)
        when = max(now + 15., out.started_at + self.ctx.random().uniform(*window))
        if when > out.started_at + 540.:
            return False
        out.last_route = None
        out.waiting_final = True  # 待機中も正規の受領通知は有効。古いNACKで再送しない。
        out.wake_at = when
        out.timer = self.ctx.call_later(when - now, lambda: self._resume_search(out))
        return True

    def _resume_search(self, out: _Outgoing) -> None:
        if self._outgoing.get(out.msg_id) is not out or out.wake_at is None:
            return
        out.wake_at = None
        out.waiting_final = False
        out.attempt += 1
        self.stats.retries += 1
        self.stats.deferred_searches += 1
        self._attempt(out)

    def prepare_stations(self, addresses: tuple[int, ...]) -> None:
        """起動時の登録済み指定局だけ。名前の一致や新規の電波受信では対象を追加しない。"""
        self._stations = tuple(a for a in addresses[:16] if a != self.addr and self.nodedb.get(a) is not None)
        self._primary_station = addresses[0] if addresses else None
        self._station_signals.clear()

    def station_signal(self, freshness: int = 120) -> tuple[int, int, int] | None:
        """表示用の局番号・経過秒・中継数。自動送信や宛先の差し替えには使わない。"""
        candidates = []
        now = self.ctx.now()
        for i, address in enumerate(self._stations):
            if address not in self._station_signals or address in self.nodedb.key_conflicts:
                continue
            at, hops = self._station_signals[address]
            age = now - at
            if 0 <= age <= min(freshness, 120):
                # 担当局が候補なら維持し、それ以外は中継数が少なく新しい記録を優先。
                candidates.append((address != self._primary_station, hops, age, i, address))
        if not candidates:
            return None
        _, hops, age, _, address = min(candidates)
        return address, math.ceil(age), hops

    def _known_announcement(self, pkt: P.Packet) -> None:
        if (pkt.src in self._stations and pkt.is_broadcast and not pkt.is_direct
                and pkt.hops_taken == len(pkt.path) and pkt.hops_taken <= 2 and self.addr not in pkt.path):
            self._station_signals[pkt.src] = self.ctx.now(), pkt.hops_taken
        if not self.delayed_retries:
            return
        now = self.ctx.now()
        for out in self._outgoing.values():
            if (out.dest != pkt.src or out.wake_at is None or out.advanced or
                    now < out.started_at + 90 or out.wake_at - now <= 40):
                continue
            # 通知1回につき1通、同じ投稿では最大1回。試行回数自体は増やさない。
            self._finish_attempt(out)
            out.advanced = True
            delay = self.ctx.random().uniform(5., 40.)
            out.wake_at = now + delay
            out.timer = self.ctx.call_later(delay, lambda item=out: self._resume_search(item))
            self.stats.early_searches += 1
            break

    def _fail_outgoing(self, out: _Outgoing) -> None:
        if self._outgoing.get(out.msg_id) is out:
            del self._outgoing[out.msg_id]
            self.stats.send_failed += 1
            self._event("send_failed", dest=out.dest, msg_id=out.msg_id)

    # ── 区間ごとの確認と再送 ────────────────────────────────
    def _send_tracked(self, pkt: P.Packet, meta: TxMeta) -> bool:
        """送信し、DIRECT なら次のノードが受け取ったかを立ち聞きで確かめる。

        送信時間の上限で捨てたら False。区間の確認は始めない（送っていないのにリンクの失敗と
        みなさないため）。他ノードのパケットの転送なら「受け取った」記録も消し、前の区間の
        ノードが送り直してきたら転送をやり直す（HOP_ACK で「先へ渡した」と嘘をつかないため）。
        """
        if not self._tx(pkt, meta):
            if pkt.src != self.addr:
                self._seen.pop(self._dkey(pkt), None)
            return False
        if not pkt.is_direct:
            return True
        if pkt.type in (P.TYPE_ACK, P.TYPE_NACK) and not self.track_ack_hops:
            return True
        if pkt.next_hop != pkt.dest:
            expect_forward = True
        elif pkt.type == P.TYPE_DATA and pkt.flags & P.FLAG_WANT_ACK and not pkt.is_fragment:
            expect_forward = False
        else:
            if self.municipal_routing and pkt.type == P.TYPE_ACK and self.hop_retries:
                # 最終区間には転送の立ち聞きも、ACKへのACKもない。同じ応答を1回だけ補う。
                delay = self.ctx.random().uniform(2.1, 5.0) * self.slot_time(len(pkt.encode()))
                self.ctx.call_later(delay, lambda: self._repeat_last_ack(pkt, meta))
            return True     # 宛先が返事をしないパケット（ACK・NACK の最後の区間など）
        k = self._dkey(pkt)
        old = self._hop_waits.pop(k, None)
        if old is not None and old.timer is not None:
            old.timer.cancel()
        hw = _HopWait(pkt, meta, expect_forward)
        self._hop_waits[k] = hw
        if not expect_forward:
            self._ack_index[(pkt.dest, pkt.msg_id)] = k
        self._arm_hop_timer(k, hw)
        return True

    def _repeat_last_ack(self, pkt: P.Packet, meta: TxMeta) -> None:
        # _send_tracked へ戻さず、通常の送信時間上限を通す。終端の検証・重複処理は共通。
        if self._tx(pkt, meta):
            self.stats.ack_copies += 1

    def _arm_hop_timer(self, k: tuple, hw: _HopWait) -> None:
        slot = self.slot_time(len(hw.pkt.encode()))
        # 自分の送信 + 次の転送（待ち 0.3 スロット）+ 立ち聞き ≒ 2.3 スロット。送信待ちの列の分を足す
        wait = slot * (4.0 if hw.expect_forward else 5.0) + self.ctx.random().uniform(0, slot / 2)
        if (hw.pkt.src == self.addr and hw.pkt.type == P.TYPE_DATA
                and hw.pkt.attempt == 0 and hw.tries == 0):
            wait += self.retry_offset_sec
        hw.timer = self.ctx.call_later(wait, lambda: self._on_hop_timeout(k))

    def _on_hop_timeout(self, k: tuple) -> None:
        hw = self._hop_waits.get(k)
        if hw is None:
            return
        limit = self.hop_retries
        if self.mobile_routing and hw.pkt.type == P.TYPE_DATA:
            limit = min(limit, 1)
        if hw.tries < limit:
            if not self._tx(hw.pkt, hw.meta):
                # 送信時間の上限で送り直せない: リンクの失敗とはみなさずに確認をやめる
                # （自分が送信元なら端から端の再送のタイマーが後を引き継ぐ）
                self._clear_hop_wait(k)
                return
            hw.tries += 1
            self.stats.hop_retries += 1
            self._arm_hop_timer(k, hw)
            return
        self._clear_hop_wait(k)
        self.stats.hop_failures += 1
        nxt = hw.pkt.next_hop
        self._link_failed(self.addr, nxt)
        pkt = hw.pkt
        if pkt.type != P.TYPE_DATA:
            return
        if pkt.src == self.addr:
            out = self._outgoing.get(pkt.msg_id)
            if out is not None and out.attempt == pkt.attempt:
                self._retry(out)        # 最初の区間で失敗 → すぐ次の手へ（そのリンクを避けた経路で）
        elif pkt.flags & P.FLAG_WANT_ACK:
            self._send_nack(pkt, nxt)

    def _check_hop_ack(self, pkt: P.Packet) -> None:
        """受信したパケットが、自分の待っている「次のノードの転送」や「宛先の ACK」なら解決する。"""
        k = self._dkey(pkt)
        hw = self._hop_waits.get(k)
        if hw is not None and hw.expect_forward and pkt.hops_taken > hw.pkt.hops_taken:
            self._clear_hop_wait(k)
        if pkt.type == P.TYPE_ACK and len(pkt.body) >= 4:
            acked = struct.unpack("!I", pkt.body[:4])[0]
            wk = self._ack_index.get((pkt.src, acked))
            if wk is not None:
                self._clear_hop_wait(wk)
        if pkt.type == P.TYPE_HOP_ACK and pkt.dest == self.addr and len(pkt.body) >= 8:
            self._clear_hop_wait(struct.unpack("!HIBB", pkt.body[:8]))

    def _clear_hop_wait(self, k: tuple) -> None:
        hw = self._hop_waits.pop(k, None)
        if hw is None:
            return
        if hw.timer is not None:
            hw.timer.cancel()
        if not hw.expect_forward:
            self._ack_index.pop((hw.pkt.dest, hw.pkt.msg_id), None)

    # ════════════════════════════════════════════════════════
    #  受信
    # ════════════════════════════════════════════════════════
    def on_receive(self, raw: bytes, rssi: int | None) -> None:
        try:
            pkt = self._decode(raw)
        except P.PacketError:
            self.stats.bad_packet += 1
            return
        self._rx_q = self.link_quality(rssi)
        self._on_any(pkt, raw)
        self._check_hop_ack(pkt)
        if pkt.type == P.TYPE_HOP_ACK:
            return              # 自分宛てなら _check_hop_ack で処理済み。中継はしない
        if (pkt.type == P.TYPE_RETURN_ACK or (pkt.type == P.TYPE_ACK and pkt.is_direct)) and pkt.src != self.addr:
            self._cancel_pending_search(pkt)
        if pkt.type == P.TYPE_RETURN_ACK and pkt.dest == self.addr:
            self._on_ack(pkt)
        elif pkt.is_direct:
            self._on_direct(pkt, rssi)
        else:
            self._on_flood(pkt, raw, rssi)

    def _cancel_pending_search(self, pkt: P.Packet) -> None:
        if self.mobile_routing and len(pkt.body) >= 4:
            # 宛先が既に応答を返している個別探索がまだ中継待ちなら送信を控える。
            # 送信元の配送状態はここでは変えない。完了判定は _on_ack のみ。
            acked = struct.unpack("!I", pkt.body[:4])[0]
            for key, relay in tuple(self._relays.items()):
                if (key[:2] == (pkt.dest, acked) and relay.pkt.type == P.TYPE_DATA
                        and relay.pkt.dest == pkt.src):
                    relay.timer.cancel()
                    del self._relays[key]
                    self.stats.relay_cancelled += 1

    def _on_direct(self, pkt: P.Packet, rssi: int | None) -> None:
        if pkt.src == self.addr:
            return          # 自分のパケットを次のノードが転送した（_check_hop_ack で処理済み）
        now = self.ctx.now()
        k = self._dkey(pkt)
        self.nodedb.heard(pkt.src, pkt.last_hop, pkt.hops_taken + 1, rssi, now)
        self._observe_packet(pkt, self._rx_q)

        if pkt.dest == self.addr:
            if self._is_seen(k, now):
                # 前の区間が ACK を聞き逃して送り直してきた
                if pkt.type == P.TYPE_DATA:
                    if (pkt.src, pkt.msg_id) in self._delivered:
                        self._send_ack(pkt)         # ACK を返し直す
                    else:
                        self._send_hop_ack(pkt)     # まだ渡せていない（鍵待ちなど）が受け取ってはいる
                return
            self._mark_seen(k)
            if pkt.type == P.TYPE_DATA:
                self._on_data(pkt)
                if (pkt.src, pkt.msg_id) not in self._delivered and not pkt.is_fragment:
                    # 送信元の鍵がなく保留した → ACK は鍵が届いてから。前の区間には受け取ったと知らせる
                    self._send_hop_ack(pkt)
            elif pkt.type == P.TYPE_ACK:
                self._on_ack(pkt)
            elif pkt.type == P.TYPE_NACK:
                self._on_nack(pkt)
            return

        h = pkt.hops_taken
        if h >= len(pkt.path) or pkt.path[h] != self.addr:
            return          # 経路上の自分の番ではない（立ち聞き）
        if self._is_seen(k, now):
            # 前の区間が自分の転送を聞き逃して送り直してきた
            if k in self._hop_waits:
                return          # まだ次の区間を確かめ中 → 自分の再送が前のノードへの返事になる
            self._send_hop_ack(pkt)
            return
        self._mark_seen(k)
        self._forward_direct(pkt, k)

    def _send_hop_ack(self, pkt: P.Packet) -> None:
        """pkt を送ってきた前の区間のノードに「受け取って先へ渡した」と知らせる。"""
        prev = pkt.last_hop
        body = struct.pack("!HIBB", pkt.src, pkt.msg_id, pkt.frag_index, pkt.attempt)
        hack = P.Packet(P.TYPE_HOP_ACK, self.addr, prev, self._next_msg_id(), 0, 0, body,
                        flags=P.FLAG_DIRECT)
        self._tx(hack, TxMeta("hop_ack", MessageKey(pkt.src, pkt.msg_id)))
        self.stats.hop_acks_sent += 1

    def _forward_direct(self, pkt: P.Packet, k: tuple) -> None:
        self._fwd_count[k] = self._fwd_count.get(k, 0) + 1
        if len(self._fwd_count) > self.seen_max:
            self._fwd_count.pop(next(iter(self._fwd_count)))
        out = pkt.forwarded(self._rx_q)       # 経路上の自分の位置に、いま測ったリンク品質を入れる
        meta = self._meta_for(out)
        delay = self.ctx.random().uniform(0, 0.3 * self.slot_time(len(out.encode())))
        self.ctx.call_later(delay, lambda: self._send_tracked(out, meta))
        self.stats.relayed += 1

    @staticmethod
    def _meta_for(pkt: P.Packet) -> TxMeta:
        """集計用: ACK・NACK は「どのメッセージのための送信か」に振り分ける。"""
        if pkt.type in (*P.RECEIPT_TYPES, P.TYPE_NACK) and len(pkt.body) >= 4:
            acked = struct.unpack("!I", pkt.body[:4])[0]
            kind = "ack" if pkt.type in P.RECEIPT_TYPES else "nack"
            return TxMeta(kind, MessageKey(pkt.dest, acked))
        return TxMeta("relay", MessageKey(pkt.src, pkt.msg_id))

    # ── 宛先側: 重複を除いて届け、ACK を返す ────────────────
    def _deliver(self, pkt: P.Packet, plaintext: bytes, rx_q: int | None = None) -> None:
        if pkt.type != P.TYPE_DATA or pkt.dest != self.addr:
            super()._deliver(pkt, plaintext)
            return
        dk = (pkt.src, pkt.msg_id)
        if dk not in self._delivered:
            self._delivered[dk] = self.ctx.now()
            while len(self._delivered) > self.seen_max:
                self._delivered.popitem(last=False)
            super()._deliver(pkt, plaintext)
        if pkt.flags & P.FLAG_WANT_ACK:
            self._send_ack(pkt, rx_q)

    def _send_ack(self, pkt: P.Packet, rx_q: int | None = None) -> None:
        if not self.adaptive_receipts:
            self._issue_ack(pkt, rx_q)
            return
        key = (pkt.src, pkt.msg_id)
        now = self.ctx.now()
        q = self._rx_q if rx_q is None else rx_q
        if now - self._ack_sent.get(key, -1e9) < 2 * self.slot_time(P.MAX_PACKET):
            return
        pending = self._pending_receipts.pop(key, None)
        if pending is not None:
            pending.cancel()
        # 経路指定では直前の局がACKを待っている。直接届いた場合の終端補送も従来どおり。
        if (pkt.is_direct or not pkt.hops_taken or pending is not None or
                len(self._pending_receipts) >= 32 or pkt.attempt):
            self._issue_ack(pkt, q)
            return
        busy = (len(self._pending_receipts) >= 3 or
                sum(0 <= now - t < 60 for t in self._ack_sent.values()) >= 3)
        if busy:
            # 局に報告が集中しているときは回数を増やさず、本文の中継波が過ぎるのを待つ。
            delay = self.ctx.random().uniform(1.4, 3.6)
        else:
            if not self._issue_ack(pkt, q) or not self.hop_retries:
                return
            delay = self.ctx.random().uniform(4.0, 8.0)

        def later():
            if self._pending_receipts.get(key) is not handle:
                return
            del self._pending_receipts[key]
            if self._issue_ack(pkt, q):
                if busy:
                    self.stats.delayed_receipts += 1
                else:
                    self.stats.extra_receipts += 1

        handle = self.ctx.call_later(delay, later)
        self._pending_receipts[key] = handle

    def _ack_base(self, pkt: P.Packet, mid: int, forward: tuple[int, ...]) -> P.Packet:
        if (self.return_receipts and not pkt.is_direct and not pkt.is_fragment
                and 0 < len(forward) <= self.hop_limit):
            # 復路の時刻調整を併用する場合は、移動後に迂回できる余裕を持たせる。
            # 探索を引き継げるのは従来どおり往路または送信元を最近聞いた局だけ。
            hops = min(self.hop_limit, len(forward) + (3 if self.adaptive_receipts else 1))
            return P.Packet(P.TYPE_RETURN_ACK, self.addr, pkt.src, mid, hops, hops,
                            flags=P.extension_flag(hops))
        back = tuple(reversed(forward))
        return P.Packet(P.TYPE_ACK, self.addr, pkt.src, mid, len(back), len(back),
                        flags=P.FLAG_DIRECT | P.extension_flag(len(back)), path=back)

    def _issue_ack(self, pkt: P.Packet, rx_q: int | None) -> bool:
        now = self.ctx.now()
        dk = (pkt.src, pkt.msg_id)
        if now - self._ack_sent.get(dk, -1e9) < 2 * self.slot_time(P.MAX_PACKET):
            return False
        peer = self.nodedb.get(pkt.src)
        if peer is None:
            return False
        self._ack_sent[dk] = now
        if len(self._ack_sent) > self.seen_max:
            self._ack_sent.pop(next(iter(self._ack_sent)))
        # データが通った経路（送信元 → 自分）とリンク品質。最後のリンクは自分が測った値
        # DIRECT を宛先が途中で聞けた場合、未通過の中継局は復路にも学習にも使わない。
        used = pkt.hops_taken if self.route_feedback and pkt.is_direct else len(pkt.path)
        forward = pkt.path[:used]
        last_q = self._rx_q if rx_q is None else rx_q
        quals = pkt.link_q[:used] + (last_q,)
        base = self._ack_base(pkt, self._next_msg_id(), forward)
        acked = struct.pack("!I", pkt.msg_id)
        inner = (acked + bytes([len(forward)])
                 + b"".join(struct.pack("!HB", a, q) for a, q in zip(forward, quals))
                 + bytes([quals[-1]]))
        ack = replace(base, body=acked + self.identity.seal_data(base.aad(), inner, peer.dh_pub))
        self._mark_seen(self._dkey(ack))
        sent = self._send_tracked(ack, TxMeta("ack", MessageKey(pkt.src, pkt.msg_id)))
        self.stats.acks_sent += 1
        return sent

    # ── 送信元側: ACK・NACK ─────────────────────────────────
    def _on_ack(self, pkt: P.Packet) -> None:
        if len(pkt.body) < 4:
            return
        acked = struct.unpack("!I", pkt.body[:4])[0]
        out = self._outgoing.get(acked)
        peer = self.nodedb.get(pkt.src)
        if out is None or out.dest != pkt.src or peer is None:
            return
        try:
            inner = self.identity.open_data(pkt.aad(), pkt.body[4:], peer.dh_pub)
        except CryptoError:
            self.stats.decrypt_failed += 1
            return
        n = inner[4] if len(inner) >= 5 else -1
        if n < 0 or inner[:4] != pkt.body[:4] or len(inner) != 6 + 3 * n:
            self.stats.bad_packet += 1
            return
        entries = [struct.unpack("!HB", inner[5 + 3 * j:8 + 3 * j]) for j in range(n)]
        route = tuple(a for a, _ in entries)
        quals = tuple(q for _, q in entries) + (inner[-1],)
        self._finish_attempt(out)
        del self._outgoing[acked]
        self._observe_chain((self.addr,) + route + (out.dest,), quals)
        if self.relay_recovery:
            self._acked_paths.pop(out.dest, None)
            if len(self._acked_paths) >= self.seen_max and self._acked_paths:
                oldest = next(iter(self._acked_paths))
                self._acked_paths.pop(oldest)
                self._probed_at.pop(oldest, None)
            self._acked_paths[out.dest] = (self.ctx.now(), route)
        self.stats.acked += 1
        self._event("delivered", dest=out.dest, msg_id=acked, hops=len(route) + 1,
                    attempts=out.attempt + 1)

    def _send_nack(self, pkt: P.Packet, broken_next: int) -> None:
        """自分が経路の i 番目で、次へ渡せなかった → 送信元へ知らせる。"""
        i = pkt.hops_taken - 1          # 自分が送ったパケットの hops_taken = 自分の位置 + 1
        back = tuple(reversed(pkt.path[:max(0, i)]))
        mid = self._next_msg_id()
        body = struct.pack("!IBH", pkt.msg_id, NACK_ROUTE_BROKEN, broken_next)
        nack = P.Packet(P.TYPE_NACK, self.addr, pkt.src, mid, len(back), len(back), body,
                        flags=P.FLAG_DIRECT | P.extension_flag(len(back)), path=back)
        self._mark_seen(self._dkey(nack))
        self._send_tracked(nack, TxMeta("nack", MessageKey(pkt.src, pkt.msg_id)))
        self.stats.nacks_sent += 1

    def _on_nack(self, pkt: P.Packet) -> None:
        # NACK は署名していない（偽の NACK でできるのはフラッディングに戻させることだけ）
        if len(pkt.body) < 7:
            return
        acked, _, broken = struct.unpack("!IBH", pkt.body[:7])
        out = self._outgoing.get(acked)
        if out is None:
            return
        if self.mobile_routing:
            # 経路変更後に遅れて届いた、前の道の失敗で現在の試行を潰さない。
            if not out.last_route:
                return
            tail = out.last_route + (out.dest,)
            if (pkt.src, broken) not in zip(tail, tail[1:]):
                return
        self.stats.nacks_received += 1
        self._link_failed(pkt.src, broken)       # 壊れたリンクを避けた経路で送り直す
        self._retry(out)

    # ════════════════════════════════════════════════════════
    #  フラッディング側のフック
    # ════════════════════════════════════════════════════════
    def _recent_neighbors(self) -> int:
        cutoff = self.ctx.now() - 120
        return sum(p.last_direct is not None and p.last_direct >= cutoff
                   for p in self.nodedb.presence.values())

    def _retry_spread(self) -> float:
        """小規模なら既知の局番号順、大きいか未学習なら乱数で再送を分散。単位はスロット。"""
        peers = self.nodedb.nodes
        if 0 < len(peers) <= 5:
            return 6 * sum(a < self.addr for a in peers) + self.ctx.random().uniform(0, 1.5)
        return self.ctx.random().uniform(0, 18)

    def _return_distance(self, pkt: P.Packet) -> int:
        if self._near_target(pkt.dest):
            return 0
        key = (pkt.dest, struct.unpack("!I", pkt.body[:4])[0], pkt.src)
        observation = self._return_distances.get(key)
        if observation and 0 <= self.ctx.now() - observation[1] <= 75:
            return observation[0]
        return P.MAX_UNICAST_HOPS + 1

    def _relay_wait(self, pkt: P.Packet, raw_len: int, rssi: int | None) -> float:
        if pkt.type == P.TYPE_RETURN_ACK:
            d = self._return_distance(pkt)
            rng = self.ctx.random()
            if self.adaptive_receipts:
                # 待機を2〜3枠に短縮する。残りの中継回数に余裕のない局だけ1枠遅らせる。
                tick = rng.randrange(2 if self._recent_neighbors() < 8 else 3)
                rank = int(d > 0 and d >= pkt.hop_limit - 1)
                return ((tick + rank) * 1.05 + rng.uniform(.01, .16)) * self.slot_time(raw_len + P.PATH_ENTRY)
            rank = 0 if d == 0 else 1 if d < pkt.hop_limit - 1 else 2
            tick = rng.randrange(3 if self._recent_neighbors() < 8 else 5)
            return ((tick + rank) * 1.05 + rng.uniform(.01, .17)) * self.slot_time(raw_len + P.PATH_ENTRY)
        if self.municipal_routing and pkt.type in (P.TYPE_DATA, P.TYPE_ANNOUNCE):
            # 宛先を直接聞いた局を先にする。同時に聞いた候補は混み具合に応じて分散。
            # 強すぎる受信（進む距離が小さい）と弱すぎる受信（返信が困難）に少し待ってもらう。
            q = 8 if rssi is None else self.link_quality(rssi)
            offset = 0 if self._near_target(pkt.dest) else 1 + min(3, abs(q - 6) // 5)
            slots = 5 if self._recent_neighbors() >= 8 else 3
            rnd = self.ctx.random()
            if pkt.hop_start > 16 and pkt.type == P.TYPE_DATA and not pkt.is_fragment:
                # 長い探索で全区間の待ち時間が積み上がるのを抑える。遠くまで届いた候補を
                # 1枠優先する。混雑時の初回短縮や、送信時間の上限はこの場合も同じ。
                delay = (rnd.randrange(slots) + min(1, q // 10)) * 1.05 + rnd.uniform(0.01, 0.15)
                return delay * self.slot_time(raw_len + P.PATH_ENTRY)
            delay = (offset + rnd.randrange(slots)) * 1.06 + rnd.uniform(0.01, 0.16)
            guard = (pkt.frag_total - 1) * self.slot_time(P.MAX_PACKET)
            return guard + delay * self.slot_time(raw_len + P.PATH_ENTRY)
        if self.mobile_routing and pkt.type == P.TYPE_DATA and self.role == "CLIENT":
            # 古い隣局数に比べ、上限の決まった待ち枠を使う。最後の断片とも順番を共有。
            return self._slotted_relay_delay(pkt)
        return super()._relay_wait(pkt, raw_len, rssi)

    def _relay_threshold(self, pkt: P.Packet) -> int:
        if self.mobile_routing and pkt.type == P.TYPE_GROUP_DATA:
            # 少人数では、先に送った 1 局が別の枝の先まで届くとは限らない。
            if self._recent_neighbors() <= 3:
                return max(2, self.cancel_threshold)
        return super()._relay_threshold(pkt)

    def _dkey(self, pkt: P.Packet) -> tuple:
        if pkt.type == P.TYPE_ANNOUNCE:
            return (pkt.src, pkt.msg_id, pkt.frag_index, 0)
        return super()._dkey(pkt)

    def _on_duplicate(self, pkt: P.Packet) -> None:
        if self.municipal_routing and pkt.type in (P.TYPE_DATA, P.TYPE_RETURN_ACK):
            pending = self._relays.get(self._dkey(pkt))
            if pending and pkt.last_hop in (pkt.src, pending.pkt.last_hop):
                self.stats.duplicates += 1
                return  # 同じ局からもう一度聞いても、別の中継局が引き継いだ証拠にはならない。
        super()._on_duplicate(pkt)
        if self._carry is not None and (self._is_group_relay(pkt) or pkt.is_carried):
            self._carry.overheard(pkt)
        if pkt.src != self.addr or not self._is_group_relay(pkt):
            return
        k = self._dkey(pkt)
        t = self._bcast_waits.pop(k, None)
        if t is not None:
            t.cancel()          # 隣が中継した = 暗黙の ACK
            self._event("broadcast_relayed", msg_id=k[1])

    def _send_carried(self, pkt: P.Packet) -> None:
        if self.role != "CLIENT" or not self._is_seen(self._dkey(pkt), self.ctx.now()):
            return
        if self._over_relay_budget():
            return
        # 一度だけ近くに手渡す。旧版にも古い区間の品質を教えない。
        out = pkt.relayed_by(self.addr, P.LINK_Q_UNKNOWN).with_attempt(P.GROUP_CARRIED)
        if self._tx(out, TxMeta("relay", MessageKey(pkt.src, pkt.msg_id))):
            self.stats.carried += 1
            self.stats.relayed += 1

    def _over_relay_budget(self) -> bool:
        # legacy の送信予算: 中継を予約する時点で予算の budget_ratio を超えていたら中継しない。
        # priority では送信の直前（ManagedFloodRouter._tx）にすべての送信を確かめる
        if (self.airtime_cap_mode == "legacy"
                and self.budget_used() > self.airtime_budget * self.budget_ratio):
            self.stats.budget_drops += 1
            return True
        return False

    def _do_relay(self, k: tuple) -> None:
        pr = self._relays.get(k)
        if pr is None or pr.pkt.type != P.TYPE_RETURN_ACK:
            return super()._do_relay(k)
        del self._relays[k]
        if self._return_distance(pr.pkt) >= pr.pkt.hop_limit:
            return  # 待機中に往路の情報が古くなった。
        out = pr.pkt.relayed_by(self.addr, pr.q)
        if self._tx(out, self._meta_for(out)):
            self.stats.relayed += 1

    def _maybe_relay(self, pkt: P.Packet, raw_len: int, rssi: int | None) -> None:
        if pkt.type == P.TYPE_RETURN_ACK and (
                self.addr in pkt.path or self._return_distance(pkt) >= pkt.hop_limit):
            return
        if self._over_relay_budget():
            return
        super()._maybe_relay(pkt, raw_len, rssi)
