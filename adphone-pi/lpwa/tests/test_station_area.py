"""Phone observation, volatile inbox, bounded radio coverage and status tests."""
from __future__ import annotations

import configparser
import json
import unittest

from mesh import bleproto as B, packet as P, station_area as area
from mesh.config import load_mesh_config
from mesh.core import Delivery
from mesh.envelope import payload_for_log, wrap_app_mid
from mesh.gateway import MeshGateway, hello_payload
from mesh.reliable import ReliableRouter
from mesh.store import Store
from sim.engine import Simulator
from sim.radio import RadioParams
from sim.scenarios import line, _share_keys
from sim.station_drill import probe
from sim.station_handoff import account, evaluate


def code(src=1, at=1797902398, cell="127979,26591", signal="L"):
    return f"ADST|1|deadbeef|{at}|{src}|{cell}|{signal}".encode()


class HandheldDrill(unittest.TestCase):
    def test_late_radio_ack_is_not_phone_delivery(self):
        result = {"arrival": 1.8, "ack": 2.4}
        self.assertEqual(account(1, -1, {}), (1, 1, 0, 0, 0, 0, 0))
        self.assertEqual(account(1, 7, {}), (1, 1, 1, 0, 0, 0, 0))
        self.assertEqual(account(1, 10, result), (1, 1, 1, 1, 1, 1, 0))
        self.assertEqual(account(1, 11, result), (1, 1, 1, 1, 1, 1, 1))

    def test_identical_handoff_time_gives_same_result(self):
        row = dict(age=50, speed=0, dx=0, dy=0, check=15, hint=1, contact=68)
        modes = {name: row for name in ("matched", "guided", "uniform", "entry")}
        result = evaluate(((7321, 0, 0), modes))
        self.assertEqual(len({values for _, values in result}), 1)
        self.assertTrue(result[0][1][3])
        del modes["entry"]
        with self.assertRaises(ValueError):
            evaluate(((7321, 0, 0), modes))

    def test_local_connection_and_end_to_end_ack_are_distinct(self):
        linked, split = probe(True), probe(False)
        self.assertTrue(linked["relay"])
        self.assertGreater(linked["arrived_s"], 0)
        self.assertGreater(linked["ack_s"], linked["arrived_s"])
        self.assertTrue(split["relay"])
        self.assertIsNone(split["arrived_s"])
        self.assertIsNone(split["ack_s"])


class Reports(unittest.TestCase):
    def test_area_not_printed_in_bridge_or_radio_log(self):
        for raw in (code(), b"ADZN|1|area"):
            for body in (raw, wrap_app_mid(77, raw)):
                self.assertEqual(payload_for_log(body), "[位置の共有・本文非表示]")
        self.assertEqual(payload_for_log(b"regular chat"), "regular chat")

    def test_grammar_and_sender(self):
        self.assertEqual(area.timestamp(code(12), 12), 1797902398)
        self.assertIsNotNone(area.timestamp(code(0, cell="-180000,-89000"), 0))
        self.assertIsNotNone(area.timestamp(code(65534, signal="A"), 65534))
        for msg in [code(3), code() + b"\n", code() + b"|name", code(cell="127.1234,26"),
                    code(cell="180000,600"), code(cell="99,89000"), code(cell="-0,1"),
                    code(cell="021,2"), code(at=8765), code(signal="D"), code().replace(b"|1|", b"|2|")]:
            self.assertIsNone(area.timestamp(msg, 1))
        self.assertIsNone(area.timestamp(code(65535), 65535))

    def test_duplicates_and_ack_cannot_refresh_ttl(self):
        items = area.StationAreas()
        self.assertTrue(items.observe(1, code(), 0))
        self.assertFalse(items.observe(1, code(), 180))
        self.assertTrue(items.observe(1, code(signal="A"), 190))
        self.assertFalse(items.observe(1, code(), 200))
        self.assertEqual(items.latest(239), [(1, code(signal="A"))])
        self.assertEqual(items.latest(240), [])

    def test_same_time_disagreement_is_hidden_until_move(self):
        items = area.StationAreas()
        self.assertTrue(items.observe(1, code(), 0))
        self.assertTrue(items.observe(1, code(cell="99,98"), 1))
        self.assertFalse(items.observe(1, code(), 2))
        self.assertEqual(items.latest(3), [])
        newer = code(at=1797902400, cell="99,97")
        self.assertTrue(items.observe(1, newer, 4))
        self.assertFalse(items.observe(1, code(), 5))
        self.assertEqual(items.latest(6), [(1, newer)])

    def test_memory_and_replay_caps(self):
        items = area.StationAreas()
        for n in range(area.LIMIT+3):
            items.observe(n, code(n), 0)
        self.assertEqual(len(items._items), area.LIMIT)
        self.assertEqual(len(items.latest(1)), area.REPLAY)
        self.assertEqual(items.latest(1)[-1][0], area.LIMIT+2)
        self.assertEqual(items.latest(241), [])

    def test_settings(self):
        cfg = configparser.ConfigParser()
        cfg["E220-900JP"] = {"own_address": "4"}
        self.assertEqual(load_mesh_config(cfg, "setting.ini").station_area_hops, 1)
        for n in [0, 1, 2]:
            cfg["E220-900JP"]["station_area_hops"] = str(n)
            self.assertEqual(load_mesh_config(cfg, "setting.ini").station_area_hops, n)
        for bad in ("-1", "3", "unknown"):
            cfg["E220-900JP"]["station_area_hops"] = bad
            with self.assertRaisesRegex(ValueError, "station_area_hops"):
                load_mesh_config(cfg, "setting.ini")


class Link(unittest.TestCase):
    def setup_line(self, *, hops=1, known=True, **opts):
        radio = RadioParams(shadowing_sigma_db=0, fading_sigma_db=0, packet_error_rate=0)
        params = dict(hop_limit=7, group_key=bytes(range(32)), announce_interval=None,
                      mobile_routing=True, group_carry=True)
        params.update(opts)
        positions = line(4, radio.nominal_range_m(margin_db=8))
        mask = {frozenset((i, i+1)) for i in range(1, 4)}
        sim = self.sim = Simulator(positions, lambda ctx: ReliableRouter(ctx, **params),
                                   radio, seed=33, mask=mask)
        if known:
            _share_keys(sim)
        self.frames, self.gw, self.tx = {}, {}, []
        for addr, node in sim.nodes.items():
            store = Store(":memory:")
            self.addCleanup(store.close)
            output = self.frames[addr] = []
            def notify(chunk, reasm=B.Reassembler(), out=output):
                msg = reasm.add(chunk, sim.now)
                if msg:
                    out.append(B.Frame.decode(msg[1]))
            gw = self.gw[addr] = MeshGateway(node, node.router, store, notify, station_area_hops=hops,
                                           msg_dedup=True, wall=lambda: sim.now)
            gw.start()
        sim.air_hooks.append(lambda tx: self.tx.append(P.Packet.decode(tx.pkt)))
        sim.deliver_hooks.append(lambda addr, d: self.gw[addr].on_deliver(d))

    def write(self, src, frame):
        for chunk in B.chunk(frame.encode(), stream=4):
            self.gw[src].on_ble_write(chunk)

    def submit(self, payload, dest=B.BROADCAST, mid=991):
        self.write(1, B.Frame(B.KIND_MSG, mid, dest=dest, payload=payload))
        return [f for f in self.frames[1] if f.kind == B.KIND_STATUS and f.msg_id == mid][-1].payload[0]

    def messages(self, n):
        return [(f.msg_id, f.payload) for f in self.frames[n] if f.kind == B.KIND_MSG]

    def hello(self, n):
        self.frames[n].clear()
        self.write(n, B.Frame(B.KIND_HELLO, payload=hello_payload(b"client01", 0)))
        info = next(f for f in self.frames[n] if f.kind == B.KIND_INFO)
        return json.loads(info.payload)

    def test_direct_one_two_and_regular_chat(self):
        for budget in (0, 1, 2):
            with self.subTest(budget=budget):
                self.setup_line(hops=budget)
                self.assertEqual(self.submit(code()), B.ST_SENT)
                self.sim.run(35)
                for n in range(1, 5):
                    expected = [(0, code())] if 2 <= n <= budget+2 else []
                    self.assertEqual(self.messages(n), expected)
                    self.assertEqual(self.gw[n].store.last_seq(), 0)
                    self.assertEqual(self.gw[n].store.db.execute("select count(*) from outbox").fetchone()[0], 0)
                    self.assertFalse(self.sim.nodes[n].router._carry.items)
                self.assertEqual(self.hello(2)["area_hops"], budget)
                self.assertEqual(self.messages(2), [(0, code())])
                self.assertFalse(self.sim.nodes[1].router._bcast_waits)
                self.assertTrue(all(p.hop_start <= budget for p in self.tx))
                self.assertEqual(sum(p.type == P.TYPE_GROUP_DATA and p.hops_taken == 0 for p in self.tx), 1)
                self.assertEqual(self.submit(b"chat", mid=992), B.ST_SENT)
                self.sim.run(90)
                self.assertIn((1, b"chat"), self.messages(4))
                self.assertEqual(self.sim.nodes[1].router.hop_limit, 7)
                self.sim.run(300)
                self.hello(2)
                self.assertEqual(self.messages(2), [(1, b"chat")])

    def test_unknown_sender_no_fan_out(self):
        self.setup_line(known=False)
        self.assertEqual(self.submit(code()), B.ST_SENT)
        self.sim.run(70)
        self.assertEqual(self.messages(2), [(0, code())])
        self.assertFalse(self.messages(4))
        self.assertFalse([p for p in self.tx if not p.is_broadcast])
        for node in self.sim.nodes.values():
            self.assertEqual(node.router.stats.key_requests, 0)
            self.assertFalse(node.router._passive_rx)

    def test_legacy_envelope_no_position_carry_or_inbox(self):
        self.setup_line()
        self.sim.nodes[1].router.send(B.BROADCAST, wrap_app_mid(100, code()))
        self.sim.run(20)
        self.assertEqual(self.messages(2), [(0, code())])
        self.assertFalse(self.sim.nodes[2].router._carry.items)
        self.assertEqual(self.gw[2].store.last_seq(), 0)

    def test_without_announcement_no_delivery_and_no_key_request(self):
        self.setup_line(known=False)
        self.sim.nodes[1].router._send_group(code(), 1, passive=True)
        self.sim.run(10)
        self.assertFalse(self.messages(2))
        self.assertIn(1, self.sim.nodes[2].router._passive_rx)
        self.sim.run(80)
        self.assertFalse(self.sim.nodes[2].router._passive_rx)
        self.assertFalse(self.messages(2))
        self.assertFalse([p for p in self.tx if p.type == P.TYPE_ANNOUNCE])
        self.sim.nodes[1].router.send(B.BROADCAST, b"chat")
        self.sim.run(100)
        self.assertGreater(self.sim.nodes[2].router.stats.key_requests, 0)

    def test_wrong_source_bad_target_and_rate(self):
        self.setup_line()
        self.assertEqual(self.submit(code(2)), B.ST_FAILED)
        self.assertEqual(self.submit(code(), dest=3), B.ST_FAILED)
        self.assertEqual(self.submit(code()+b"bad"), B.ST_FAILED)
        self.assertEqual(self.submit(code()), B.ST_SENT)
        self.sim.run(119)
        self.assertEqual(self.submit(code(at=1797902517)), B.ST_FAILED)
        self.sim.run(120)
        self.assertEqual(self.submit(code(at=1797902518)), B.ST_SENT)
        self.gw[3].on_deliver(Delivery(2, B.BROADCAST, 8, code(4), 1))
        self.gw[3].on_deliver(Delivery(2, 3, 9, code(2), 1))
        self.assertEqual(self.gw[3].store.last_seq(), 0)
        self.assertNotIn((0, code(4)), self.messages(3))
        self.assertNotIn((0, code(2)), self.messages(3))

    def test_cap_or_missing_group_key(self):
        for opts in (dict(airtime_cap_mode="priority", airtime_budget=.001), dict(group_key=None)):
            self.setup_line(**opts)
            self.assertEqual(self.submit(code()), B.ST_FAILED)
            self.sim.run(10)
            self.assertFalse(self.tx)

    def test_standard_hop_limit_can_only_shrink_scope(self):
        self.setup_line(hops=2, hop_limit=0)
        self.assertEqual(self.submit(code()), B.ST_SENT)
        self.sim.run(30)
        self.assertTrue(self.tx)
        self.assertTrue(all(p.hop_start == 0 for p in self.tx))
        self.assertFalse(self.messages(3))


if __name__ == "__main__":
    unittest.main()
