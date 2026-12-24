"""Authenticated, directed paths across a mobile break. No real BLE/UART."""
from __future__ import annotations

import random
import unittest
from unittest.mock import Mock

from mesh import mapwire as W
from mesh.mapdispatch import (ACK_SEC, HOLD_SEC, MAX_HELD, CarryRouter,
                              CommunityRouter, ContactRouter, DispatchRouter)
from mesh.mapnotice import NoticeRouter
from mesh.maproute import MapRouter, _Neighbour
from mesh.realtime import RealtimeNode
from sim.map_trial import EPOCH, make_book
from sim.map_handoff import RelaySearch
from sim.map_spread import ReachPilot, SustainPilot


class MobileDelivery(unittest.TestCase):
    def setUp(self):
        self.t = 0.
        self.ids, self.book = make_book({1:5, 2:5, 3:5, 4:4, 5:5, 6:5}, 811)
        self.events = []
        self.point = W.Point(1, 5, 18, EPOCH, 2, 266200, 1279400)
        self.nodes = {n:self.make(n) for n in self.ids}

    def make(self, address, cls=DispatchRouter, **options):
        def create(ctx):
            return cls(ctx, identity=self.ids[ctx.address], roster=self.book, listen=True,
                       wall=lambda: EPOCH+int(self.t), hop_limit=7, sf=9,
                       on_event=lambda k,i:self.events.append((address,k,i)), **options)
        return RealtimeNode(Mock(address=address), create, clock=lambda:self.t,
                            rng=random.Random(510+address)).router

    def pass_frame(self, a, b):
        sender = self.nodes[a]
        self.assertFalse(sender.ctx.port.send.called)
        peer, packet = sender.ctx.port.send_to.call_args.args
        self.assertLessEqual(len(packet)+10, 200)
        self.assertEqual(peer, b)
        self.nodes[b].on_receive(packet, -80)
        return packet

    def start(self):
        a = self.nodes[1]
        a.peers[2] = _Neighbour(self.t, -74, routes={5:((2,3,5), EPOCH, self.t)})
        a.submit(self.point)
        a._wake()
        return self.pass_frame(1,2)

    def hear_desk(self, node=2):
        desk = self.nodes[5]
        # A signed vector aimed at a different radio is observable. Hearing
        # this direct contact authorizes neither a reply nor a false receipt.
        vector = desk._control(5,4)+bytes(20)
        desk._wire(4, W.VECTOR, 47, vector, "map_vector")
        peer, raw = desk.ctx.port.send_to.call_args.args
        self.assertEqual(peer, 4)
        self.nodes[node].on_receive(raw, -87)

    def test_partition_resume_shorten_and_confirm_across_old_endpoints(self):
        for cls in (DispatchRouter, CommunityRouter, MapRouter):
            self.setUp()
            with self.subTest(cls=cls):
                self.nodes[1] = self.make(1, cls)
                self.nodes[5] = self.make(5, cls)
                first = self.start()
                relay = self.nodes[2]
                self.assertEqual(len(relay.held), 1)
                self.assertFalse(relay.ctx.port.send_to.called)
                self.t = 21.
                relay._tick()
                self.assertFalse(relay.ctx.port.send_to.called)
                self.hear_desk()
                relay._tick()
                self.assertEqual(relay.stats["repairs"], 1)
                self.assertEqual(relay.stats["resumed"], 1)
                self.assertFalse(relay.held)
                self.pass_frame(2,5)
                self.assertFalse(self.nodes[1].stats["confirmed"])
                self.pass_frame(5,2)
                self.pass_frame(2,1)
                self.assertEqual(self.nodes[1].stats["confirmed"], 1)
                self.assertEqual(self.nodes[5].snapshot(), [self.point])
                relay.on_receive(first, -75)
                relay._tick()
                self.assertFalse(relay.held)
                self.assertEqual(relay.ctx.port.send_to.call_count, 2)
                self.assertEqual(self.events[-1][-1]["hops"], 2)

    def test_intermediate_cannot_loop_extend_or_retarget(self):
        self.start()
        relay = self.nodes[2]
        for route in ((6,1,5), (6,4,3,5)):
            relay.peers[6] = _Neighbour(0., -60, routes={5:(route, EPOCH, 0.)})
            relay._tick()
            self.assertFalse(relay.ctx.port.send_to.called)
        self.t = HOLD_SEC
        self.hear_desk()
        relay._tick()
        self.assertFalse(relay.ctx.port.send_to.called or relay.held)
        self.assertEqual(relay.stats["hold_expired"], 1)
        self.assertTrue(self.nodes[1].pending)

    def test_another_desk_can_carry_but_cannot_confirm(self):
        a = self.nodes[1] = self.make(1, CarryRouter)
        other = self.nodes[4] = self.make(4, CarryRouter)
        a.peers[4] = _Neighbour(0.,-79)
        a.submit(self.point)
        self.t = 16.
        a._tick()
        self.pass_frame(1,4)
        self.assertEqual(other.snapshot(),[self.point])
        self.assertEqual(other.snapshot()[0].dest,5)
        self.assertEqual(len(other.held),1)
        self.assertFalse(other.ctx.port.send_to.called or a.stats["confirmed"] or other.stats["at_desk"])
        self.t = 40.
        other.peers[5] = _Neighbour(40.,-88)
        other._tick()
        for hop in ((4,5),(5,4),(4,1)):
            self.pass_frame(*hop)
        self.assertEqual(self.nodes[5].snapshot(),[self.point])
        self.assertEqual(a.stats["confirmed"],1)
        self.assertEqual(self.events[-1][-1]["hops"],2)

    def test_carrier_opportunity_consumes_one_attempt_and_never_extends_route(self):
        a = self.nodes[1] = self.make(1,CarryRouter)
        a.submit(self.point)
        for self.t in (16.,76.,149.,180.):
            a.peers[4] = _Neighbour(self.t,-80)
            a._tick()
        self.assertEqual([c.args[0] for c in a.ctx.port.send_to.call_args_list],[4,5,5])
        self.assertEqual(self.events[-1][1],"map_failed")
        self.assertFalse(a.stats["confirmed"])

    def test_carrier_respects_no_relay_limit_existing_route_and_weak_signal(self):
        a = self.make(1,CarryRouter)
        a.peers[4] = _Neighbour(0.,a.sensitivity+1)
        a.submit(self.point)
        self.t = 16.
        out = next(iter(a.pending.values()))
        self.assertEqual(a._select_attempt(out),((1,5),0))
        a.peers[4].rssi = -80
        a.hop_limit = 0
        self.assertEqual(a._select_attempt(out),((1,5),0))
        a.hop_limit = 7
        a.peers[2] = _Neighbour(16.,-80,routes={5:((2,5),EPOCH,16.)})
        self.assertEqual(a._select_attempt(out),((1,2,5),0))

    def test_new_attempt_supersedes_the_unsent_leg(self):
        self.start()
        self.t = 25.
        self.nodes[1]._wake()
        self.pass_frame(1,2)
        relay = self.nodes[2]
        self.assertEqual(len(relay.held), 1)
        self.assertEqual(relay.stats["superseded"], 1)
        self.hear_desk()
        relay._tick()
        self.pass_frame(2,5)
        self.pass_frame(5,2)
        self.pass_frame(2,1)
        self.assertEqual(relay.stats["map_forward"], 1)
        self.assertEqual(self.events[-1][-1]["attempts"], 2)

    def test_retry_of_queued_ack_preserves_signed_path_and_budget(self):
        self.start()
        desk = self.nodes[5]
        self.t = 42.
        self.hear_desk()
        desk.air.add(0., 5.95, "previous")
        self.nodes[2]._tick()
        self.pass_frame(2,5)
        self.assertEqual(len(desk.acks), 1)
        self.assertFalse(self.nodes[1].stats["confirmed"])
        self.t = 60.
        desk._tick()
        self.assertEqual(len(desk.acks), 1)
        self.t = 62.
        desk._tick()
        self.assertFalse(desk.acks)
        self.pass_frame(5,2)
        self.pass_frame(2,1)
        self.assertEqual(self.nodes[1].stats["confirmed"], 1)
        self.assertEqual(desk.stats["ack_resumed"], 1)

    def test_receipt_timeout_and_uncertain_transmit(self):
        r = self.nodes[2]
        r.air.add(0, 5.95)
        self.assertFalse(r._wire(1, W.RECEIPT, 55, b"held", "map_ack"))
        self.t = ACK_SEC
        r._tick()
        self.assertFalse(r.acks or r.ctx.port.send_to.called)
        self.t = 65.
        r.ctx.port.send_to.side_effect = OSError
        self.assertFalse(r._wire(1, W.RECEIPT, 56, b"uncertain", "map_ack"))
        self.assertFalse(r.acks)
        self.start_at_65(r)

    def start_at_65(self, relay):
        # If an admitted handoff fails, there is no retry at the relay.
        p = W.Point(1, 5, 19, EPOCH+65, 1, 261000, 1279000)
        origin = self.nodes[1]
        origin.peers[2] = _Neighbour(self.t, -74, routes={5:((2,5), EPOCH+65, self.t)})
        relay.peers[5] = _Neighbour(self.t, -84)
        origin.submit(p)
        origin._wake()
        self.pass_frame(1,2)
        self.assertFalse(relay.held)
        self.assertEqual(relay.stats["send_error"], 2)

    def test_bounded_hold_and_evicted_content_is_not_forwarded(self):
        r = self.nodes[2]
        for index in range(MAX_HELD+1):
            src = 1 if index < 7 else 3
            p = W.Point(src,5,index+1,EPOCH,1,261000,1279000)
            raw = p.signed(self.ids[src], self.book)
            body = b"\0"+W.pack_path((src,2,5))+raw
            packet = W.seal(self.ids[src], self.book, W.REPORT, src,2,EPOCH,index+10,body)
            r.on_receive(packet,-90)
        self.assertEqual(len(r.held), MAX_HELD)
        self.assertEqual(r.stats["hold_full"], 1)
        r.records.clear()
        self.hear_desk()
        r._tick()
        self.assertFalse(r.held or r.ctx.port.send_to.called)

    def test_only_authenticated_direct_contact_can_resume(self):
        self.start()
        r = self.nodes[2]
        desk = self.nodes[5]
        raw = W.seal(self.ids[5], self.book, W.VECTOR, 5,4,EPOCH,11,
                     desk._control(5,4)+bytes(20))
        r.on_receive(raw[:-1]+bytes([raw[-1]^1]),-54)
        r._tick()
        self.assertTrue(r.held)
        self.assertFalse(r.ctx.port.send_to.called)
        self.assertEqual(r.stats["rejected"], 1)
        self.t = 180.
        self.nodes[1]._tick()
        self.assertFalse(self.nodes[1].pending)
        self.assertEqual(self.events[-1][1], "map_failed")

    def test_local_confirmation_without_paths_and_bounded_blind_attempts(self):
        r = self.nodes[1]
        r.submit(self.point)
        for t in (1, 14, 15, 74, 75, 147, 148, 179, 180):
            self.t = t
            r._tick()
        self.assertEqual([c.args[0] for c in r.ctx.port.send_to.call_args_list], [5]*3)
        self.assertEqual([e for _,e,_ in self.events], ["map_sent"]*3+["map_failed"])
        self.assertFalse(r.ctx.port.send.called)

    def start_search(self):
        self.nodes = {n:self.make(n, RelaySearch, gradient=True) for n in self.ids}
        r = self.nodes[1]
        r.submit(self.point)
        self.t = 15.
        r._tick()
        self.t = 75.
        r.peers[2] = _Neighbour(63., -80)
        return r

    def test_search_relays_once_then_expires_without_rebroadcast(self):
        r = self.start_search()
        r._tick()
        relay = self.nodes[2]
        self.pass_frame(1,2)
        relay.peers[3] = _Neighbour(self.t, -77)
        relay._tick()
        self.assertTrue(relay.held)
        self.t += HOLD_SEC
        relay._tick()
        self.assertEqual(relay.stats["hold_expired"],1)
        self.assertFalse(relay.ctx.port.send_to.called)
        for self.t in (148., 165., 180.):
            r.peers[3] = _Neighbour(self.t, -76)
            r._tick()
        self.assertEqual([c.args[0] for c in r.ctx.port.send_to.call_args_list], [5,2,5])
        self.assertEqual(r.stats["handoff_tx"],1)
        self.assertFalse(r.stats["confirmed"])

    def test_search_confirmed_only_by_original_desk_after_reconnect(self):
        r = self.start_search()
        r._tick()
        self.pass_frame(1,2)
        self.t += 18
        self.nodes[2].peers[5] = _Neighbour(self.t, -70)
        self.nodes[2]._tick()
        self.pass_frame(2,5)
        self.assertEqual(self.nodes[5].snapshot(),[self.point])
        self.pass_frame(5,2)
        self.assertFalse(r.stats["confirmed"])
        self.pass_frame(2,1)
        self.assertEqual(r.stats["confirmed"],1)
        self.assertEqual(r.handoffs,{self.point.key})

    def test_search_keeps_known_routes_and_ignores_unusable_contacts(self):
        with self.assertRaises(ValueError):
            self.make(1, RelaySearch)
        with self.assertRaises(ValueError):
            self.make(1, RelaySearch, gradient=True, compact=True)
        r = self.start_search()
        out = r.pending[self.point.key]
        r.peers[5] = _Neighbour(self.t,-85)
        self.assertEqual(r._select_attempt(out),((1,5),0))
        self.assertIsNone(r._candidate)
        del r.peers[5]
        r.peers[3] = _Neighbour(39.,-60)
        r.peers[4] = _Neighbour(self.t,r.sensitivity+2)
        self.assertEqual(r._select_attempt(out),((1,2,5),7))
        del r.peers[2]
        self.assertEqual(r._select_attempt(out),((1,5),0))
        r.peers[6] = _Neighbour(self.t,-77,distances={5:(3,EPOCH,self.t)})
        self.assertEqual(r._select_attempt(out),((1,6,5),3))
        self.assertIsNone(r._candidate)

    def test_search_budget_refusal_is_not_counted_as_handoff(self):
        r = self.start_search()
        r.byte_window.add(self.t, r.byte_budget)
        r._tick()
        self.assertFalse(r.handoffs)
        self.assertEqual(len(r.pending[self.point.key].attempts), 1)
        self.assertEqual(r.ctx.port.send_to.call_count, 1)

    def test_community_coalesces_and_stops_first_pull_on_receipt(self):
        r = self.make(3, CommunityRouter)
        r._schedule_fetch()
        original = r._fetch_timer
        r._schedule_fetch()
        self.assertIs(r._fetch_timer, original)
        r._schedule_fetch(addressed=True)
        self.assertTrue(original.cancelled)
        newer = r._fetch_timer
        r._schedule_fetch(addressed=True)
        self.assertIs(r._fetch_timer, newer)
        r._accept(self.point, self.point.signed(self.ids[1],self.book), None)
        r._fetch()
        self.assertFalse(r.ctx.port.send_to.called)
        self.assertFalse(r._fetch_due)

    def test_private_contact_to_legacy_peer_gets_only_a_route_then_real_receipt(self):
        a = self.nodes[1] = self.make(1,ContactRouter)
        b = self.nodes[2] = self.make(2,MapRouter)
        point = W.Point(4,4,21,EPOCH,2,261000,1279000)
        b._accept(point, point.signed(self.ids[4],self.book), None)
        b.peers[5] = _Neighbour(0., -80)
        a.peers[2] = _Neighbour(0., -80)
        a.submit(self.point)
        self.t = 6.
        a._tick()
        query = self.pass_frame(1,2)
        self.assertEqual(W.HEADER.unpack_from(query)[1], W.ASK)
        self.nodes[3].on_receive(query,-86)
        self.assertFalse(self.nodes[3].peers or self.nodes[3].ctx.port.send_to.called)
        self.pass_frame(2,1)
        self.assertEqual(a.snapshot(), [self.point])
        self.assertFalse(a.stats["confirmed"] or b.stats["map_delta"])
        for hop in ((1,2),(2,5),(5,2),(2,1)):
            self.pass_frame(*hop)
        self.assertEqual(a.stats["confirmed"],1)
        self.assertEqual(a.stats["map_probe"],1)
        self.t = 60.
        a._tick()
        self.assertEqual(a.stats["map_probe"],1)

    def test_isolated_station_has_only_four_private_probes_and_three_messages(self):
        a = self.make(1, ContactRouter)
        a.submit(self.point)
        for self.t in range(0,182,2):
            a._tick()
        self.assertEqual(a.stats["map_probe"],4)
        self.assertEqual(a.stats["map_send"]+a.stats["map_retry"],3)
        self.assertFalse(a.pending or a.stats["confirmed"] or a.ctx.port.send.called)
        self.assertTrue(all(c.args[0] in (2,3,5,6) for c in a.ctx.port.send_to.call_args_list))

    def test_ordinary_inventory_never_confirms_a_report(self):
        a = self.nodes[1]
        a.submit(self.point)
        desk = self.nodes[5]
        desk._accept(self.point, self.point.signed(self.ids[1],self.book), None)
        self.assertEqual(desk.snapshot(), [self.point])
        self.assertTrue(a.pending)
        self.assertFalse(a.stats["confirmed"])

    def test_notice_one_addressed_invitation_no_automatic_reply_by_bystanders(self):
        a,b,c = (self.make(i,NoticeRouter) for i in (1,2,3))
        self.nodes.update({1:a,2:b,3:c})
        self.t = 1.
        a.peers[2] = _Neighbour(1., a.sensitivity+11)
        a.submit(self.point)
        self.t = 5.
        a._invite(self.point.key)
        a._invite(self.point.key)
        vector = self.pass_frame(1,2)
        self.assertEqual(a.ctx.port.send_to.call_count,1)
        self.assertEqual(W.HEADER.unpack_from(vector)[1],W.VECTOR)
        self.assertNotIn(self.point.pack(),vector)
        self.assertEqual(b._invitee,1)
        self.assertFalse(b.ctx.port.send_to.called)
        c.on_receive(vector,-72)
        self.assertIsNone(c._invitee)
        self.assertTrue(c._fetch_due)
        self.assertFalse(c.ctx.port.send_to.called)
        self.t = 6.
        b._pull_invitation()
        self.pass_frame(2,1)
        self.assertEqual(b.stats["notice_pull"],1)
        self.pass_frame(1,2)
        self.assertEqual(b.snapshot(),[self.point])
        self.assertTrue(a.pending)
        self.assertFalse(a.stats["confirmed"] or c.snapshot())

    def test_late_simulator_invitations_do_not_extend_signed_receipts_or_change_base(self):
        for cls,age,max_age in ((NoticeRouter,180,180),(ReachPilot,300,780),(SustainPilot,300,850)):
            with self.subTest(policy=cls):
                self.t=0.
                a=self.make(2,cls)
                a._accept(self.point,self.point.signed(self.ids[1],self.book),None)
                self.t=age
                a.peers[3]=_Neighbour(self.t,a.sensitivity+11)
                a._invite(self.point.key)
                count=int(age<max_age)
                self.assertEqual(a.ctx.port.send_to.call_count,count)
                if count:
                    self.assertEqual(W.HEADER.unpack_from(a.ctx.port.send_to.call_args.args[1])[1],W.VECTOR)
                self.t=max_age
                a.peers[4]=_Neighbour(self.t,a.sensitivity+11)
                a._invite(self.point.key)
                self.assertEqual(a.ctx.port.send_to.call_count,count)
                self.assertFalse(a.acks or a.pending)

    def test_notice_timers_do_not_send_after_eviction_or_replay(self):
        a = self.make(1,NoticeRouter)
        a.peers[2] = _Neighbour(0., -76)
        a.submit(self.point)
        a.records.clear()
        a._invite(self.point.key)
        self.assertFalse(a.ctx.port.send_to.called)
        b = self.make(2,NoticeRouter)
        a._wire(2,W.VECTOR,315,a._control(5,2)+b"news"+bytes(16),"map_vector")
        packet = a.ctx.port.send_to.call_args.args[1]
        b.on_receive(packet[:-1]+bytes([packet[-1]^1]),-60)
        self.assertIsNone(b._invite_timer)
        b.on_receive(packet,-60)
        old = b._invite_timer
        self.assertIsNotNone(old)
        b.on_receive(packet,-60)
        self.assertIs(b._invite_timer,old)
        b._accept(self.point,self.point.signed(self.ids[1],self.book),None)
        b._pull_invitation()
        self.assertFalse(b.ctx.port.send_to.called)

    def test_shortest_offer_can_break_ties_without_retargeting_a_signed_post(self):
        r = self.make(1, offer_signal=True)
        r.peers[5] = _Neighbour(0., r.sensitivity+1)
        r.peers[4] = _Neighbour(0., r.sensitivity+14)
        self.assertEqual(r.closest(), (1, 4))
        r.submit(self.point)
        r._wake()
        self.assertEqual(r.ctx.port.send_to.call_args.args[0], 5)
        self.assertEqual(r.pending[self.point.key].point.dest, 5)
        r.peers[5].rssi = r.sensitivity+14
        self.assertEqual(r.closest(), (1, 5))
        del r.peers[4]
        r.peers[5].rssi = r.sensitivity+1
        r.peers[2] = _Neighbour(0., -77, routes={4:((2,4), EPOCH, 0.)})
        self.assertEqual(r.closest(), (1, 5))
        self.t = 76.
        self.assertIsNone(r.closest())

    def test_ranked_hold_requires_decreasing_metric_and_signed_reverse(self):
        for compact in (False,True):
            self.setUp()
            self.nodes = {n:self.make(n, gradient=True, compact=compact) for n in self.ids}
            a,b,c,d = (self.nodes[n] for n in (1,2,3,5))
            a.peers[2] = _Neighbour(0.,-82,distances={5:(2,EPOCH,0.)})
            b.peers[3] = _Neighbour(0.,-78,distances={5:(2,EPOCH,0.)})
            a.submit(self.point)
            a._wake()
            self.pass_frame(1,2)
            self.assertTrue(b.held)
            self.assertFalse(b.ctx.port.send_to.called)
            b.peers[1].distances = {5:(1,EPOCH,0.)}
            b._tick()
            self.assertFalse(b.ctx.port.send_to.called)
            self.t = 3.
            b.peers[3].distances = {5:(1,EPOCH,3.)}
            c.peers[5] = _Neighbour(3.,-70)
            b._tick()
            self.assertEqual(b.stats["resumed"],1)
            for hop in ((2,3),(3,5),(5,3),(3,2),(2,1)):
                self.pass_frame(*hop)
            self.assertEqual(d.snapshot(),[self.point])
            self.assertEqual(a.stats["confirmed"],1)
            self.assertEqual(self.events[-1][-1]["hops"],3)
