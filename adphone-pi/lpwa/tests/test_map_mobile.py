"""Bounded route fallback and equivalence of the large-area radio model."""
from __future__ import annotations

import random
import unittest
from unittest.mock import Mock

from mesh import mapwire as W
from mesh.maproute import MapRouter, _Neighbour
from mesh.realtime import RealtimeNode
from sim.engine import Simulator
from sim.map_playback import EPOCH
from sim.map_trial import make_book, shortest_observed
from sim.radio import Medium, RadioParams, Transmission


class AlternateRoute(unittest.TestCase):
    def network(self, compact=True, **options):
        ids,roster=make_book({1:5,2:5,3:5,4:4,5:5},712)
        self.confirmed=[]
        self.clock=0.
        def create(ctx):
            return MapRouter(ctx,identity=ids[ctx.address],roster=roster,listen=True,wall=lambda:EPOCH+int(self.clock),
                             interval=240,sf=7,gradient=True,compact=compact,
                             on_event=lambda e,i:self.confirmed.append((ctx.address,e,i)), **options)
        self.radio={}
        for n in ids:
            node=RealtimeNode(Mock(address=n),create,clock=lambda:self.clock,rng=random.Random(n))
            self.radio[n]=node.router
        self.row=W.Point(1,5,1,EPOCH,1,265904,1279790)

    def deliver(self, a,b):
        sender=self.radio[a]
        target,raw=sender.ctx.port.send_to.call_args.args
        self.assertEqual(target,b)
        self.assertLessEqual(len(raw),193)
        self.radio[b].on_receive(raw,-76)

    def test_authenticated_decreasing_route_and_signed_reverse(self):
        for mode in (False,True):
            self.network(mode)
            a,b,c,_,e=self.radio.values()
            # A has never seen the position of E or a full path to it.
            # B heard an adjacent report of one more link from C to E.
            a.peers[2]=_Neighbour(0.,-80,distances={5:(2,EPOCH,0.)})
            b.peers[3]=_Neighbour(0.,-80,distances={5:(1,EPOCH,0.)})
            c.peers[5]=_Neighbour(0.,-79)
            self.assertIsNone(a.route_for(5))
            a.submit(self.row)
            a._wake()
            for u,v in [(1,2),(2,3),(3,5),(5,3),(3,2),(2,1)]:
                self.deliver(u,v)
            self.assertEqual(e.snapshot(),[self.row])
            self.assertEqual(a.stats["confirmed"],1)
            self.assertEqual([i["hops"] for n,t,i in self.confirmed
                              if n==1 and t=="map_delivered"],[3])
            self.assertFalse(a.pending)

    def test_stale_equal_or_looping_estimate_is_not_relayed(self):
        self.network()
        a,b,c,_,_=self.radio.values()
        a.peers[2]=_Neighbour(0.,-80,distances={5:(2,EPOCH,0.)})
        b.peers[1]=_Neighbour(0.,-80,distances={5:(1,EPOCH,0.)})
        b.peers[3]=_Neighbour(0.,-85,distances={5:(2,EPOCH,0.)})
        a.submit(self.row)
        a._wake()
        self.deliver(1,2)
        self.assertFalse(b.ctx.port.send_to.called)
        self.assertEqual(b.stats["gradient_stale"],1)
        self.clock=80
        self.assertIsNone(a._steer(5,(),8))
        a.peers[2]=_Neighbour(80,-80,distances={5:(1,EPOCH-400,80.)})
        self.assertIsNone(a._steer(5,(),8))
        self.assertFalse(c.snapshot())

    def test_distance_cannot_become_younger(self):
        for compact in (True,False):
            self.network(compact)
            a,b,c,_,_=self.radio.values()
            c.peers[5]=_Neighbour(-12,-76)
            packet=c._distances(4,2)
            metrics=b._read_distances(packet[1:],EPOCH,compact)
            self.assertEqual(metrics[5][0],1)
            self.assertLessEqual(metrics[5][1],EPOCH-12)
            self.clock=4
            b.peers[3]=_Neighbour(4,-77,distances=metrics)
            packet=b._distances(4,1)
            carried=a._read_distances(packet[1:],EPOCH+4,compact)
            self.assertEqual(carried[5][0],2)
            self.assertLessEqual(carried[5][1],metrics[5][1])
            for malformed in (b"",b"x",b"\0"*99,b"\0"*6):
                with self.assertRaises(ValueError):
                    a._read_distances(malformed,EPOCH,compact)

    def test_serial_failure_keeps_retry_bound(self):
        self.network()
        a=self.radio[1]
        a.ctx.port.send_to.side_effect=OSError("simulated UART fault")
        a.submit(self.row)
        for second in range(181):
            self.clock=second
            a._tick()
        self.assertEqual(a.ctx.port.send_to.call_count,3)
        self.assertFalse(a.pending)
        self.assertEqual([e for _,e,_ in self.confirmed],["map_failed"])

    def test_encrypted_short_request_one_responder_and_no_replay(self):
        self.network()
        a,b,c,_,_=self.radio.values()
        a.submit(self.row)
        b.quick_fetch=True
        raw=a.records[self.row.key][1]
        token=raw[-4:]
        vector=a._control(5,3)+token+bytes(16)
        # B monitors a signed invitation addressed to C. A burst only
        # schedules one pull. Neither B nor C forwards this vector.
        before=len(b.ctx._timers)
        for _ in range(20):
            b.on_receive(W.seal(a.identity,a.book,W.VECTOR,1,3,EPOCH,a._id(),vector),-60)
        self.assertTrue(b._fetch_due)
        self.assertFalse(b.ctx.port.send_to.called)
        self.assertEqual(len(b.ctx._timers),before+1)
        b._fetch()
        target,fetch=b.ctx.port.send_to.call_args.args
        self.assertEqual((target,len(fetch)),(1,49))
        c.on_receive(fetch,-70)
        self.assertFalse(c.ctx.port.send_to.called)
        for _ in range(10):
            a.on_receive(fetch,-70)
        self.assertEqual(a.stats["map_delta"],1)
        self.assertEqual(a.stats["duplicate"],9)
        self.deliver(1,2)
        self.assertEqual(b.snapshot(),[self.row])
        self.assertFalse(c.snapshot())
        self.assertFalse(b.pending)
        b._fetch()
        self.assertEqual(b.stats["map_fetch"],1)

    def test_only_authenticated_addressee_can_advance_a_single_first_pull(self):
        self.network(invited=True)
        a,b,c,_,_=self.radio.values()
        a.submit(self.row)
        raw=a.records[self.row.key][1]
        def offer(peer):
            data=a._control(5,peer)+raw[-4:]+bytes(16)
            return W.seal(a.identity,a.book,W.VECTOR,1,peer,EPOCH,a._id(),data)
        b.on_receive(offer(3),-80)
        first=b._fetch_timer
        self.assertIsNotNone(first)
        packet=offer(2)
        b.on_receive(packet[:-1]+bytes([packet[-1]^1]),-80)
        self.assertIs(b._fetch_timer,first)
        b.on_receive(packet,-80)
        self.assertTrue(first.cancelled)
        second=b._fetch_timer
        self.assertIsNot(second,first)
        for _ in range(10):
            b.on_receive(packet,-80)
            b.on_receive(offer(3),-80)
        self.assertIs(b._fetch_timer,second)
        c.on_receive(packet,-80)
        self.clock=.7
        b.ctx._run_due_timers()
        c.ctx._run_due_timers()
        self.assertEqual((b.stats["map_fetch"],c.stats["map_fetch"]),(1,0))
        self.deliver(2,1)
        self.deliver(1,2)
        self.assertEqual(b.snapshot(),[self.row])
        self.clock=31
        b.ctx._run_due_timers()
        self.assertEqual(b.stats["map_fetch"],1)

    def test_invitation_cannot_bypass_an_existing_cooldown_or_byte_limit(self):
        self.network(invited=True)
        a,b,_,_,_=self.radio.values()
        b._remember_peer(1,-82)
        b._offer[1]=b"hint"
        b._last_fetch=0.
        b._schedule_fetch()
        b._schedule_fetch(addressed=True)
        self.clock=15.
        b.ctx._run_due_timers()
        self.assertFalse(b.stats["map_fetch"])
        b.byte_window.add(self.clock, b.byte_budget, "already used")
        self.clock=17.
        b.ctx._run_due_timers()
        self.assertEqual(b.stats["byte_limited"],1)
        self.assertFalse(b.stats["map_fetch"])

    def test_priority_limits_additional_inventory_across_peers_not_first_or_final(self):
        self.network(priority=True)
        a,b,c,d,e=self.radio.values()
        a._accept(self.row,self.row.signed(a.identity,a.book),0)
        def ask(client, inventory=1):
            data=client._control(client.desk,1)+bytes(4)+inventory.to_bytes(16,"big")
            packet=W.seal(client.identity,client.book,W.VECTOR,client.addr,1,
                          EPOCH+int(self.clock),client._id(),data)
            a.on_receive(packet,-80)
        ask(b)
        ask(c)
        self.assertEqual(a.stats["deferred_delta"],1)
        ask(d,0)
        ask(e)
        self.assertEqual([call.args[0] for call in a.ctx.port.send_to.call_args_list],[2,4,5])
        self.clock=240.
        ask(c)
        self.assertEqual(a.stats["map_delta"],4)
        self.assertEqual(a.ctx.port.send_to.call_args.args[0],3)

    def test_priority_does_not_stack_more_than_two_skips_or_delay_pending_data(self):
        ids,book=make_book({n:32 for n in range(1,33)},37)
        node=RealtimeNode(Mock(address=1),lambda ctx:MapRouter(ctx,identity=ids[1],roster=book,
            listen=True,gradient=True,compact=True,priority=True,wall=lambda:EPOCH,sf=7),
            clock=lambda:0.,rng=random.Random(73))
        radio=node.router
        for n in range(2,30):
            radio._remember_peer(n,-80)
        self.assertTrue(radio._defer_background())
        radio._poll()
        radio._poll()
        self.assertFalse(node.port.send_to.called)
        radio._poll()
        self.assertEqual(node.port.send_to.call_count,1)
        radio.submit(W.Point(1,32,1,EPOCH,1,265904,1279790))
        self.assertFalse(radio._defer_background())
        radio._wake()
        self.assertEqual(node.port.send_to.call_args.args[0],32)

    def test_priority_uses_fresher_stronger_link_only_within_forwarding_limit(self):
        self.network(priority=True)
        a=self.radio[1]
        a.peers[2]=_Neighbour(-40,a.sensitivity,distances={5:(2,EPOCH-90,-40)})
        a.peers[3]=_Neighbour(0,a.sensitivity+10,distances={5:(3,EPOCH,0)})
        self.assertEqual(a._steer(5,(),4),(3,3))
        self.assertEqual(a._steer(5,(),3),(2,2))
        self.assertIsNone(a._steer(5,(2,),3))
        with self.assertRaises(ValueError):
            self.network(False,priority=True)

    def test_sliding_byte_budget_and_reserved_report_and_receipt(self):
        self.network()
        a=self.radio[1]
        a.byte_budget=512
        # Costs include 43 bytes of encrypted frame and 10 bytes of adapter.
        while a._wire(2,W.FETCH,a._id(),bytes(6),"map_fetch"):
            pass
        self.assertEqual(a.byte_window.used(0),295)
        self.assertTrue(a._wire(2,W.REPORT,a._id(),bytes(91),"map_send"))
        self.assertFalse(a._wire(2,W.REPORT,a._id(),bytes(91),"map_retry"))
        self.assertTrue(a._wire(2,W.RECEIPT,a._id(),bytes(20),"map_ack"))
        self.assertEqual(a.stats["max_bytes60"],512)
        self.clock=60.
        self.assertFalse(a._wire(2,W.FETCH,a._id(),bytes(6),"map_fetch"))
        self.clock+=.001
        self.assertTrue(a._wire(2,W.FETCH,a._id(),bytes(6),"map_fetch"))
        self.assertEqual(a.stats["byte_limited"],3)

    def test_dense_hold_is_temporary_and_never_blocks_a_pending_report(self):
        self.clock=100
        ids,book=make_book({1:2,2:2,3:3,4:4,5:5,6:6,7:2},8)
        node=RealtimeNode(Mock(address=1), lambda ctx:MapRouter(ctx,identity=ids[1],roster=book,
            listen=True,dense=True,wall=lambda:EPOCH+int(self.clock)),clock=lambda:self.clock,rng=random.Random(7))
        a=node.router
        for n in (2,3,4,5,7):
            a._remember_peer(n,-70)
        self.assertFalse(a._crowded())
        a._remember_peer(6,-62)
        self.assertTrue(a._crowded())
        a._poll()
        self.assertFalse(node.port.send_to.called)
        a.submit(W.Point(1,2,1,EPOCH+100,2,265905,1279795))
        a._wake()
        self.assertEqual(node.port.send_to.call_args.args[0],2)
        self.clock+=91
        self.assertFalse(a._crowded())

    def test_explicit_choice_only(self):
        from mesh.mapbridge import MapGateway,lock_phone,phone_aad
        from mesh.bleproto import KIND_MSG,Frame,chunk
        self.network()
        a=self.radio[1]
        a.peers[4]=_Neighbour(0,-75)
        self.assertEqual(a.closest(),(1,4))
        outputs=[]
        g=MapGateway(a.ctx,a,bytes([1])*32,outputs.append)
        choice=W.Point(1,4,1,EPOCH,1,265905,1279795)
        msg=lock_phone(g.key,phone_aad(1,g.boot,"up"),choice.text())
        for c in chunk(Frame(KIND_MSG,1,0,1,msg).encode(),1):
            g.on_ble_write(c)
        self.assertEqual(a.snapshot(),[choice])
        self.assertEqual(a.desk,5)
        self.assertEqual(a.pending[choice.key].point.dest,4)


class ScaleRadio(unittest.TestCase):
    def test_same_notice_times_count_unreached_listeners_and_round_up(self):
        from sim.map_reach import summarize
        from sim.map_trial import trial
        base = dict(case="one1000", mode="invited", seed=41, sf=7, radius=200, interval=240,
                    nodes=11, posts=1, receivers=9, receivers60=2, receivers180=5)
        received = [898.99,1.,60.,60.1,120.,179.8,181.,300.,450.]
        row = summarize(base,received)
        self.assertEqual([row[k] for k in ("listeners","n60","n180","n300","n600","n899")],
                         [10,2,5,7,8,9])
        self.assertEqual([row[k] for k in ("t50_s","t90_s","t99_s","t100_s")],[180,899,None,None])
        complete = summarize(dict(base,receivers=10),received+[899])
        self.assertEqual((complete["t99_s"],complete["t100_s"]),(899,899))
        empty = summarize(dict(base,receivers=0,receivers60=0,receivers180=0),[])
        self.assertIsNone(empty["t50_s"])
        for values in (received[:-1], received[:-1]+[900.], received[:-1]+[float("nan")]):
            with self.assertRaises(ValueError):
                summarize(base,values)
        with self.assertRaises(ValueError):
            summarize(dict(base,receivers180=7),received)
        with self.assertRaises(ValueError):
            trial(("town4096","quiet",41,7,200,240),first_receptions=[])

    def test_assigned_first_never_consults_simulator_or_reassigns_an_available_path(self):
        from sim.map_trial import choose_desk
        radio=Mock(spec=("route_for","closest"))
        radio.route_for.return_value=(1,2,3)
        radio.closest.return_value=(1,4)
        self.assertEqual(choose_desk(radio,3,"retain"),3)
        radio.closest.assert_not_called()
        self.assertEqual(choose_desk(radio,3,"auto"),4)
        radio.route_for.return_value=None
        self.assertEqual(choose_desk(radio,3,"retain"),4)
        self.assertEqual(choose_desk(radio,3,"quiet"),3)
        radio.closest.return_value=None
        self.assertEqual(choose_desk(radio,3,"retain"),3)

    def test_local_and_citywide_mobility_share_original_dispatch_and_radio_count(self):
        from sim.map_trial import CASES, deployment
        from sim.municipal import WORKLOADS
        case = WORKLOADS[CASES["town4096"]]
        free, roaming, jobs, original = deployment("town4096", case, 41)
        ward, local, same_jobs, assigned = deployment("wards4096", case, 41)
        self.assertEqual((free, jobs, original), (ward, same_jobs, assigned))
        self.assertEqual((len(local.tracks), len(jobs), len(set(assigned.values()))),
                         (4096, 400, 256))
        side = ward.side / 16
        outside = 0
        for a, track in local.tracks.items():
            self.assertGreater(len(track), 1)
            self.assertNotEqual(track[0][1:], track[1][1:])
            self.assertEqual(local.positions[a], track[0][1:])
            if a in assigned and a % 5 == 0:
                self.assertEqual(roaming.tracks[a], track)
                outside += 1
            else:
                i = assigned.get(a, a) - 3841
                self.assertTrue(all(int(x/side) == i%16 and int(y/side) == i//16
                                    for _, x, y in track))
        self.assertEqual(outside, 768)

    def test_ward_cohorts_include_failures_and_never_infer_mobility_from_outcome(self):
        from sim.map_wards import breakdown
        result = dict(case="wards4096", mode="quiet", seed=41, sf=7, radius=200,
                      interval=240, posts=3, switched=0, desk180=2, directed180=1, ack180=1)
        rows = [dict(src=1,mid=5,switched=0,desk180=1,directed180=1,ack180=1),
                dict(src=5,mid=6,switched=0,desk180=0,directed180=0,ack180=0),
                dict(src=10,mid=7,switched=0,desk180=1,directed180=0,ack180=0)]
        local, city = breakdown(result,rows)
        self.assertEqual((local["posts"],local["desk180"],local["ack180"]), (1,1,1))
        self.assertEqual((city["posts"],city["desk180"],city["ack180"]), (2,1,0))
        for wrong in (rows[:-1], rows[:2]+[rows[1]], rows[:2]+[dict(rows[2],ack180=1)]):
            with self.assertRaises(ValueError):
                breakdown(result,wrong)

    def test_no_invalid_or_nonfinite_audit_metrics(self):
        from sim.map_report import check
        from sim.map_trial import trial
        example = trial(("walk100", "quiet", 41, 7, 200, 240), capacity=True)
        check(example)
        for replacement in ({"all_pairs": -1}, {"air_s": float("nan")},
                            {"seconds": float("inf")}, {"budget60": 250},
                            {"short_fetch": example["control"] + 1},
                            {"relays": example["legs"] + 1}):
            with self.subTest(item=replacement), self.assertRaises(ValueError):
                check({**example, **replacement})

    def test_distance_is_not_hop_count(self):
        from sim.map_distance import least_distance, total_length
        layout={1:(0,0),2:(15,20),3:(10,0),4:(20,0),5:(30,0)}
        # Two hops via station 2, or three shorter links along the line.
        mask={frozenset((a,b)) for a,b in ((1,2),(2,5),(1,3),(3,4),(4,5))}
        m=Simulator.preview_medium(layout,RadioParams(shadowing_sigma_db=0),11,mask)
        self.assertIsNone(least_distance(m,1,5,0,1))
        self.assertEqual(least_distance(m,1,5,0,2),50)
        self.assertEqual(least_distance(m,1,5,0,3),30)
        self.assertEqual(shortest_observed(m,(1,3,4,5),0),2)
        self.assertEqual(total_length(m,(1,2,5),0),50)
        self.assertEqual(total_length(m,(1,3,4,5),0),30)

    def test_distance_observer_does_not_change_transmissions(self):
        from sim.map_distance import run
        from sim.map_trial import trial
        task=("walk100","quiet",41,7,200,240)
        row,legs=run(task)
        details=[]
        self.assertEqual(row,trial(task,outcomes=details))
        self.assertEqual(len(details),row["posts"])
        for key in ("switched","desk180","directed180","ack180"):
            self.assertEqual(sum(r[key] for r in details),row[key])
        self.assertEqual(row["directed180"],len(legs))
        self.assertTrue(any(x["links"]>1 for x in legs))
        self.assertTrue(all(x["optimal_links"] is None or x["optimal_links"]<=x["links"] for x in legs))

    def test_compact_storage_preserves_every_shadow_and_rng(self):
        positions={i+100:(i%25*67,i//25*67) for i in range(512)}
        for noise in (0.,3.):
            p=RadioParams(shadowing_sigma_db=noise)
            seed=78
            m=Medium(positions,p,random.Random(seed))
            rng=random.Random(seed)
            keys=list(positions)
            for i,a in enumerate(keys):
                for b in keys[i+1:]:
                    expected=rng.gauss(0,noise) if noise else 0.
                    self.assertEqual(m._shadow[a,b],expected)
                    self.assertEqual(m._shadow[b,a],expected)
            self.assertEqual(m.rng.random(),rng.random())

    def test_interferer_filter_identical_to_full_scan(self):
        positions={i+1:(i%25*110,i//25*110) for i in range(512)}
        p=RadioParams(sf=7,shadowing_sigma_db=3,pl0_db=49)
        a,b=[Medium(positions,p,random.Random(73)) for _ in range(2)]
        for m in (a,b):
            for n,(x,y) in positions.items():
                m.set_track(n,[(0,x,y),(14,x+25,y+30)])
        a.index_receivers()
        for i in range(30):
            t=9+i*.019
            tx=Transmission(1+(i*191)%512,b"x",None,t,t+.28)
            a.begin(tx)
            b.begin(tx)
            self.assertEqual(a.receptions(tx,lambda _:True),b.receptions(tx,lambda _:True))
        self.assertEqual(a.rng.random(),b.rng.random())

    def test_oracle_is_independent_of_router(self):
        radio=RadioParams(shadowing_sigma_db=0)
        layout={1:(0,0),2:(10,0),3:(20,0)}
        m=Simulator.preview_medium(layout,radio,11)
        self.assertEqual(shortest_observed(m,(1,2,3),0),1)
        self.assertEqual(shortest_observed(m,(1,3),0),1)
        m.mask={frozenset((1,2)),frozenset((2,3))}
        self.assertIsNone(shortest_observed(m,(1,3),0))
        self.assertEqual(shortest_observed(m,(1,2,3),0),2)
        try:
            from sim.map_opportunity import least_links,link_limits
        except ModuleNotFoundError:
            return
        from sim.map_trial import deployment,WORKLOADS
        from sim.mobility import radio_for
        case,site,posts,_=deployment("walk100",WORKLOADS["mobile_busy"],41)
        med=Simulator.preview_medium(site.positions,radio_for(case),41)
        for addr,track in site.tracks.items():
            med.set_track(addr,track)
        limits=link_limits(site,case,41)
        for p in posts[:15]:
            boundary={p.src}
            visited=set(boundary)
            expected=None
            for level in range(1,12):
                boundary={a for n in boundary for a in med.neighbors(n,at=p.t)}-visited
                if p.target in boundary:
                    expected=level
                    break
                visited.update(boundary)
            self.assertEqual(least_links(site,p.src,p.target,p.t,limits),expected)


if __name__=="__main__":
    unittest.main()
