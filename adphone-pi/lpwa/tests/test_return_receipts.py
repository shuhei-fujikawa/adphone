# -*- coding: utf-8 -*-
"""閉じた試験網での受領通知。往路を聞いていない局に広げない。"""
import configparser
from dataclasses import replace
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mesh import packet as P
from mesh.airtime_cap import TIER_CONTROL, tier_of
from mesh.config import SECTION, load_mesh_config, make_router_factory
from test_mesh_v2 import _Ctx
from test_mobile_routing import _learn, _router
from test_municipal import city, pair


def exchange():
    a, b = pair(return_receipts=True)
    key = a.send(2, b"report")
    data = P.Packet.decode(a.ctx.sent[0])
    b.on_receive(data.relayed_by(3, 9).encode(), -97)
    return a, b, key, data, P.Packet.decode(b.ctx.sent[0])


class ReturnReceiptTest(unittest.TestCase):
    def test_adaptive_return_only_uses_recent_candidates_and_stops_at_hop_limit(self):
        for limit in (2, 7):
            with self.subTest(limit=limit):
                a, b = pair(return_receipts=True, adaptive_receipts=True)
                b.hop_limit = limit
                key = a.send(2, b"report")
                data = P.Packet.decode(a.ctx.sent[0])
                b.on_receive(data.relayed_by(3, 9).encode(), -97)
                reply = P.Packet.decode(b.ctx.sent[0])
                self.assertEqual((reply.type, reply.hop_start), (P.TYPE_RETURN_ACK, min(limit, 4)))
                r = city(4, return_receipts=True, adaptive_receipts=True)
                unheard = city(5, return_receipts=True, adaptive_receipts=True)
                r.on_receive(data.encode(), -96)
                for node in (r, unheard):
                    node.on_receive(reply.encode(), -97)
                    node.ctx.advance(10)
                self.assertEqual(len(r.ctx.sent), 1)
                self.assertFalse(unheard.ctx.sent)
                b.ctx.advance(8.1)
                self.assertEqual(len(b.ctx.sent), 2)
                a.on_receive(r.ctx.sent[0], -94)
                a.on_receive(b.ctx.sent[1], -97)
                self.assertNotIn(key.msg_id, a._outgoing)
                self.assertEqual(a.stats.acked, 1)

    def test_station_not_on_the_original_route_can_help_once(self):
        a, b, key, data, ack = exchange()
        self.assertEqual(ack.type, P.TYPE_RETURN_ACK)
        self.assertEqual((ack.path, ack.hop_limit, ack.hop_start), ((), 2, 2))
        self.assertEqual(tier_of(ack, 4), TIER_CONTROL)
        relay = city(4, return_receipts=True)
        relay.on_receive(data.encode(), -99)
        self.assertTrue(relay._relays)
        relay.on_receive(ack.encode(), -94)
        relay.on_receive(ack.encode(), -94)
        relay.ctx.advance(15)
        self.assertEqual(len(relay.ctx.sent), 1)
        reply = P.Packet.decode(relay.ctx.sent[0])
        self.assertEqual((reply.path, reply.hop_limit), ((4,), 1))
        self.assertEqual(relay._meta_for(reply).kind, "ack")
        for _ in range(2):
            a.on_receive(reply.encode(), -91)
        self.assertEqual(a.stats.acked, 1)
        self.assertNotIn(key.msg_id, a._outgoing)
        self.assertIsNotNone(a.links.quality(3, 2, 0))

    def test_unknown_stale_and_prior_relays_do_not_participate(self):
        _, _, _, data, ack = exchange()
        for condition in ("unheard", "old", "self", "too_far", "different_message"):
            with self.subTest(condition=condition):
                r = city(4, return_receipts=True)
                pkt = ack
                if condition == "old":
                    r._on_copy(data, -97)
                    r.ctx.advance(76)
                if condition == "self":
                    r._on_copy(data, -97)
                    pkt = ack.relayed_by(4)
                if condition == "too_far":
                    r._on_copy(data.relayed_by(5).relayed_by(6), -97)
                if condition == "different_message":
                    r._on_copy(replace(data, msg_id=11+data.msg_id), -97)
                r.on_receive(pkt.encode(), -99)
                r.ctx.advance(12)
                self.assertFalse(r.ctx.sent)
                self.assertFalse(r._relays)

    def test_expired_while_waiting(self):
        _, _, _, data, ack = exchange()
        r = city(4, return_receipts=True)
        r._on_copy(data, -100)
        r.ctx.advance(74.9999)
        r.on_receive(ack.encode(), -100)
        self.assertTrue(r._relays)
        r.ctx.advance(20)
        self.assertFalse(r.ctx.sent)

    def test_no_transition_to_received_without_a_valid_reply(self):
        a, _, key, _, ack = exchange()
        unrelated, _ = pair(return_receipts=True)
        unrelated.on_receive(ack.encode(), -90)
        self.assertEqual(unrelated.stats.acked, 0)
        # 無関係な通信による送達表示を防ぐ。
        a.on_receive(replace(ack, src=3).encode(), -90)
        self.assertIn(key.msg_id, a._outgoing)
        a.on_receive(ack.encode(), -90)
        self.assertEqual(a.stats.acked, 1)

    def test_opt_in_and_packet_shape(self):
        _, _, _, _, ack = exchange()
        for r in (city(4), _router(4)):
            r.on_receive(ack.encode(), -94)
            self.assertEqual(r.stats.bad_packet, 1)
            self.assertFalse(r._relays)
        for bad in (dict(flags=P.FLAG_DIRECT), dict(dest=P.BROADCAST_ADDR),
                    dict(hop_limit=0), dict(body=b"x"), dict(flags=P.FLAG_EXTENDED),
                    dict(body=b"x"*38), dict(body=b"x"*47)):
            with self.subTest(change=bad), self.assertRaises(P.PacketError):
                replace(ack, **bad).encode()

    def test_config(self):
        with tempfile.TemporaryDirectory() as state:
            ini = configparser.ConfigParser()
            ini[SECTION] = dict(own_address="1", state_dir=state, return_receipts="on",
                                airtime_cap_mode="priority", mobile_routing="municipal")
            cfg = load_mesh_config(ini, "setting.ini")
            create, _, _ = make_router_factory(cfg)
            self.assertTrue(create(_Ctx(1)).return_receipts)
            ini[SECTION]["mobile_routing"] = "on"
            with self.assertRaises(ValueError):
                load_mesh_config(ini, "setting.ini")
        with self.assertRaises(ValueError):
            _router(1, return_receipts=True)

    def test_memory_bounded_and_not_retained_by_default(self):
        _, _, _, data, _ = exchange()
        r = city(4, return_receipts=True)
        normal = city(5)
        for i in range(1, 1051):
            copy = replace(data, msg_id=i)
            r._on_copy(copy, -99)
            normal._on_copy(copy, -99)
        self.assertFalse(normal._return_distances)
        self.assertEqual(len(r._return_distances), 1024)
        self.assertNotIn((1, 1, 2), r._return_distances)

    def test_direct_or_fragmented_data_keeps_existing_reply(self):
        a, b, _, data, _ = exchange()
        for p, path in ((data, ()), (replace(data, flags=P.FLAG_DIRECT), (3,)),
                        (replace(data, flags=P.FLAG_FRAGMENT), (3,))):
            self.assertEqual(b._ack_base(p, 1, path).type, P.TYPE_ACK)

    def test_twenty_relays_in_both_directions(self):
        devices = [city(i, extended_unicast=True, hop_limit=20, return_receipts=True)
                   for i in range(1, 23)]
        a, b = devices[0], devices[-1]
        _learn(a, b)
        _learn(b, a)
        a.send(22, b"check")
        raw = a.ctx.sent[0]
        for r in devices[1:-1]:
            r.on_receive(raw, -101)
            r.ctx.advance(20)
            raw = r.ctx.sent[0]
        b.on_receive(raw, -101)
        ack = b.ctx.sent[0]
        self.assertEqual(P.Packet.decode(ack).type, P.TYPE_RETURN_ACK)
        for r in reversed(devices[1:-1]):
            r.on_receive(ack, -101)
            r.ctx.advance(20)
            self.assertEqual(len(r.ctx.sent), 2)
            ack = r.ctx.sent[-1]
        self.assertEqual(len(ack), 172)
        self.assertEqual(P.Packet.decode(ack).hop_limit, 0)
        a.on_receive(ack, -101)
        self.assertEqual(a.stats.acked, 1)
