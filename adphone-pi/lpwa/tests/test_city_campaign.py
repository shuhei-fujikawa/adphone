"""Independent checks of the large-area observer and synthetic propagation."""
from __future__ import annotations

import math
import random
import unittest
from collections import Counter

from mesh.core import TxMeta
from sim.map_campaign import Audit, Peak, execute
from sim.map_access import distance_in_links
from sim.map_trial import city_walker
from sim.radio import Medium, RadioParams, Transmission
from sim.sparse_shadow import SparseShadow


class RegionalMeasurement(unittest.TestCase):
    def test_ward_bounds_do_not_depend_on_aggregate_column_presence(self):
        from sim.map_wards import breakdown
        for name,last in (("wards4096",3840),("wards10000",9375)):
            args = dict(case=name,mode="quiet",seed=1,sf=9,radius=200,interval=240,posts=1,
                        switched=0,desk180=0,directed180=0,ack180=0)
            item = dict(src=last,mid=2,switched=0,desk180=0,directed180=0,ack180=0)
            self.assertEqual(sum(g["posts"] for g in breakdown(args,[item])),1)
            with self.assertRaises(ValueError):
                breakdown(args,[item|dict(src=last+1)])
            with self.assertRaises(ValueError):
                breakdown(args|dict(nodes=5),[item])

    def test_stable_symmetric_and_bounded_shadow_after_eviction(self):
        s, other = SparseShadow(51,3), SparseShadow(52,3)
        first = s[1,2]
        self.assertNotEqual(first,other[1,2])
        self.assertEqual(s[1,2],s[2,1])
        total, sq = 0., 0.
        for a in range(1, 501):
            for b in range(1000, 1300):
                value = s[a,b]
                total += value
                sq += value*value
                self.assertTrue(-9. <= value <= 9.)
        self.assertEqual(s.draw.cache_info().currsize, 131072)
        self.assertEqual(first,s[2,1])
        self.assertAlmostEqual(total/150000,0.,delta=.04)
        self.assertAlmostEqual(math.sqrt(sq/150000),3.,delta=.04)
        with self.assertRaises(ValueError):
            SparseShadow(1, -1.)

    def test_receiver_index_same_receptions_as_full_scan(self):
        rng = random.Random(127)
        coords = {a:(rng.uniform(0,2500),rng.uniform(0,2500)) for a in range(1,129)}
        params = RadioParams(sf=9, sparse_shadow=True, path_loss_exponent=3.7, shadowing_sigma_db=3.)
        params.pl0_db = params.tx_power_dbm-params.sensitivity-37*math.log10(200)
        fast, full = [Medium(coords,params,random.Random(87)) for _ in (0,1)]
        for addr, xy in coords.items():
            track = [(0,*xy),(147,xy[0]+addr,xy[1]-addr),(200,xy[0]+addr,xy[1])]
            for medium in (fast,full):
                medium.set_track(addr,track)
        fast.index_receivers()
        results = Counter()
        for i in range(360):
            at = i*.4
            tx = Transmission(rng.choice(list(coords)), b"x"*149, TxMeta("test"), at, at+.87)
            for medium in (fast,full):
                medium.begin(tx)
            actual = fast.receptions(tx, lambda a:True)
            expected = full.receptions(tx, lambda a:True)
            self.assertEqual(actual,expected)
            results.update(r[2] for r in actual)
            if i%17 == 0:
                self.assertEqual(fast.neighbors(tx.sender,at=at),full.neighbors(tx.sender,at=at))
        self.assertGreater(results["ok"], 50)
        self.assertGreater(results["collision"], 0)

    def test_three_roamers_per_ward_in_both_sizes(self):
        for name, desks in (("wards4096",256), ("wards10000",625)):
            count = Counter((a-1)%desks for a in range(1,desks*15+1) if city_walker(name,a))
            self.assertEqual(len(count),desks)
            self.assertEqual(set(count.values()),{3})
        with self.assertRaises(ValueError):
            city_walker("town10000",1)

    def test_sliding_byte_measure_is_per_station_and_half_open(self):
        high = Peak()
        high.add(1,0.,100)
        high.add(2,1.,95)
        high.add(1,59.99,60)
        high.add(1,60.,85)
        self.assertEqual(high.high,160)
        self.assertEqual(high.total[1],145)

    def test_destination_oracle_matches_plain_bfs(self):
        rng = random.Random(127)
        for sparse in (True,False):
            p = RadioParams(sf=9,sparse_shadow=sparse,shadowing_sigma_db=3.,path_loss_exponent=3.7)
            p.pl0_db = p.tx_power_dbm-p.sensitivity-37*math.log10(200)
            coords = {a:(rng.uniform(0,1550),rng.uniform(0,1550)) for a in range(1,96)}
            m = Medium(coords,p,random.Random(14))
            m.index_receivers()
            reach = p.nominal_range_m(m._receiver_index.low)*(1+1.e-10)
            for source in range(1,22):
                dist = {source:0}
                queue = [source]
                for node in queue:
                    if dist[node] == 8:
                        continue
                    for b in coords:
                        if b not in dist and m.mean_rssi(node,b) >= p.sensitivity:
                            queue.append(b)
                            dist[b] = dist[node]+1
                for dest in (7,20,65,76,82,95):
                    self.assertEqual(distance_in_links(m,source,dest,0,reach),dist.get(dest))

    def test_observer_rejects_broadcast_and_oversize(self):
        for peer, size in ((None,100),(65535,100),(1,191)):
            tx = Transmission(2,bytes(size),TxMeta("test",next_hop=peer),0.,.6)
            with self.assertRaises(ValueError):
                Audit().on_air(tx)

    def test_per_message_rows_include_losses_and_count_ack_only_once(self):
        task = (("walk100","dispatch",131,9,140,240), 1024)
        row, detail = execute(task)
        self.assertEqual(row["posts"],len(detail))
        self.assertEqual(row["switched"],0)
        self.assertEqual(row["all_addr"],0)
        self.assertLessEqual(row["peak_bytes60"],1024)
        self.assertGreater(row["monitor_bytes"],row["other_private_bytes"])
        self.assertGreater(row["other_private_bytes"],0)
        self.assertGreater(len(detail),row["desk180"])
        self.assertGreater(row["desk180"],0)
        self.assertEqual(sum(r["arrival_s"] != "" for r in detail),row["desk180"])
        self.assertEqual(sum(r["ack_s"] != "" for r in detail),row["ack180"])
        self.assertEqual(sum(bool(r["path"]) for r in detail),row["directed180"])
        self.assertEqual((row,detail),execute(task))
