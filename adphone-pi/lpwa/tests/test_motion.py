# -*- coding: utf-8 -*-
"""移動による距離、伝搬と干渉。ルーターに位置を教えず仮想無線だけを動かす。"""
from __future__ import annotations

import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sim.engine import Simulator  # noqa: E402
from sim.radio import Medium, RadioParams, Transmission  # noqa: E402


class RadioMotionTest(unittest.TestCase):
    def medium(self, shadow=0.0):
        # 平均が受信感度になる距離を 100 m に固定
        p = RadioParams(sf=9, pl0_db=82, path_loss_exponent=3, shadowing_sigma_db=shadow,
                        fading_sigma_db=0, packet_error_rate=0)
        return Medium({1: (0, 0), 2: (40, 0), 3: (300, 0)}, p, random.Random(5))

    def test_interpolation_boundaries_and_validation(self):
        m = self.medium()
        m.set_track(2, [(0, 40, 0), (10, 20, 20), (20, 30, 50)])
        self.assertEqual(m.position_at(2, -1), (40, 0))
        self.assertEqual(m.position_at(2, 5), (30, 10))
        self.assertEqual(m.position_at(2, 10), (20, 20))
        self.assertEqual(m.position_at(2, 15), (25, 35))
        self.assertEqual(m.position_at(2, 200), (30, 50))
        self.assertEqual(m.position_at(1, 100), (0, 0))
        for track in ([], [(1, 40, 0)], [(0, 41, 0)], [(0, 40, 0), (0, 0, 0)],
                      [(0, 40, 0), (1, math.inf, 0)], [(0, 40, 0), (math.nan, 1, 0)]):
            with self.assertRaises(ValueError):
                m.set_track(2, track)
        with self.assertRaises(ValueError):
            m.set_track(17, [(0, 0, 0)])

    def test_shadow_is_fixed_and_inspection_does_not_change_radio_randomness(self):
        m = self.medium(4)
        start, saved = m.mean_rssi(1, 2), m.rng.getstate()
        m.set_track(2, [(0, 40, 0), (5, 80, 0), (10, 40, 0)])
        self.assertAlmostEqual(m.mean_rssi(2, 1, 5), start - 30 * math.log10(2))
        self.assertEqual(m.mean_rssi(1, 2, 10), start)
        self.assertEqual(m.rng.getstate(), saved)

    def test_delivery_and_hop_distance_change_at_packet_time(self):
        m = self.medium()
        m.set_track(2, [(0, 40, 0), (30, 100, 0), (60, 160, 0)])
        self.assertEqual(m.neighbors(1, at=30), [2])
        self.assertFalse(m.neighbors(1, at=31))
        def rx(t):
            return m.receptions(Transmission(1, b"", None, t, t + 2), lambda _: True)
        self.assertEqual(rx(28)[0][2], "ok")
        self.assertFalse(rx(30))
        from mesh.reliable import ReliableRouter
        sim = Simulator(m.positions, lambda ctx: ReliableRouter(ctx, announce_interval=None), m.params)
        sim.medium = m
        self.assertEqual(sim.hop_distances(1), {1: 0, 2: 1})
        sim.run(61)
        self.assertEqual(sim.hop_distances(1), {1: 0})

    def test_moving_interferer_and_carrier_sense(self):
        m = self.medium()
        m.params.carrier_sense_dbm = m.params.sensitivity
        m.set_track(3, [(0, 300, 0), (120, 60, 0)])
        for at, busy, result in [(0, False, "ok"), (120, True, "collision")]:
            a = Transmission(1, b"", None, at, at + 1)
            b = Transmission(3, b"", None, at, at + 1)
            m.begin(b)
            self.assertEqual(m.channel_busy(2, at + 0.5), busy)
            m.begin(a)
            self.assertEqual(next(e for r, _, e in m.receptions(a, lambda _: True) if r == 2), result)


if __name__ == "__main__":
    unittest.main()
