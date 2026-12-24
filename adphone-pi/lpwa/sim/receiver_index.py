# -*- coding: utf-8 -*-
"""移動局の無線試験で、感度判定に進む可能性のある受信局だけを列挙する。

位置・電波強度・移動速度は仮想無線だけが使用する。調査対象のルーターに渡さない。
乱数を使わず、最終的な電力・衝突・損失判定は Medium の全件走査と共通。
"""
from __future__ import annotations

import math


class ReceiverIndex:
    INTERVAL = 10

    def __init__(self, medium):
        self.medium = medium
        self.order = {a: i for i, a in enumerate(medium.positions)}
        # 全区間の最大速度から、区画を更新するまでの両端の移動距離の上限を求める。
        speed = max((math.dist(p[1:], q[1:]) / (q[0] - p[0])
                     for track in medium._tracks.values() for p, q in zip(track, track[1:])), default=0.)
        self.pad = speed * self.INTERVAL * 2 + 1e-6
        self.low = math.floor(medium._shadow.minimum if medium.params.sparse_shadow
                              else min(medium._shadow.values(), default=0.))
        self.key = self.settings()
        params = medium.params
        self.floor = params.sensitivity - max(0., 3 * params.fading_sigma_db)
        self.step = max(1., self.radius(0))
        self.span = math.ceil(self.radius(self.low) / self.step)
        self.max_sq = self.radius(self.low)**2
        self.squares = {}
        self.period = None
        self.grid = {}
        self.positions = {}
        self.cache = {}

    def settings(self):
        p = self.medium.params
        return (p.tx_power_dbm, p.sensitivity, p.fading_sigma_db, p.pl0_db, p.path_loss_exponent)

    def radius(self, shadow):
        p = self.medium.params
        metres = p.nominal_range_m(self.floor - p.sensitivity + shadow)
        return max(1., metres) * (1. + 1e-12) + self.pad

    def interferers(self, sender, at, duration, transmissions):
        # An interfering station must be within the sum of the two
        # link ranges. radius() already pads for both endpoints moving over
        # a whole bucket, including the difference between frame midpoints.
        if (duration>2*self.INTERVAL or self.settings()!=self.key or not transmissions
                or self.medium.mask is not None or self.medium.faults is not None):
            return transmissions
        p=self.medium.params
        reach=self.radius(self.low)
        reach+=self.radius(self.low+p.sensitivity-p.interference_margin_db-self.floor)
        xy=self.medium.position_at(sender,at)
        return [tx for tx in transmissions if math.dist(xy,self.medium.position_at(tx.sender,at))<=reach]

    def _refresh(self, period):
        self.period = period
        self.cache.clear()
        self.grid.clear()
        for a in self.order:
            x, y = self.medium.position_at(a, period * self.INTERVAL)
            self.positions[a] = x, y
            self.grid.setdefault((math.floor(x / self.step), math.floor(y / self.step)), []).append(a)

    def candidates(self, sender, at, threshold):
        # 感度よりさらに弱い干渉波はこの絞り込みの対象外。設定変更時も全件走査を使う。
        if (threshold < self.floor or self.settings() != self.key or not math.isfinite(at)
                or self.span > 12):
            return self.medium.positions
        period = math.floor(max(0., at) / self.INTERVAL)
        if period != self.period:
            self._refresh(period)
        if sender in self.cache:
            return self.cache[sender]
        x, y = self.positions[sender]
        col, row = math.floor(x / self.step), math.floor(y / self.step)
        found = []
        for i in range(col - self.span, col + self.span + 1):
            for j in range(row - self.span, row + self.span + 1):
                for b in self.grid.get((i, j), ()):
                    if sender == b:
                        continue
                    u, v = self.positions[b]
                    dist_sq = (x-u)**2 + (y-v)**2
                    if dist_sq > self.max_sq:
                        continue
                    # 遮蔽を弱めに丸める。境界付近は必ず従来の正確な電力判定に渡す。
                    shadow = math.floor(self.medium._shadow[sender, b])
                    if shadow not in self.squares:
                        self.squares[shadow] = self.radius(shadow) ** 2
                    if dist_sq <= self.squares[shadow]:
                        found.append(b)
        # フェージング等の乱数の消費順を保存する。
        found.sort(key=self.order.__getitem__)
        self.cache[sender] = found
        return found
