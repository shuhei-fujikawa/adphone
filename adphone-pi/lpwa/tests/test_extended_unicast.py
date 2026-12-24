# -*- coding: utf-8 -*-
"""閉じた試験網での個別通信の拡張。手動時計・固定のテスト鍵のみ。"""
import configparser
from dataclasses import replace
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mesh import packet as P
from mesh.config import SECTION, apply_overrides, load_mesh_config, make_router_factory, save_hop_override
from mesh.identity import DATA_OVERHEAD
from mesh.router import ManagedFloodRouter
from test_mesh_v2 import _Ctx
from test_mobile_routing import _learn, _router
from test_municipal import city, pair


def wide(addr):
    return city(addr, extended_unicast=True, hop_limit=20)


class ExtendedUnicastTest(unittest.TestCase):
    def test_long_range_shorter_queue_keeps_pressure_and_fragment_guards(self):
        a, b = pair(extended_unicast=True, hop_limit=20)
        pkt = P.Packet(P.TYPE_DATA, 1, 22, 13, 20, 20, flags=P.FLAG_EXTENDED)
        self.assertLess(a._relay_wait(pkt, 100, -109), b._relay_wait(replace(pkt, hop_start=16, hop_limit=16), 100, -109))
        frag = P.fragment(pkt, b"q" * 340)[0]
        self.assertGreater(a._relay_wait(frag, len(frag.encode()), -109),
                           (frag.frag_total-1) * a.slot_time(P.MAX_PACKET))
        a._rxlog.add(0, 7.1)
        key = a.send(2, b"report")
        self.assertEqual(P.Packet.decode(a.ctx.sent[-1]).hop_start, 3)
        a._on_e2e_timeout(key.msg_id)
        self.assertEqual(P.Packet.decode(a.ctx.sent[-1]).hop_start, 20)

    def test_getting_a_receipt_over_twenty_relays_and_reusing_the_route(self):
        devices = [wide(i) for i in range(1, 23)]
        sender, target = devices[0], devices[-1]
        _learn(sender, target)
        _learn(target, sender)
        delivered = []
        target.ctx.deliver = delivered.append
        key = sender.send(22, b"z" * (P.max_body(20) - DATA_OVERHEAD))
        raw = sender.ctx.sent[0]
        for i, relay in enumerate(devices[1:-1], 1):
            relay.on_receive(raw, -100)
            relay.ctx.advance(20)
            self.assertEqual(len(relay.ctx.sent), 1)
            raw = relay.ctx.sent[0]
            data = P.Packet.decode(raw)
            self.assertEqual((len(data.path), data.hop_limit, data.last_hop), (i, 20-i, relay.addr))
        self.assertEqual(len(raw), 193)
        target.on_receive(raw, -100)
        self.assertEqual([d.payload for d in delivered], [b"z" * (119 - DATA_OVERHEAD)])
        ack = target.ctx.sent[0]
        self.assertEqual(len(ack), 172)
        for relay in reversed(devices[1:-1]):
            self.assertEqual(P.Packet.decode(ack).next_hop, relay.addr)
            relay.on_receive(ack, -100)
            relay.ctx.advance(1)
            ack = relay.ctx.sent[-1]
            self.assertEqual(len(ack), 172)
        sender.on_receive(ack, -100)
        sender.on_receive(ack, -100)
        self.assertEqual(sender.stats.acked, 1)
        self.assertNotIn(key.msg_id, sender._outgoing)
        sender.send(22, b"next")
        data = P.Packet.decode(sender.ctx.sent[-1])
        self.assertTrue(data.is_direct)
        self.assertEqual(data.path, tuple(range(2, 22)))
        self.assertEqual(data.next_hop, 2)

    def test_extension_requires_opt_in_and_ordinary_small_packets_still_work(self):
        a = wide(1)
        b = city(2)
        _learn(a, b)
        _learn(b, a)
        a.send(2, b"wide")
        for station in (b, _router(3), ManagedFloodRouter(_Ctx(4), announce_interval=None)):
            station.on_receive(a.ctx.sent[0], -101)
            station.ctx.advance(20)
            self.assertEqual(station.stats.bad_packet, 1)
            self.assertFalse(station.ctx.sent)
            self.assertFalse(station._relays)
        a.nodedb.saw(2, 0, direct=True)
        a.send(2, b"near")
        self.assertEqual(P.Packet.decode(a.ctx.sent[-1]).hop_start, 2)
        b.on_receive(a.ctx.sent[-1], -101)
        a.on_receive(b.ctx.sent[-1], -101)
        self.assertEqual(a.stats.acked, 1)

    def test_announce_group_and_key_request_stay_within_normal_limit(self):
        a = wide(1)
        a.send(2, b"unregistered")
        a.send(P.BROADCAST_ADDR, b"everyone")
        a.announce()
        sent = [P.Packet.decode(raw) for raw in a.ctx.sent]
        self.assertEqual([pkt.type for pkt in sent], [P.TYPE_ANNOUNCE, P.TYPE_GROUP_DATA, P.TYPE_ANNOUNCE])
        self.assertTrue(all(p.hop_start == 10 and not p.flags & P.FLAG_EXTENDED for p in sent))

    def test_long_messages_keep_their_fragment_limit_and_no_unsendable_pending_message(self):
        self.assertEqual(P.max_body(20), 119)
        for size, expected in ((936, 20), (937, 19), (1176, 10), (1248, 7)):
            with self.subTest(size=size):
                src, dest = pair(hop_limit=20, extended_unicast=True)
                data = b"x" * (size - DATA_OVERHEAD)
                src.send(2, data)
                self.assertEqual(len(src.ctx.sent), 8)
                inbox = []
                dest.ctx.deliver = inbox.append
                for raw in reversed(src.ctx.sent):
                    p = P.Packet.decode(raw)
                    self.assertEqual(p.hop_start, expected)
                    for i in range(expected):
                        p = p.relayed_by(i+3, 10)
                    self.assertLessEqual(len(p.encode()), P.MAX_PACKET)
                    dest.on_receive(p.encode(), -99)
                self.assertEqual([d.payload for d in inbox], [data])
                self.assertEqual(len(P.Packet.decode(dest.ctx.sent[0]).path), expected)
        a = wide(1)
        with self.assertRaises(P.PacketError):
            a.send(2, b"z" * (1249 - DATA_OVERHEAD))
        self.assertFalse(a.ctx.sent)
        self.assertFalse(a._outgoing)

    def test_short_initial_attempt_can_expand_for_fragmented_message(self):
        a, b = pair(hop_limit=20, extended_unicast=True)
        a.nodedb.saw(2, 0, direct=True)
        key = a.send(2, b"a" * 105)
        a._on_e2e_timeout(key.msg_id)
        packets = list(map(P.Packet.decode, a.ctx.sent))
        self.assertEqual([(p.hop_start, p.attempt) for p in packets], [(2, 0), (20, 1), (20, 1)])
        deliveries = []
        b.ctx.deliver = deliveries.append
        for raw in reversed(a.ctx.sent):
            b.on_receive(raw, -100)
        self.assertEqual(len(deliveries), 1)
        self.assertEqual(b.stats.decrypt_failed, 0)

    def test_malformed_extension_cannot_be_forwarded(self):
        data = P.Packet(P.TYPE_DATA, 1, 2, 32, 20, 20, flags=P.FLAG_EXTENDED)
        for changes in (dict(flags=0), dict(hop_start=21), dict(hop_start=10, hop_limit=10),
                        dict(hop_limit=19), dict(path=(3,)), dict(dest=P.BROADCAST_ADDR),
                        dict(type=P.TYPE_ANNOUNCE), dict(type=P.TYPE_GROUP_DATA),
                        dict(type=P.TYPE_ACK), dict(type=P.TYPE_HOP_ACK), dict(body=b"b" * 120),
                        dict(flags=P.FLAG_EXTENDED | P.FLAG_DIRECT, path=(3,))):
            with self.subTest(changes=changes), self.assertRaises(P.PacketError):
                replace(data, **changes).encode()
        for index, value in ((1, P.TYPE_GROUP_DATA), (10, 19), (11, 21), (12, 0), (13, 1)):
            raw = bytearray(data.encode())
            raw[index] = value
            with self.assertRaises(P.PacketError):
                P.Packet.decode(raw)

    def test_ini_and_persisted_upper_bound(self):
        with self.assertRaises(ValueError):
            city(1, hop_limit=11)
        with self.assertRaises(ValueError):
            _router(1, extended_unicast=True)
        with tempfile.TemporaryDirectory() as state:
            cfg = configparser.ConfigParser()
            cfg[SECTION] = {"own_address": "1", "state_dir": state, "airtime_cap_mode": "priority",
                            "mobile_routing": "municipal", "hop_limit": "7"}
            save_hop_override(state, 20)
            for enabled, expected in (("on", 20), ("off", 7)):
                cfg[SECTION]["extended_unicast"] = enabled
                conf = load_mesh_config(cfg, "setting.ini")
                self.assertEqual(apply_overrides(conf), 7)
                router = make_router_factory(conf)[0](_Ctx(1))
                self.assertEqual(router.hop_limit, expected)
                self.assertEqual(router.max_hop_limit, 20 if enabled == "on" else 10)
            for mobile, extended, hop in (("on", "on", "7"), ("municipal", "off", "11"),
                                          ("municipal", "on", "21"), ("municipal", "on", "-1")):
                cfg[SECTION].update(mobile_routing=mobile, extended_unicast=extended, hop_limit=hop)
                with self.assertRaises(ValueError):
                    load_mesh_config(cfg, "setting.ini")
