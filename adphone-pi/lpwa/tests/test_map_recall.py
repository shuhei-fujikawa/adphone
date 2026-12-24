"""Bounded, private first-copy pulls at a restarted registered desk."""
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from mesh import mapwire as W
from mesh.mapledger import RadioLedger
from mesh.maprecall import RecallRouter
from mesh.maproute import INV_BYTES, _CONTROL
from mesh.realtime import RealtimeNode
from sim.map_recall import run
from sim.map_trial import EPOCH, make_book


class RecallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.ids, self.book = make_book({i:3 for i in range(1,33)},11)
        self.t = 0.
        self.db = RadioLedger(self.path,3)
        self.db.initialize()

    def station(self, warm=True):
        if warm:
            self.db.start(0)
            self.db.reserve(.5,.3,110)
        self.rf = Mock(address=3)
        self.node = RealtimeNode(self.rf,lambda node: RecallRouter(node,identity=self.ids[3],
                    roster=self.book, wall=lambda:EPOCH+int(self.t),listen=True,
                    ledger=RadioLedger(self.path,3)), clock=lambda:self.t,rng=random.Random(780))
        return self.node.router

    def advance(self, start, stop):
        for self.t in range(start,stop+1,2):
            self.node._run_due_timers()

    def test_no_extra_requests_on_empty_ledger_or_non_desk(self):
        router = self.station(warm=False)
        router.start()
        self.advance(2,200)
        self.assertGreater(router.stats["map_vector"],0)
        self.assertEqual(router.stats["recall_requests"],0)
        for addr,ledger in ((1,RadioLedger(self.path,1)),(3,None)):
            with self.assertRaises(ValueError):
                RecallRouter(Mock(address=addr,random=lambda:random.Random(89)),identity=self.ids[addr],
                             roster=self.book,listen=True,ledger=ledger)

    def offer(self,router,addr,xid,token=b"data"):
        body=_CONTROL.pack(3,0,0,0)+b"\0"+token+bytes(INV_BYTES)
        raw=W.seal(self.ids[addr],self.book,W.VECTOR,addr,32,EPOCH+int(self.t),xid,body)
        router.on_receive(raw,-91)

    def test_only_fresh_unfamiliar_advertisements_can_trigger_extra_traffic(self):
        router=self.station()
        router._remember_peer(1,-80)
        self.offer(router,2,1,bytes(4))
        self.assertIsNone(router._select_recovery_peer(0))
        self.offer(router,2,2)
        self.assertEqual(router._select_recovery_peer(0),2)
        self.t=46
        router._remember_peer(2,-80)
        self.assertIsNone(router._select_recovery_peer(46))
        self.advance(46,210)
        self.assertEqual(router.stats["recall_requests"],0)

    def test_queries_are_unicast_authenticated_time_limited_and_capped(self):
        router = self.station()
        self.assertFalse(router.records)
        transmissions=[]
        self.rf.send_to.side_effect=lambda addr,frame:transmissions.append((addr,frame,self.t))
        for t in range(0,180,30):
            self.t=t
            for peer in (1,2,4,5):
                self.offer(router,peer,t+peer)
            self.advance(t+2,t+30)
        at_end=router.stats["recall_requests"]
        self.assertGreater(at_end,0)
        self.assertLessEqual(at_end,4)
        seen=set()
        for addr, frame, t in transmissions:
            self.assertIn(addr,self.ids)
            self.assertNotEqual(addr,3)
            self.assertLessEqual(len(frame)+10,200)
            # Use the receiver's ordinary protocol to check the wire type.
            kind,src,stamp,xid,target,_=W.unseal(frame,self.ids[addr],self.book,addr,EPOCH+t,True)
            self.assertEqual((src,target,stamp),(3,addr,EPOCH+t))
            if kind==W.ASK:
                self.assertLess(stamp-EPOCH,180)
                seen.add(xid)
            else:
                self.assertEqual(kind,W.VECTOR)
        self.assertEqual(len(seen),router.stats["recall_sent"])
        self.assertGreater(len(seen),0)
        router.start()
        self.advance(182,430)
        self.assertEqual(at_end,router.stats["recall_requests"])

    def test_recovery_stops_on_named_copy_without_ack_or_persistence(self):
        router = self.station()
        p = W.Point(1,3,41,EPOCH,2,265500,1279200)
        router._accept(p,p.signed(self.ids[1],self.book),None)
        self.advance(2,200)
        self.assertIn(p,router.snapshot())
        self.assertEqual((router.stats["recall_requests"],router.stats["map_ack"]),(0,0))
        self.assertNotIn(p.pack(),self.db.path.read_bytes())
        self.t=901
        self.assertNotIn(p,router.snapshot())

    def test_crowded_or_failed_ledger_never_grants_free_pulls(self):
        router = self.station()
        for a in self.ids:
            if a!=3:
                router._remember_peer(a,-92)
        self.advance(2,50)
        self.assertEqual(router.stats["recall_requests"],0)
        self.db.path.unlink()
        self.advance(52,200)
        self.assertTrue(router.accounting_fault)
        self.assertEqual(router.stats["recall_sent"],0)

    def test_lost_all_replicas_or_no_contact_is_not_success(self):
        for case in ("isolated","all_reboot"):
            row = run(case,"recall",1)
            self.assertEqual((row["before"],row["confirmed"]),(1,1))
            self.assertEqual((row["visible"],row["return_s"]),(0,""))
        self.assertEqual(run("same","recall",1)["visible"],1)
