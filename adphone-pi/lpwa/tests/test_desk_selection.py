# -*- coding: utf-8 -*-
"""地区の受付候補。あらかじめ登録した局からの正しい通知だけを表示対象にする。"""
import configparser
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from analysis.municipal import actual_posts
from mesh import packet as P
from mesh.config import SECTION, load_mesh_config, make_router_factory
from mesh.gateway import MeshGateway
from mesh.store import Store
from sim.municipal import DeskSelection, WORKLOADS, plan
from test_mesh_v2 import _Ctx
from test_mobile_routing import _learn
from test_municipal import city


class DeskSelectionTest(unittest.TestCase):
    def setUp(self):
        self.a = city(1)
        self.primary = city(985, station_announce_sec=120, station_announce_hops=2)
        self.nearby = city(986, station_announce_sec=120, station_announce_hops=2)
        for r in (self.primary, self.nearby):
            _learn(self.a, r)
        self.a.prepare_stations((985, 986))

    @staticmethod
    def announce(sender, *path):
        sender._periodic_announce()
        pkt = P.Packet.decode(sender.ctx.sent[-1])
        for a in path:
            pkt = pkt.relayed_by(a, 10)
        return pkt.encode()

    def test_home_first_and_no_automatic_switch(self):
        self.a.on_receive(self.announce(self.primary, 14, 17), -98)
        self.a.ctx.advance(100)
        self.a.on_receive(self.announce(self.nearby), -98)
        self.assertEqual(self.a.station_signal(), (985, 100, 2))
        self.a.ctx.advance(20.1)
        self.assertEqual(self.a.station_signal(), (986, 21, 0))
        self.a.send(985, b"report")
        self.assertEqual(P.Packet.decode(self.a.ctx.sent[-1]).dest, 985)
        self.a.ctx.advance(101)
        self.assertIsNone(self.a.station_signal())

    def test_unregistered_or_non_designated_announcement_does_not_count(self):
        unknown = city(987, station_announce_sec=120, station_announce_hops=2)
        self.a.prepare_stations((985, 987))
        for i in range(2):
            self.a.on_receive(self.announce(unknown), -97)
        self.a.on_receive(self.announce(self.nearby), -96)
        self.assertIsNotNone(self.a.nodedb.get(987))
        self.assertIsNone(self.a.station_signal())

    def test_restrict_announcement_not_explicit_requests_or_data(self):
        r = self.primary
        before = r._last_bcast_announce
        self.assertEqual(P.Packet.decode(self.announce(r)).hop_start, 2)
        self.assertEqual(r._last_bcast_announce, before)
        r.announce()
        self.assertEqual(P.Packet.decode(r.ctx.sent[-1]).hop_start, 7)
        r.send(71, b"test")
        request = P.Packet.decode(r.ctx.sent[-1])
        self.assertEqual((request.dest, request.hop_start), (71, 7))

    def test_more_than_two_relays_and_directed_key_requests_are_not_hints(self):
        self.nearby.announce()
        pkt = P.Packet.decode(self.nearby.ctx.sent[-1])
        self.a.on_receive(pkt.relayed_by(7).relayed_by(8).relayed_by(9).encode(), -88)
        self.nearby.send(77, b"test")
        self.a.on_receive(self.nearby.ctx.sent[-1], -96)
        self.assertIsNone(self.a.station_signal())

    def test_hint_in_first_directory_page_only_when_recent(self):
        s = Store(":memory:")
        self.addCleanup(s.close)
        gateway = MeshGateway(self.a.ctx, self.a, s, lambda _: None,
                              info={"contact_stations": (985, 986)})
        self.a.on_receive(self.announce(self.nearby, 3), -98)
        frame = next(gateway._node_frames(89))
        self.assertEqual(json.loads(frame.payload)["signal"], [986, 0, 1])
        self.assertIsInstance(json.loads(next(gateway._node_frames(0)).payload), list)
        self.a.ctx.advance(121)
        self.assertNotIn("signal", json.loads(next(gateway._node_frames(90)).payload))

    def test_choice_is_only_between_preassigned_desks(self):
        c = WORKLOADS["city_choice"]
        selector = DeskSelection(c)
        self.assertEqual(len(selector.stations), 16)
        _, posts = plan(c, 55001)
        p = next(p for p in posts if p.target == 985)
        self.a.on_receive(self.announce(self.nearby, 12), -96)
        selector.observe(self.a, p)
        self.assertEqual(selector.resolve(p).target, 986)
        row = {k: str(v) for k, v in selector.decisions[p.seq].items()}
        row["target"] = "986"
        self.assertEqual(actual_posts(c.name, [p], [row])[0].target, 986)
        for invalid in (dict(target="984"), dict(hint_age_s="111"), dict(hint_hops="3"),
                        dict(target="800", hint="800"), dict(home="990")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                actual_posts(c.name, [p], [{**row, **invalid}])
        self.a.ctx.advance(111)
        selector.observe(self.a, p)
        self.assertEqual(selector.resolve(p), p)

    def test_limited_desk_configuration_requires_announcement_interval(self):
        with tempfile.TemporaryDirectory() as state:
            cfg = configparser.ConfigParser()
            cfg[SECTION] = dict(own_address="986", state_dir=state, mobile_routing="municipal",
                                airtime_cap_mode="priority", station_announce_hops="2")
            with self.assertRaises(ValueError):
                load_mesh_config(cfg, "setting.ini")
            cfg[SECTION]["station_announce_sec"] = "120"
            conf = load_mesh_config(cfg, "setting.ini")
            node = make_router_factory(conf)[0](_Ctx(986))
            self.assertEqual(node.station_announce_hops, 2)
            for invalid in ("-1", "11"):
                cfg[SECTION]["station_announce_hops"] = invalid
                with self.assertRaises(ValueError):
                    load_mesh_config(cfg, "setting.ini")
