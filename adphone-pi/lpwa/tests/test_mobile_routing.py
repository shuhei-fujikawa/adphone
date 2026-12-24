# -*- coding: utf-8 -*-
"""送信中の経路交代と携帯局の中継。"""
from __future__ import annotations

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mesh import packet as P  # noqa: E402
from mesh.core import TxMeta  # noqa: E402
from mesh.identity import AnnounceInfo, Identity  # noqa: E402
from mesh.reliable import ReliableRouter, mobile_quality  # noqa: E402
from test_mesh_v2 import _Ctx  # noqa: E402


class RouteChangeTest(unittest.TestCase):
    def test_late_tail_cannot_complete_a_different_attempt(self):
        base = P.Packet(P.TYPE_DATA, 1, 5, 11, 3, 3)
        first = P.fragment(base, b"A" * 200)
        retry = P.fragment(base.with_attempt(1), b"B" * 200)
        assembly = P.Reassembler()
        self.assertIsNone(assembly.add(first[1], 0))
        self.assertIsNone(assembly.add(retry[0], 4))
        self.assertEqual(assembly.add(retry[1], 5), b"B" * 200)
        self.assertEqual(assembly.add(first[0], 6), b"A" * 200)

    def test_identical_group_retry_can_supply_missing_fragment(self):
        base = P.Packet(P.TYPE_GROUP_DATA, 1, P.BROADCAST_ADDR, 11, 3, 3)
        chunks = P.fragment(base, b"A" * 200)
        assembly = P.Reassembler()
        self.assertIsNone(assembly.add(chunks[0], 0))
        self.assertEqual(assembly.add(chunks[1].with_attempt(1), 5), b"A" * 200)


def _router(addr, **options):
    ctx = _Ctx(addr)
    # テストの各局に別の固定鍵を使い、運用中のファイルに触れない。
    # 実験用の固定データ。既存の小規模試験の値を維持し、局番号256以上にも対応する。
    fixture = bytes([addr]) * 64 if addr < 256 else (bytes([0, 1]) + addr.to_bytes(2, "big")) * 16
    defaults = dict(identity=Identity.from_seed(fixture),
                    group_key=bytes(range(32)), announce_interval=None, sf=9)
    defaults.update(options)
    return ReliableRouter(ctx, **defaults)


def _learn(receiver, sender):
    pair = sender.identity
    receiver.nodedb.learn(sender.addr, AnnounceInfo(pair.ed_pub, pair.dh_pub, sender.role, ""), 0)


class PortableTest(unittest.TestCase):
    def test_aging_picks_the_fresh_path_without_changing_link_observations(self):
        for enabled in (False, True):
            r = _router(1, mobile_routing=enabled)
            for a, b in ((1, 2), (2, 5)):
                r.links.observe(a, b, 12, 0)
            for a, b in ((1, 3), (3, 5)):
                r.links.observe(a, b, 7, 65)
            r.ctx.advance(66)
            self.assertEqual(r.route_for(5), (3,) if enabled else (2,))
            self.assertEqual(r.links.quality(1, 2, 66), 12)
            r.ctx.advance(92)
            self.assertEqual(r.route_for(5), None if enabled else (2,))
        self.assertIsNone(mobile_quality(40, 91))
        self.assertEqual(mobile_quality(8, 0), 8)

    def test_same_failed_path_is_not_immediately_reused(self):
        r = _router(1, mobile_routing=True)
        _learn(r, _router(5))
        r.links.observe(1, 5, 30, 0)
        k = r.send(5, b"short")
        self.assertTrue(P.Packet.decode(r.ctx.sent[-1]).is_direct)
        r._on_e2e_timeout(k.msg_id)
        self.assertFalse(P.Packet.decode(r.ctx.sent[-1]).is_direct)
        self.assertFalse(r._hop_waits)
        self.assertEqual(r.stats.retries, 1)

    def test_failure_on_old_branch_does_not_cancel_new_attempt(self):
        r = _router(1, mobile_routing=True)
        _learn(r, _router(5))
        for a, b in ((1, 2), (2, 5), (1, 3), (3, 5)):
            r.links.observe(a, b, 12, 0)
        k = r.send(5, b"test")
        self.assertEqual(r._outgoing[k.msg_id].last_route, (2,))
        nack = P.Packet(P.TYPE_NACK, 2, 1, 17, 0, 0, struct.pack("!IBH", k.msg_id, 1, 5),
                        flags=P.FLAG_DIRECT)
        r._on_nack(nack)
        self.assertEqual(r._outgoing[k.msg_id].last_route, (3,))
        r._on_nack(nack)
        self.assertEqual(r.stats.retries, 1)
        self.assertEqual(r.stats.nacks_received, 1)

    def test_one_other_forwarder_does_not_close_a_sparse_branch(self):
        src, r = _router(1), _router(3, mobile_routing=True)
        _learn(r, src)
        src.send(P.BROADCAST_ADDR, b"all")
        pkt = P.Packet.decode(src.ctx.sent[0])
        r.on_receive(pkt.encode(), -110)
        key = r._dkey(pkt)
        due = r._relays[key].timer.at
        r.on_receive(pkt.with_attempt(1).encode(), -110)
        for _ in range(2):
            r.on_receive(pkt.relayed_by(2).encode(), -110)
        self.assertEqual(r._relays[key].timer.at, due)
        self.assertEqual(r._relays[key].dups, 1)
        r.on_receive(pkt.relayed_by(4).encode(), -110)
        self.assertNotIn(key, r._relays)

    def test_dense_area_and_stale_presence_are_distinct(self):
        r = _router(3, mobile_routing=True)
        pkt = P.Packet(P.TYPE_GROUP_DATA, 1, P.BROADCAST_ADDR, 11, 3, 3)
        for peer in (1, 2, 4, 5):
            r.nodedb.saw(peer, 0, True)
        self.assertEqual(r._relay_threshold(pkt), 1)
        r.ctx.advance(121)
        r.nodedb.saw(1, 121, False)
        self.assertEqual(r._relay_threshold(pkt), 2)
        self.assertEqual(r._recent_neighbors(), 0)

    def test_silence_preserves_backoff_and_one_retry_is_not_an_ack(self):
        waits = []
        for heard in (False, True):
            r = _router(1, mobile_routing=True, max_attempts=2)
            _learn(r, _router(5))
            if heard:
                r.nodedb.saw(2, 0, True)
            key = r.send(5, b"one")
            waits.append(r._outgoing[key.msg_id].timer.at)
            r.ctx.advance(100)
            r.ctx.advance(1000)
            self.assertEqual((r.stats.send_failed, r.stats.retries, r.stats.acked), (1, 1, 0))
        self.assertGreater(waits[0], waits[1])

    def test_overheard_ack_cancels_only_the_matching_pending_data(self):
        r = _router(3, mobile_routing=True)
        for mid in (10, 11):
            r.on_receive(P.Packet(P.TYPE_DATA, 1, 5, mid, 3, 3).encode(), -110)
        for addr, count in ((2, 2), (5, 1)):
            ack = P.Packet(P.TYPE_ACK, addr, 1, 18, 0, 0, struct.pack("!I", 10),
                           flags=P.FLAG_DIRECT)
            r.on_receive(ack.encode(), -110)
            self.assertEqual(len(r._relays), count)
            self.assertEqual(r.stats.acked, 0)
        r.ctx.advance(20)
        self.assertEqual([P.Packet.decode(raw).msg_id for raw in r.ctx.sent], [11])


class PacingTest(unittest.TestCase):
    def setUp(self):
        self.r = _router(3, mobile_routing=True, mobile_pacing=True, airtime_cap_mode="priority")
        _learn(self.r, _router(2))
        self.pkt = P.Packet(P.TYPE_GROUP_DATA, 1, P.BROADCAST_ADDR, 40, 3, 3, b"test")
        self.other = self.pkt.relayed_by(2)
        self.relay = self.pkt.relayed_by(3)
        for a in (1, 2, 4, 5):
            self.r.nodedb.saw(a, 0, True)

    def test_requires_another_relay_five_recent_neighbors_and_high_demand(self):
        r = self.r
        r._airlog.add(0, 24.0)
        r._on_copy(self.relay.relayed_by(2), -105)
        r._on_copy(self.other.with_attempt(P.GROUP_CARRIED), -105)
        self.assertIsNone(r._other_relay_at)
        self.assertTrue(r._tx(self.relay, TxMeta("relay")))
        r._on_copy(self.other, -105)
        self.assertTrue(r._tx(self.relay, TxMeta("relay")))
        r.nodedb.saw(6, 0, True)
        self.assertFalse(r._tx(self.relay, TxMeta("relay")))
        self.assertEqual(r.stats.paced_relays, 1)
        self.assertEqual(r.stats.cap_drops_relay, 0)
        r.ctx.advance(121)
        for a in (1, 2, 4, 5, 6):
            r.nodedb.saw(a, 121, True)
        self.assertTrue(r._tx(self.relay, TxMeta("relay")))
        r.ctx.advance(190)
        for a in (1, 2, 4, 5, 6):
            r.nodedb.saw(a, 311, True)
        r._on_copy(self.other, -105)
        self.assertTrue(r._tx(self.relay, TxMeta("relay")))

    def test_own_ack_direct_and_fragmented_transmissions_keep_original_limits(self):
        r = self.r
        r.nodedb.saw(6, 0, True)
        r._on_copy(self.other, -105)
        r._airlog.add(0, 25.0)
        r.send(P.BROADCAST_ADDR, b"own")
        self.assertEqual(len(r.ctx.sent), 1)
        for pkt in (P.Packet(P.TYPE_ACK, 1, 5, 31, 0, 0),
                    P.Packet(P.TYPE_DATA, 1, 5, 32, 0, 0, b"body", P.FLAG_DIRECT),
                    P.fragment(self.pkt, b"x" * 201)[0].relayed_by(3)):
            self.assertTrue(r._tx(pkt, TxMeta("relay")))
        self.assertEqual(r.stats.paced_relays, 0)
        with self.assertRaisesRegex(ValueError, "mobile_routing"):
            _router(3, mobile_pacing=True)


class CarryTest(unittest.TestCase):
    @staticmethod
    def _site(**overrides):
        opts = {"mobile_routing": True, "group_carry": True, "airtime_cap_mode": "priority"}
        opts.update(overrides)
        src, carrier, dst = _router(1), _router(2, **opts), _router(5)
        for a, b in ((carrier, src), (carrier, dst), (dst, src), (dst, carrier)):
            _learn(a, b)
        return src, carrier, dst

    @staticmethod
    def _submit(src, carrier, payload=b"notice"):
        src.send(P.BROADCAST_ADDR, payload)
        for raw in src.ctx.sent:
            carrier.on_receive(raw, -114)
        src.ctx.sent.clear()

    @staticmethod
    def _notify(carrier, peer):
        peer.announce()
        carrier.on_receive(peer.ctx.sent[-1], -118)

    @staticmethod
    def _carried(carrier):
        return [raw for raw in carrier.ctx.sent if P.Packet.decode(raw).is_carried]

    def test_verified_direct_contact_only_once_and_without_stale_route_learning(self):
        src, r, dst = self._site()
        self._submit(src, r)
        self.assertEqual(len(r._carry.items), 1)
        original = next(iter(r._carry.items.values())).packet
        self.assertNotEqual(original.body, b"notice")
        r.ctx.advance(100)
        self._notify(r, dst)
        self._notify(r, dst)
        r.ctx.advance(20)
        self.assertFalse(r._carry.items)
        raw, = self._carried(r)
        copy = P.Packet.decode(raw)
        self.assertEqual((copy.msg_id, copy.body, copy.hop_limit), (original.msg_id, original.body, 2))
        self.assertEqual((copy.last_hop, copy.link_q), (2, (P.LINK_Q_UNKNOWN,)))
        delivered = []
        dst.ctx.deliver = delivered.append
        dst.on_receive(raw, -111)
        dst.on_receive(raw, -111)
        self.assertEqual([d.payload for d in delivered], [b"notice"])
        self.assertNotIn(1, dst.nodedb.presence)
        self.assertIsNone(dst.links.quality(1, 2, 0))
        self.assertIsNotNone(dst.links.quality(2, 5, 0))
        self.assertFalse(dst._relays)
        self.assertEqual(dst.stats.acked, 0)
        self._notify(r, dst)
        r.ctx.advance(20)
        self.assertEqual(r.stats.carried, 1)

    def test_direct_group_contact_is_optional_and_cannot_bounce(self):
        for enabled in (True, False):
            src, r, dst = self._site(carry_checkin=enabled)
            self._submit(src, r)
            r.ctx.advance(120)
            self._submit(dst, r)
            r.ctx.advance(20)
            self.assertEqual([P.Packet.decode(raw).src for raw in self._carried(r)], [1] if enabled else [])
            self.assertEqual(len(r._carry.items), 1 if enabled else 2)
        with self.assertRaisesRegex(ValueError, "group_carry"):
            _router(2, mobile_routing=True, carry_checkin=True)

    def test_late_timer_cannot_send_after_the_contact_window(self):
        src, r, dst = self._site(carry_checkin=True)
        self._submit(src, r)
        r.ctx.advance(120)
        self._submit(dst, r)
        r.ctx.advance(45)  # タイマー処理自体が 45 秒遅れた
        self.assertFalse(self._carried(r))

    def test_group_contact_ignores_bad_indirect_carried_and_fragmented_copies(self):
        src, r, dst = self._site(carry_checkin=True)
        self._submit(src, r)
        r.ctx.advance(120)
        self._submit(dst, r, b"L" * 100)
        for n in range(3):
            dst.send(P.BROADCAST_ADDR, b"meeting")
            pkt = P.Packet.decode(dst.ctx.sent[-1])
            if n == 0:
                broken = bytearray(pkt.encode())
                broken[-1] ^= 1
                r.on_receive(bytes(broken), -105)
            else:
                pkt = pkt.relayed_by(3)
                r.on_receive((pkt if n == 1 else pkt.with_attempt(P.GROUP_CARRIED)).encode(), -105)
        r.ctx.advance(20)
        self.assertEqual(len(r._carry.items), 1)
        self.assertFalse(self._carried(r))

    def test_no_cache_for_fragments_relayed_copies_or_unverified_messages(self):
        src, r, dst = self._site()
        self._submit(src, r, b"L" * 100)
        self.assertFalse(r._carry.items)
        src.send(P.BROADCAST_ADDR, b"one hop")
        pkt = P.Packet.decode(src.ctx.sent[0])
        r.on_receive(pkt.relayed_by(4).encode(), -100)
        self.assertFalse(r._carry.items)
        src.send(P.BROADCAST_ADDR, b"other")
        bad = bytearray(src.ctx.sent[-1])
        bad[-1] ^= 1
        r.on_receive(bytes(bad), -115)
        self.assertFalse(r._carry.items)
        self.assertEqual(r.stats.bad_signature, 1)
        unknown = _router(8)
        self._submit(unknown, r)
        self.assertFalse(r._carry.items)
        self._notify(r, unknown)
        self.assertFalse(r._carry.items)

    def test_cache_capacity_expiry_and_prior_neighbors(self):
        src, r, dst = self._site()
        self._notify(r, dst)
        for i in range(12):
            self._submit(src, r, bytes([i]))
        self.assertEqual(len(r._carry.items), 8)
        r.ctx.advance(131)
        self._notify(r, dst)
        r.ctx.advance(51)
        self.assertFalse(self._carried(r))
        r.ctx.advance(180)
        self.assertFalse(r._carry.items)
        self._notify(r, dst)
        r.ctx.advance(15)
        self.assertFalse(self._carried(r))

    def test_no_handoff_for_indirect_unknown_or_conflicting_announcement(self):
        src, r, dst = self._site()
        self._submit(src, r)
        r.ctx.advance(80)
        dst.announce()
        r.on_receive(P.Packet.decode(dst.ctx.sent[-1]).relayed_by(7).encode(), -114)
        self._notify(r, _router(6))
        impostor = _router(5, identity=Identity.from_seed(b"X" * 64))
        impostor._boot_id = 1234
        self._notify(r, impostor)
        self.assertEqual(r.stats.key_conflicts, 1)
        r.ctx.advance(30)
        self.assertFalse(self._carried(r))

    def test_causes_no_extra_transmit_when_sender_returns_or_peer_is_forgotten(self):
        for condition in ("origin", "forget", "overheard"):
            src, r, dst = self._site()
            self._submit(src, r)
            r.ctx.advance(90)
            self._notify(r, dst)
            if condition == "origin":
                self._notify(r, src)
            elif condition == "forget":
                r.nodedb.forget(dst.addr)
                _learn(r, dst)
            else:
                item = next(iter(r._carry.items.values()))
                r.on_receive(item.packet.relayed_by(3).with_attempt(P.GROUP_CARRIED).encode(), -114)
            r.ctx.advance(30)
            self.assertFalse(self._carried(r), condition)

    def test_airtime_limit_and_silent_role_apply_at_transmit_time(self):
        for opts in (dict(airtime_budget=0.1), dict(airtime_budget=0.1, airtime_cap_mode="legacy"),
                     dict(role="CLIENT_MUTE"), dict(group_carry=False)):
            src, r, dst = self._site(**opts)
            self._submit(src, r)
            r.ctx.advance(100)
            self._notify(r, dst)
            r.ctx.advance(30)
            self.assertFalse(self._carried(r))
        with self.assertRaisesRegex(ValueError, "mobile_routing"):
            _router(2, group_carry=True)


if __name__ == "__main__":
    unittest.main()
