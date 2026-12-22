# -*- coding: utf-8 -*-
"""短い全体連絡を別の局と出会うまで RAM にだけ保持する実験。無線形式は変更しない。"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable

from . import packet as P
from .core import NodeContext, TimerHandle
from .nodedb import NodeDB, NodeInfo

CAPACITY = 8
LIFETIME = 360.0
QUIET = 60.0
CONTACT = 40.0
Key = tuple[int, int]


@dataclass
class _Item:
    packet: P.Packet       # 復号前の受信パケット
    sender: NodeInfo
    stored: float
    nearby: frozenset[int]
    expiry: TimerHandle
    pending: TimerHandle | None = None


class GroupCarry:
    """既知の別の端末と接触したら、通常の中継と同じ予算で 1 回試す。"""

    def __init__(self, ctx: NodeContext, db: NodeDB, lifetime: float, slot: float,
                 send: Callable[[P.Packet], None], *, checkin: bool = False):
        self.ctx, self.db, self.send = ctx, db, send
        self.checkin = checkin
        self.lifetime = min(lifetime, LIFETIME)
        self.slot = slot
        self.items: OrderedDict[Key, _Item] = OrderedDict()

    def _drop(self, key: Key) -> None:
        item = self.items.pop(key, None)
        if item:
            item.expiry.cancel()
            if item.pending:
                item.pending.cancel()

    def remember(self, pkt: P.Packet) -> None:
        """通常のグループ検証を通過した元のフレームを受け取る。中継分を再び預からない。"""
        sender = self.db.get(pkt.src)
        if (pkt.type != P.TYPE_GROUP_DATA or pkt.dest != P.BROADCAST_ADDR or pkt.src == self.ctx.address
                or pkt.is_fragment or pkt.is_direct or pkt.hops_taken or pkt.path or pkt.hop_limit <= 0
                or pkt.attempt not in (0, 1)
                or sender is None or self.lifetime <= QUIET):
            return
        key = (pkt.src, pkt.msg_id)
        if key in self.items:
            return
        if len(self.items) >= CAPACITY:
            self._drop(next(iter(self.items)))
        now = self.ctx.now()
        nearby = frozenset(a for a, p in self.db.presence.items()
                           if p.last_direct is not None and now - p.last_direct < 120)
        expiry = self.ctx.call_later(self.lifetime, lambda: self._drop(key))
        self.items[key] = _Item(pkt, sender, now, nearby, expiry)
        if self.checkin:
            # 上で直接届いた検証済みの短文だけに絞った。届いた本人の投稿は返さない。
            self.contact(pkt.src)

    def _away(self, item: _Item, now: float) -> bool:
        origin = self.db.presence.get(item.packet.src)
        heard = origin.last_direct if origin else None
        return (QUIET <= now - item.stored < self.lifetime
                and (heard is None or now - heard >= QUIET))

    def contact(self, peer: int) -> None:
        """確認済みの直接の通知。受信当時から近くにいた局への再配布を控える。"""
        now = self.ctx.now()
        node = self.db.get(peer)
        if not self.items or node is None:
            return
        eligible = [(k, item) for k, item in self.items.items()
                    if peer != item.packet.src and peer not in item.nearby
                    and not item.pending and self._away(item, now)]
        if not eligible:
            return
        # 複数人が同じ連絡を持って歩く場合、同時に放送しない。先行した人を聞けば取りやめる。
        if len(self.db.nodes) <= 6:
            rank = sum(a < self.ctx.address and a != peer for a in self.db.nodes) % 3
            delay = (3.2 + 1.3 * rank + self.ctx.random().uniform(0, 0.2)) * self.slot
            step = 3.9 * self.slot
        else:
            delay = self.ctx.random().uniform(4, 10) * self.slot
            step = self.ctx.random().uniform(2.5, 4.0) * self.slot
        for key, item in eligible:
            if now + delay >= item.stored + self.lifetime:
                continue
            if delay > CONTACT:
                break
            item.pending = self.ctx.call_later(delay, lambda k=key: self._forward(k, node, now))
            delay += step

    def _forward(self, key: Key, peer: NodeInfo, contact: float) -> None:
        item = self.items.get(key)
        if item is None:
            return
        self._drop(key)
        now = self.ctx.now()
        if (now - contact <= CONTACT and self._away(item, now)
                and self.db.get(peer.addr) is peer and self.db.get(item.packet.src) is item.sender):
            self.send(item.packet)

    def overheard(self, pkt: P.Packet) -> None:
        """出会った後、同じ投稿の中継を聞いた場合の二重送信を抑える。"""
        key = (pkt.src, pkt.msg_id)
        item = self.items.get(key)
        if item and item.pending:
            self._drop(key)
