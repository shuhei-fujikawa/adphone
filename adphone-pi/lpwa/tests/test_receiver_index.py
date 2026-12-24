# -*- coding: utf-8 -*-
"""全局の走査を参照実装にして移動中の受信・衝突・乱数消費を照合。"""
import os
import random
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sim.engine import Simulator
from sim.radio import Medium, RadioParams, Transmission


class ReceiverIndexTest(unittest.TestCase):
    def test_targeted_hop_count_matches_full_search_even_with_an_unreachable_target(self):
        positions = {i: (i * 50., 0.) for i in range(1, 20)}
        params = RadioParams(sf=9, shadowing_sigma_db=0, fading_sigma_db=0)
        edges = {frozenset((i, i+1)) for i in range(1, 19)}
        params.pl0_db = params.tx_power_dbm - params.sensitivity - 60.
        sim = Simulator(positions, lambda ctx: SimpleNamespace(start=lambda: None), params, mask=edges)
        sim.medium.index_receivers()
        for alive in (True, False):
            sim.nodes[8].alive = alive
            full = sim.hop_distances(1)
            self.assertEqual((19 in full), alive)
            for target in positions:
                result = sim.hop_distances(1, until=target)
                self.assertEqual(result.get(target), full.get(target))
                if target in full:
                    self.assertLessEqual(max(result.values()), full[target])

    def test_moving_nodes_collisions_backwards_queries_and_random_stream(self):
        rng = random.Random(191)
        order = rng.sample(range(1, 300), 112)
        positions = {a: (rng.uniform(-560, 560), rng.uniform(-550, 550)) for a in order}
        tracks = {}
        for a, (x, y) in list(positions.items())[:90]:
            tracks[a] = [(0, x, y), (30, x+90, y-60), (80, x-40, y+55)]
        p = RadioParams(pl0_db=75, sf=9, fading_sigma_db=2, shadowing_sigma_db=4, packet_error_rate=.1)
        ref, fast = [Medium(positions, p, random.Random(933)) for _ in range(2)]
        for m in (ref, fast):
            for a, track in tracks.items():
                m.set_track(a, track)
        fast.index_receivers()
        tx_count = 0
        for i, t in enumerate([0., 9.99999, 10., 10.001, 42., 29., 80., 91.5]):
            for a in order[::11]:
                for margin in (-20, -6, 0, 3):
                    self.assertEqual(ref.neighbors(a, margin, at=t), fast.neighbors(a, margin, at=t))
            for a in order[:36]:
                tx = Transmission(a, b"t", None, t, t + .3)
                simultaneous = Transmission(order[36+i], b"t", None, t + .15, t + .35)
                for m in (ref, fast):
                    m.begin(tx)
                    m.begin(simultaneous)
                alive = lambda b: b % 9 != 0
                expected = ref.receptions(tx, alive)
                tx_count += len(expected)
                self.assertEqual(expected, fast.receptions(tx, alive))
                self.assertEqual(ref.rng.getstate(), fast.rng.getstate())
        self.assertGreater(tx_count, 100)
        p.pl0_db -= 30
        self.assertEqual(ref.neighbors(order[0]), fast.neighbors(order[0]))
        fast.set_track(order[0], tracks[order[0]])
        self.assertIsNone(fast._receiver_index)

    def test_boundary_both_endpoints_move_at_maximum_speed(self):
        p = RadioParams(sf=9, shadowing_sigma_db=0, fading_sigma_db=0, packet_error_rate=0)
        p.pl0_db = p.tx_power_dbm - p.sensitivity - 60.
        medium = Medium({8: (-60., 0.), 2: (59.9, 0.)}, p, random.Random(1))
        medium.set_track(8, [(0,-60.,0.), (10,-50.,0.)])
        medium.set_track(2, [(0,59.9,0.), (10,49.9,0.)])
        medium.index_receivers()
        self.assertFalse(medium.neighbors(8))
        self.assertEqual(medium.neighbors(8, at=9.9999), [2])
        self.assertEqual(medium.neighbors(2, at=10), [8])

    def test_faint_interference_still_counts_even_outside_the_candidate_set(self):
        p = RadioParams(sf=9, shadowing_sigma_db=0, fading_sigma_db=0, packet_error_rate=0)
        p.pl0_db = p.tx_power_dbm - p.sensitivity - 60.
        m = Medium({1: (-99., 0.), 2: (0., 0.), 3: (125., 0.)}, p, random.Random(1))
        m.index_receivers()
        a = Transmission(1, b"t", None, 1, 2)
        b = Transmission(3, b"t", None, 1, 2)
        m.begin(a)
        m.begin(b)
        self.assertEqual(m.neighbors(2), [1])
        self.assertEqual(m.receptions(a, lambda _: True), [(2, None, "collision")])
