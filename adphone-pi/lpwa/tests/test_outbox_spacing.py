"""Clock-controlled recovery using the actual SQLite outbox and v2 status machine."""
from __future__ import annotations

import configparser
import unittest
from types import SimpleNamespace

from mesh import bleproto as B
from mesh.config import load_mesh_config
from mesh.core import MessageKey
from mesh.gateway import MeshGateway
from mesh.store import Store
from sim.engine import Simulator


class OutboxSpacing(unittest.TestCase):
    def setup_gateway(self, spacing=12., hold_sec=86400., **kw):
        self.sent = []
        self.offset = 0.
        self.store = Store(hold_sec=hold_sec)
        self.addCleanup(self.store.close)

        def send(dest, payload):
            self.sent.append((self.sim.now, dest, payload))
            return MessageKey(1, 1000+len(self.sent))

        router = SimpleNamespace(start=lambda:None, send=send, nodedb=SimpleNamespace(presence={}))
        self.sim = Simulator({1:(0.,0.)},lambda ctx:router)
        self.gw = MeshGateway(self.sim.nodes[1],router,self.store,lambda data:None,
                              wall=lambda:self.sim.now+self.offset, outbox_spacing_sec=spacing, **kw)

    def queue(self, i, at=0., state=B.ST_WAITING, dest=2, created=0.):
        row = self.store.add_outbox(None, i, dest, str(i).encode(), created)
        self.store.update_outbox(row, created, state=state, next_try_at=at)
        return row

    def test_one_timer_respects_periodic_tick_and_reboot_backlog(self):
        self.setup_gateway()
        for i in range(1,7):
            self.queue(i, state=B.ST_SENT if i%2 else B.ST_QUEUED)
        self.gw.start()
        self.sim.run(64.)
        self.assertEqual([s[0] for s in self.sent],[1.,13.,25.,37.,49.,61.])
        self.assertEqual({s[2] for s in self.sent},{str(n).encode() for n in range(1,7)})

    def test_due_order_after_acceleration_and_stale_ack(self):
        self.setup_gateway(resend_on_recovery=True, recovery_jitter=0.)
        ids = [self.queue(i, at=300.) for i in (1,2,3)]
        self.gw.start()
        self.gw.router.nodedb.presence[2] = SimpleNamespace(last_seen=2.)
        self.sim.run(6.)
        self.assertEqual(self.sent,[(5.,2,b"1")])
        self.store.update_outbox(ids[1],6.,state=B.ST_DELIVERED)
        self.sim.run(62.)
        self.assertEqual(self.sent,[(5.,2,b"1"),(17.,2,b"3")])
        self.assertEqual(self.store.outbox_get(ids[1]).state,B.ST_DELIVERED)

    def test_expiry_checked_at_release_time(self):
        self.setup_gateway(hold_sec=9.)
        r1, r2 = self.queue(1),self.queue(2)
        self.gw.start()
        self.sim.run(14.)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.store.outbox_get(r1).state,B.ST_SENT)
        self.assertEqual(self.store.outbox_get(r2).state,B.ST_FAILED)

    def test_coalesced_timer_does_not_lose_other_due_times(self):
        self.setup_gateway(spacing=3.)
        self.queue(1, at=8.)
        self.queue(2, at=3.)
        self.gw.start()
        for t in (8.,3.,7.):
            self.gw._arm_release(t)
        self.sim.run(20.)
        self.assertEqual(self.sent, [(3.,2,b"2"),(8.,2,b"1")])

    def test_recheck_retries_after_wall_adjustment(self):
        self.setup_gateway()
        self.queue(1)
        self.queue(2)
        self.gw.start()
        self.sim.run(2.)
        self.offset = -100.
        self.sim.run(25.)
        self.assertEqual(len(self.sent),1)
        self.offset = 0.
        self.sim.run(35.)
        self.assertEqual(len(self.sent),2)

    def test_zero_preserves_legacy_burst(self):
        self.setup_gateway(spacing=0.)
        self.queue(1)
        self.queue(2)
        self.gw.start()
        self.sim.run(3.)
        self.assertEqual([s[0] for s in self.sent], [1.,1.])

    def test_configuration(self):
        cfg = configparser.ConfigParser()
        for route,gap in (("map","2"), ("flood","10"), ("routed","nan"),
                          ("routed","-1"), ("routed","0.99"), ("routed","61")):
            cfg["E220-900JP"] = dict(routing=route, own_address="1", outbox_spacing_sec=gap)
            with self.subTest(route=route,gap=gap), self.assertRaises(ValueError):
                load_mesh_config(cfg,"x.ini")
        cfg["E220-900JP"] = dict(routing="routed", own_address="1", outbox_spacing_sec="12")
        self.assertEqual(load_mesh_config(cfg,"x.ini").outbox_spacing_sec,12.)
