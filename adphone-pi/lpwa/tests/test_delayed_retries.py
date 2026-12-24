# -*- coding: utf-8 -*-
"""分断後に残しておく再探索と担当局の通知。時刻に外部入力は不要。"""
import configparser
from dataclasses import replace
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mesh import packet as P
from mesh.config import SECTION, load_mesh_config
from mesh.identity import Identity
from sim.municipal import WORKLOADS, plan
from test_mobile_routing import _router
from test_municipal import city, pair


def pause(a, payload=b"ADPR|1|12345678|1797902400|1|2|ARRIVED"):
    key = a.send(2, payload)
    a._on_e2e_timeout(key.msg_id)
    a._on_e2e_timeout(key.msg_id)
    return key


def sent_data(router):
    # 他局の局通知も中継するため、自局からの個別データだけを取り出す。
    return [p for p in map(P.Packet.decode, router.ctx.sent) if p.type == P.TYPE_DATA and p.src == router.addr]


class DelayedRetriesTest(unittest.TestCase):
    def test_deferred_attempts_same_identifier_and_no_output_between_windows(self):
        a, b = pair(delayed_retries=True)
        key = pause(a)
        out = a._outgoing[key.msg_id]
        self.assertTrue(180 <= out.wake_at <= 270)
        self.assertTrue(out.waiting_final)
        a.ctx.advance(175)
        self.assertEqual(len(a.ctx.sent), 2)
        a.ctx.advance(96)
        self.assertEqual(len(a.ctx.sent), 3)
        a._on_e2e_timeout(key.msg_id)
        self.assertTrue(360 <= out.wake_at <= 510)
        a.ctx.advance(240)
        a._on_e2e_timeout(key.msg_id)
        self.assertEqual(a.stats.deferred_searches, 2)
        data = [P.Packet.decode(raw) for raw in a.ctx.sent]
        self.assertEqual([p.attempt for p in data], [0, 1, 2, 3])
        self.assertEqual({p.msg_id for p in data}, {key.msg_id})
        delivered = []
        b.ctx.deliver = delivered.append
        for raw in reversed(a.ctx.sent):
            b.on_receive(raw, -107)
        self.assertEqual(len(delivered), 1)
        self.assertEqual(b.stats.decrypt_failed, 0)

    def test_registration_verified_before_one_early_wake_per_announcement(self):
        a, b = pair(delayed_retries=True)
        keys = [pause(a), pause(a)]
        a.ctx.advance(100)
        other = city(3)
        other.announce()
        a.on_receive(other.ctx.sent[0], -91)
        self.assertEqual(a.stats.early_searches, 0)
        b.announce()
        a.on_receive(b.ctx.sent[-1], -99)
        a.on_receive(b.ctx.sent[-1], -99)
        self.assertEqual(a.stats.early_searches, 1)
        early = a._outgoing[keys[0].msg_id]
        late = a._outgoing[keys[1].msg_id]
        self.assertTrue(105 <= early.wake_at <= 140)
        self.assertGreaterEqual(late.wake_at, 180)
        a.ctx.advance(42)
        self.assertEqual(len(sent_data(a)), 5)
        self.assertEqual(sent_data(a)[-1].attempt, 2)
        self.assertTrue(sent_data(a)[-1].is_direct)

    def test_invalid_notice_or_conflicting_identity_cannot_change_schedule(self):
        for conflict in (False, True):
            a, b = pair(delayed_retries=True)
            key = pause(a)
            when = a._outgoing[key.msg_id].wake_at
            a.ctx.advance(110)
            if conflict:
                b = city(2, identity=Identity.from_seed(bytes([12])*64))
            b.announce()
            p = P.Packet.decode(b.ctx.sent[0])
            if not conflict:
                p = replace(p, body=p.body[:-1])
            a.on_receive(p.encode(), -99)
            self.assertEqual(a._outgoing[key.msg_id].wake_at, when)
            self.assertEqual(a.stats.early_searches, 0)

    def test_valid_receipt_cancels_an_early_search_even_if_delayed(self):
        a, b = pair(delayed_retries=True)
        key = pause(a)
        b.on_receive(a.ctx.sent[0], -104)
        a.ctx.advance(120)
        b.announce()
        a.on_receive(b.ctx.sent[-1], -98)
        out = a._outgoing[key.msg_id]
        self.assertTrue(out.advanced)
        a.on_receive(b.ctx.sent[0], -90)
        self.assertTrue(out.timer.cancelled)
        a.ctx.advance(600)
        self.assertEqual(a.stats.acked, 1)
        self.assertEqual(len(sent_data(a)), 2)
        self.assertFalse(a._outgoing)

    def test_explicit_attempt_limit_fragments_and_group_data_are_not_extended(self):
        for config, payload in (({"max_attempts": 2}, b"short"), ({}, b"w"*200)):
            a, _ = pair(delayed_retries=True, **config)
            key = pause(a, payload)
            self.assertNotIn(key.msg_id, a._outgoing)
            a.send(P.BROADCAST_ADDR, b"group")
            self.assertEqual(P.Packet.decode(a.ctx.sent[-1]).type, P.TYPE_GROUP_DATA)
            a.ctx.advance(600)
            self.assertEqual(a.stats.deferred_searches, 0)
        a, _ = pair(delayed_retries=True)
        for i in range(35):
            pause(a, bytes([i]))
        self.assertEqual(sum(o.wake_at is not None for o in a._outgoing.values()), 32)

    def test_desk_periodic_announcement_is_only_enabled_at_the_recipient(self):
        desk = city(33, station_announce_sec=120)
        normal = city(34, announce_interval=900)
        desk._periodic_announce()
        normal._periodic_announce()
        self.assertEqual(P.Packet.decode(desk.ctx.sent[0]).hop_start, 7)
        self.assertEqual(P.Packet.decode(normal.ctx.sent[0]).hop_start, 0)
        self.assertTrue(108 <= desk.ctx.timers[-1].at <= 132)
        self.assertTrue(810 <= normal.ctx.timers[-1].at <= 990)

    def test_flags_require_municipal_and_valid_interval(self):
        for options in ({"delayed_retries":True}, {"station_announce_sec":120}):
            with self.assertRaises(ValueError):
                _router(1, **options)
        c = configparser.ConfigParser()
        c[SECTION] = {"own_address":"1", "mobile_routing":"municipal", "airtime_cap_mode":"priority",
                      "delayed_retries":"on", "station_announce_sec":"120"}
        mc = load_mesh_config(c, "setting.ini")
        self.assertTrue(mc.delayed_retries)
        self.assertEqual(mc.station_announce_sec, 120)
        for bad in ("nan", "-1", "59", "3601", "inf"):
            c[SECTION]["station_announce_sec"] = bad
            with self.assertRaises(ValueError):
                load_mesh_config(c, "setting.ini")

    def test_same_movement_posts_and_blocked_edges_at_three_restore_times(self):
        pairs = [plan(WORKLOADS[k], 58001) for k in ("early100", "rejoin100", "late100")]
        self.assertEqual(pairs[0][0], pairs[1][0])
        self.assertEqual(pairs[1][0], pairs[2][0])
        for (site, posts), restore in zip(pairs, (420, 540, 660)):
            self.assertTrue(all(p.marker == restore and p.t < restore and p.src <= 50 for p in posts))
            self.assertTrue(all(frozenset((p.src, p.target)) not in site.mask for p in posts))
            self.assertTrue(all(p.target in site.tracks for p in posts))
