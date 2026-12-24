# -*- coding: utf-8 -*-
"""市街地向け個別通信。固定のテスト鍵、手動時計、仮想無線だけを使う。"""
import configparser
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mesh import packet as P
from mesh.config import SECTION, load_mesh_config, make_router_factory
from sim.municipal import WORKLOADS, city_contacts, plan, trial
from sim.mobile import fingerprint
from test_mesh_v2 import _Ctx
from test_mobile_routing import _learn, _router


def city(addr, **options):
    defaults = dict(mobile_routing=True, municipal_routing=True, airtime_cap_mode="priority", hop_limit=7)
    defaults.update(options)
    return _router(addr, **defaults)


def pair(**options):
    a, b = city(1, **options), city(2, **options)
    _learn(a, b)
    _learn(b, a)
    return a, b


class CityRouterTest(unittest.TestCase):
    def test_full_city_contacts_each_send_once_without_locations(self):
        case = WORKLOADS["city_all"]
        site, posts = plan(case, 60001)
        book = city_contacts(case)
        self.assertEqual(set(site.positions), set(range(1, 1001)))
        self.assertEqual(len(site.tracks), 1000)
        self.assertEqual(len(posts), 984)
        self.assertEqual({p.src for p in posts}, set(range(1, 985)))
        self.assertEqual({p.target for p in posts}, set(range(985, 1001)))
        self.assertEqual([p.seq for p in posts], list(range(1, 985)))
        self.assertTrue(all(book[p.src] == p.target and not p.group for p in posts))
        self.assertEqual(sum(p.src % 5 == 0 for p in posts), 196)
        self.assertAlmostEqual(posts[-1].t - posts[0].t, 589.8)
        self.assertEqual(fingerprint(site, posts), fingerprint(*plan(case, 60001)))
        self.assertNotEqual(fingerprint(site, posts), fingerprint(*plan(case, 60011)))
        for other in ("city_all_notice", "city_all_choice"):
            self.assertEqual(fingerprint(site, posts), fingerprint(*plan(WORKLOADS[other], 60001)))

    def test_config_and_factory(self):
        with tempfile.TemporaryDirectory() as state:
            cfg = configparser.ConfigParser()
            cfg[SECTION] = {"own_address": "1", "state_dir": state, "mobile_routing": "municipal",
                            "contact_stations": "91, 93", "airtime_cap_mode": "priority", "hop_limit": "7"}
            conf = load_mesh_config(cfg, "setting.ini")
            self.assertEqual(conf.mobile_mode, "municipal")
            self.assertEqual(conf.contact_stations, (91, 93))
            factory, _, _ = make_router_factory(conf)
            r = factory(_Ctx(1))
            self.assertTrue(r.municipal_routing and r.mobile_routing and r.relay_slotting and r.route_feedback)
            self.assertEqual(r.max_attempts, 2)
            self.assertEqual(r.hop_limit, 7)
            for key, value in (("role", "ROUTER"), ("role", "CLIENT_MUTE"), ("routing", "flood"),
                               ("airtime_cap_mode", "legacy"), ("mobile_routing", "unknown")):
                old = cfg[SECTION][key] if key in cfg[SECTION] else None
                cfg[SECTION][key] = value
                with self.subTest(key=key), self.assertRaises(ValueError):
                    load_mesh_config(cfg, "setting.ini")
                if old is None:
                    cfg.remove_option(SECTION, key)
                else:
                    cfg[SECTION][key] = old

    def test_defaults_unchanged(self):
        r = _router(1, mobile_routing=True, announce_interval=900)
        r._periodic_announce()
        self.assertEqual(P.Packet.decode(r.ctx.sent[0]).hop_start, 3)
        self.assertEqual(r.max_attempts, 4)
        self.assertFalse(r.municipal_routing)
        self.assertFalse(hasattr(r.stats, "ack_copies"))
        for key in ({"mobile_routing": False}, {"mobile_pacing": True}, {"role": "ROUTER"},
                    {"airtime_cap_mode": "legacy"}):
            with self.subTest(args=key), self.assertRaises(ValueError):
                city(2, **key)

    def test_beacon_stays_local_but_key_reply_can_leave(self):
        a, b, c = (city(i, announce_interval=900) for i in range(1, 4))
        b._periodic_announce()
        beacon = P.Packet.decode(b.ctx.sent[0])
        self.assertEqual((beacon.hop_start, beacon.hop_limit), (0, 0))
        c.on_receive(beacon.encode(), -99)
        self.assertIsNotNone(c.nodedb.get(b.addr))
        self.assertEqual(len(c._relays), 0)
        a.send(b.addr, b"test")
        request = P.Packet.decode(a.ctx.sent[0])
        self.assertEqual((request.dest, request.hop_start), (b.addr, 7))
        b.on_receive(request.encode(), -99)
        reply = P.Packet.decode(b.ctx.sent[1])
        self.assertEqual((reply.type, reply.dest, reply.hop_start), (P.TYPE_ANNOUNCE, P.BROADCAST_ADDR, 7))
        a.on_receive(reply.encode(), -99)
        self.assertIsNotNone(a.nodedb.get(b.addr))
        self.assertEqual(P.Packet.decode(a.ctx.sent[-1]).type, P.TYPE_DATA)
        c.announce()
        self.assertEqual(P.Packet.decode(c.ctx.sent[-1]).hop_start, 7)

    def test_near_first_then_expand_without_mutating_other_traffic(self):
        a, b = pair()
        a.nodedb.saw(2, 0, direct=True)
        k = a.send(2, b"unicast")
        first = P.Packet.decode(a.ctx.sent[0])
        self.assertEqual((first.hop_start, first.attempt), (2, 0))
        a._on_e2e_timeout(k.msg_id)
        retry = P.Packet.decode(a.ctx.sent[1])
        self.assertEqual((retry.hop_start, retry.attempt), (7, 1))
        self.assertEqual(retry.msg_id, first.msg_id)
        self.assertEqual(a.hop_limit, 7)
        a.send(P.BROADCAST_ADDR, b"group")
        self.assertEqual(P.Packet.decode(a.ctx.sent[-1]).hop_start, 7)
        # どちらの試行も復号でき、受信箱への引き渡しは一度。
        deliveries = []
        b.ctx.deliver = deliveries.append
        b.on_receive(retry.encode(), -109)
        b.on_receive(first.encode(), -109)
        self.assertEqual([d.payload for d in deliveries], [b"unicast"])
        self.assertEqual(b.stats.decrypt_failed, 0)

    def test_no_relay_on_zero_and_no_direct_path_over_the_limit(self):
        a, b = pair(hop_limit=0)
        a.links.observe(1, 3, 20, 0)
        a.links.observe(3, 2, 20, 0)
        self.assertIsNone(a.route_for(2))
        a.send(2, b"local")
        p = P.Packet.decode(a.ctx.sent[0])
        self.assertEqual(p.hop_start, 0)
        c = city(3)
        c.on_receive(p.encode(), -99)
        self.assertFalse(c._relays)
        b.on_receive(p.encode(), -99)
        self.assertEqual(b.stats.acks_sent, 1)

    def test_expired_or_indirect_sighting_does_not_constrain_search(self):
        for direct, age in ((False, 1), (True, 31)):
            a, _ = pair()
            a.nodedb.saw(2, 0, direct=direct)
            a.ctx.advance(age)
            a.send(2, b"anyone")
            self.assertEqual(P.Packet.decode(a.ctx.sent[0]).hop_start, 7)

    def test_near_target_gets_an_earlier_slot_and_unchanged_fragment_guard(self):
        a, b = pair()
        p = P.Packet(P.TYPE_DATA, 3, 4, 16, 7, 7)
        b.nodedb.saw(4, 0, direct=True)
        args = (p, 120, -109)
        self.assertLess(b._relay_wait(*args), a._relay_wait(*args))
        frag = P.fragment(p, b"x" * 300)[0]
        self.assertGreater(b._relay_wait(frag, len(frag.encode()), -109),
                           (frag.frag_total-1) * b.slot_time(P.MAX_PACKET))

    def test_no_neighbor_keeps_the_longer_window(self):
        a, b = pair()
        b.nodedb.saw(10, 0, direct=True)
        self.assertGreater(a._e2e_timeout(False, 7, 110, 1), b._e2e_timeout(False, 7, 110, 1))
        self.assertEqual(a._e2e_timeout(False, 7, 110, 2), b._e2e_timeout(False, 7, 110, 2))

    def test_busy_short_first_search_recovers_full_hop_limit(self):
        a, _ = pair()
        a._rxlog.add(0, 7.1)
        k = a.send(2, b"report")
        self.assertEqual(P.Packet.decode(a.ctx.sent[0]).hop_start, 3)
        self.assertEqual(a.stats.pressure_searches, 1)
        a._on_e2e_timeout(k.msg_id)
        self.assertEqual(P.Packet.decode(a.ctx.sent[1]).hop_start, 7)
        a.ctx.advance(61)
        a.send(2, b"second report")
        self.assertEqual(P.Packet.decode(a.ctx.sent[-1]).hop_start, 7)

    def test_late_ack_during_backoff_cancels_failure_only_once(self):
        for has_ack in (False, True):
            a, b = pair()
            a.nodedb.saw(3, 0, direct=True)
            k = a.send(2, b"report")
            b.on_receive(a.ctx.sent[0], -103)
            for _ in range(2):
                a._on_e2e_timeout(k.msg_id)
            out = a._outgoing[k.msg_id]
            self.assertTrue(out.waiting_final)
            self.assertEqual(a.stats.paused_retries, 1)
            a._on_e2e_timeout(k.msg_id)
            self.assertEqual(a.stats.send_failed, 0)
            if has_ack:
                a.on_receive(b.ctx.sent[0], -107)
                self.assertTrue(out.timer.cancelled)
            a.ctx.advance(180)
            self.assertEqual(a.stats.send_failed, int(not has_ack))
            self.assertEqual(a.stats.acked, int(has_ack))
            self.assertEqual(len(a.ctx.sent), 2)
            self.assertFalse(a._outgoing)

    def test_stale_link_memory_expires_before_route_reuse(self):
        a = city(1)
        a.links.observe(1, 2, 16, 0)
        a.links.observe(2, 3, 16, 0)
        a.ctx.advance(50)
        a.links.observe(2, 4, 10, 50)
        self.assertEqual(len(a.links), 3)
        a.ctx.advance(41)
        beacon = city(5, announce_interval=900)
        beacon._periodic_announce()
        a.on_receive(beacon.ctx.sent[0], -104)
        self.assertEqual(len(a.links), 2)
        self.assertIsNone(a.links.last_heard(1))
        self.assertEqual(a.links.quality(2, 4, 91), 10)
        self.assertIsNone(a.route_for(3))

    def test_identical_sender_and_new_attempt_keep_the_pending_relay(self):
        r = city(3)
        pkt = P.Packet(P.TYPE_DATA, 1, 5, 66, 7, 7)
        r.on_receive(pkt.encode(), -110)
        k = r._dkey(pkt)
        pending = r._relays[k]
        r.on_receive(pkt.encode(), -110)
        retry = pkt.with_attempt(1)
        r.on_receive(retry.encode(), -110)
        self.assertIs(r._relays[k], pending)
        self.assertIn(r._dkey(retry), r._relays)
        r.on_receive(pkt.relayed_by(2).encode(), -110)
        self.assertNotIn(k, r._relays)
        self.assertIn(r._dkey(retry), r._relays)

    def test_last_ack_loss_and_duplicate_do_not_duplicate_delivery(self):
        a, b = pair()
        k = a.send(2, b"ok")
        b.on_receive(a.ctx.sent[0], -104)
        self.assertEqual(a.stats.acked, 0)
        self.assertEqual(len(b.ctx.sent), 1)
        b.ctx.advance(15)
        self.assertEqual(b.stats.ack_copies, 1)
        self.assertEqual(b.ctx.sent[0], b.ctx.sent[1])
        a.on_receive(b.ctx.sent[1], -102)
        a.on_receive(b.ctx.sent[0], -102)
        b.ctx.advance(100)
        self.assertEqual((a.stats.acked, len(b.ctx.sent)), (1, 2))
        self.assertNotIn(k.msg_id, a._outgoing)

    def test_no_ack_copy_at_intermediate_stage_or_without_budget(self):
        a, b = pair()
        a.send(2, b"hi")
        data = P.Packet.decode(a.ctx.sent[0]).relayed_by(3)
        b.on_receive(data.encode(), -103)
        ack = P.Packet.decode(b.ctx.sent[0])
        self.assertEqual(ack.next_hop, 3)
        self.assertEqual(b.stats.ack_copies, 0)
        c = city(3)
        c.on_receive(ack.encode(), -103)
        c.ctx.advance(1)
        self.assertEqual(P.Packet.decode(c.ctx.sent[0]).next_hop, 1)
        c.airtime_budget = c.budget_used()
        c.ctx.advance(10)
        self.assertEqual(c.stats.cap_drops_control, 1)
        self.assertEqual(c.stats.ack_copies, 0)
        self.assertEqual(len(c.ctx.sent), 1)
        self.assertEqual(a.stats.acked, 0)

    def test_legacy_compatibility_both_directions(self):
        for a, b in ((city(1), _router(2)), (_router(1), city(2))):
            _learn(a, b)
            _learn(b, a)
            a.send(2, b"x" * 260)
            self.assertGreater(len(a.ctx.sent), 1)
            for raw in a.ctx.sent:
                b.on_receive(raw, -110)
            a.on_receive(b.ctx.sent[0], -109)
            self.assertEqual(a.stats.acked, 1)


class CityPlanTest(unittest.TestCase):
    def test_districts_move_with_the_same_people_and_preassigned_addresses(self):
        one, a = plan(WORKLOADS["city_one"], 55001)
        local, b = plan(WORKLOADS["city_local"], 55001)
        burst, c = plan(WORKLOADS["city_burst"], 55001)
        self.assertEqual(one, local)
        self.assertEqual(local, burst)
        self.assertEqual(len(one.tracks), 1000)
        self.assertTrue(all(p.target == 990 for p in a))
        self.assertEqual([(p.src, p.t) for p in a], [(p.src, p.t) for p in b])
        self.assertEqual([(p.src, p.target) for p in b], [(p.src, p.target) for p in c])
        self.assertEqual(len(set(p.t for p in c)), 20)
        self.assertEqual(sum(p.src % 5 == 0 for p in b), 20)
        registry = city_contacts(WORKLOADS["city_local"])
        self.assertEqual(len(registry), 984)
        self.assertEqual(set(registry.values()), set(range(985, 1001)))
        self.assertTrue(all(p.target == registry[p.src] for p in b))
        self.assertTrue(all(one.positions[k] == points[0][1:] for k, points in one.tracks.items()))

    def test_previous_positions_posts_and_results(self):
        rows, s = trial(("area9", "mobile", 41003))
        self.assertEqual((s["plan"], s["tx"], len(rows)), ("df3a3be485377e6ae448", 246, 20))
        _, city_stats = trial(("area9", "municipal", 41003))
        self.assertEqual(s["plan"], city_stats["plan"])
        self.assertEqual(city_stats["announces"], 18)

    def test_moving_hub_and_bursts(self):
        moving, posts = plan(WORKLOADS["mobile_hub"], 41003)
        center, regular = plan(WORKLOADS["center"], 41003)
        self.assertEqual(regular, posts)
        self.assertNotEqual(fingerprint(moving, posts), fingerprint(center, regular))
        self.assertIn(100, moving.tracks)
        self.assertNotIn(100, center.tracks)
        self.assertTrue(all(p.target == 100 and p.src != 100 for p in posts))
        _, burst = plan(WORKLOADS["together"], 41003)
        _, steady = plan(WORKLOADS["steady"], 41003)
        self.assertEqual([p.src for p in burst], [p.src for p in steady])
        self.assertEqual(len(set(p.t for p in burst)), 20)
        self.assertEqual(len(set(p.t for p in steady)), 100)
