# -*- coding: utf-8 -*-
"""市街地試験の受領通知。終端での検証と送信上限を通常の経路で通す。"""
import configparser
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mesh import packet as P
from mesh.config import SECTION, load_mesh_config
from test_mobile_routing import _router
from test_municipal import city, pair


class AdaptiveReceiptsTest(unittest.TestCase):
    def submit(self, busy=False, **options):
        a, b = pair(adaptive_receipts=True, **options)
        if busy:
            b._ack_sent.update({(i, 1): 0 for i in (7, 8, 9)})
        key = a.send(2, b"report")
        pkt = P.Packet.decode(a.ctx.sent[0]).relayed_by(3, 9)
        b.on_receive(pkt.encode(), -99)
        return a, b, pkt, key

    def test_delayed_response_captures_the_original_link_quality_and_recipient(self):
        a, b, pkt, key = self.submit(True)
        self.assertFalse(b.ctx.sent)
        self.assertEqual(len(b._pending_receipts), 1)
        b.ctx.advance(1)
        self.assertFalse(b.ctx.sent)
        b._rx_q = 0
        b.ctx.advance(3)
        self.assertEqual(len(b.ctx.sent), 1)
        self.assertEqual(b.stats.delayed_receipts, 1)
        reply = P.Packet.decode(b.ctx.sent[0])
        self.assertEqual(reply.path, (3,))
        a.on_receive(reply.forwarded(12).encode(), -100)
        self.assertNotIn(key.msg_id, a._outgoing)
        self.assertEqual(a.stats.acked, 1)
        # 復路の観測12に、ACK内の往路の受信品質を重み0.65で反映する。
        self.assertAlmostEqual(a.links.quality(3, 2, 0), 12 * 0.35 + b.link_quality(-99) * 0.65)
        self.assertFalse(b._pending_receipts)

    def test_one_additional_authenticated_reply_per_initial_attempt(self):
        a, b, _, key = self.submit()
        self.assertEqual(len(b.ctx.sent), 1)
        b.ctx.advance(8.1)
        copies = [P.Packet.decode(raw) for raw in b.ctx.sent]
        self.assertEqual(b.stats.extra_receipts, 1)
        self.assertNotEqual(copies[-1].msg_id, copies[0].msg_id)
        a.on_receive(copies[-1].forwarded(10).encode(), -100)
        a.on_receive(copies[0].forwarded(10).encode(), -100)
        self.assertEqual(a.stats.acked, 1)
        self.assertNotIn(key.msg_id, a._outgoing)
        self.assertFalse(b._pending_receipts)

    def test_duplicate_after_retry_cancels_old_schedule(self):
        for busy in (False, True):
            a, b, _, key = self.submit(busy)
            timer, = b._pending_receipts.values()
            b.ctx.advance(1.3 if busy else 3.9)
            a._on_e2e_timeout(key.msg_id)
            retry = P.Packet.decode(a.ctx.sent[1]).relayed_by(4, 10)
            self.assertEqual(retry.attempt, 1)
            b.on_receive(retry.encode(), -104)
            self.assertTrue(timer.cancelled)
            self.assertFalse(b._pending_receipts)
            self.assertEqual(P.Packet.decode(b.ctx.sent[-1]).path, (4,))
            b.ctx.advance(10)
            self.assertEqual(b.stats.extra_receipts, 0)

    def test_repeat_never_ignores_airtime_limit(self):
        _, b, _, _ = self.submit()
        b.airtime_budget = b.budget_used()
        b.ctx.advance(10)
        self.assertGreater(b.stats.cap_drops_control, 0)
        self.assertEqual(b.stats.extra_receipts, 0)
        self.assertEqual(len(b.ctx.sent), 1)

    def test_direct_and_single_link_replies_are_immediate(self):
        for via in (None, 3):
            a, b = pair(adaptive_receipts=True)
            if via:
                a.links.observe(1, via, 15, 0)
                a.links.observe(via, 2, 15, 0)
            a.send(2, b"report")
            p = P.Packet.decode(a.ctx.sent[0])
            if via:
                self.assertTrue(p.is_direct)
                p = p.forwarded(12)
            b.on_receive(p.encode(), -104)
            self.assertFalse(b._pending_receipts)
            self.assertEqual(len(b.ctx.sent), 1)

    def test_explicit_enable_only(self):
        with self.assertRaises(ValueError):
            _router(1, adaptive_receipts=True)
        cfg = configparser.ConfigParser()
        cfg[SECTION] = {"own_address": "1", "adaptive_receipts": "on", "airtime_cap_mode": "priority"}
        with self.assertRaises(ValueError):
            load_mesh_config(cfg, "setting.ini")
        cfg[SECTION]["mobile_routing"] = "municipal"
        self.assertTrue(load_mesh_config(cfg, "setting.ini").adaptive_receipts)
        self.assertFalse(city(1).adaptive_receipts)
