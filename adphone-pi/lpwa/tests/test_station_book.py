# -*- coding: utf-8 -*-
"""仮の局だけで公開情報の事前配布から初回の個別報告まで確認。"""
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mesh import packet as P
from mesh.config import MeshConfig, SECTION, make_router_factory
from mesh.identity import Identity
from mesh.nodedb import NodeDB
from test_mesh_v2 import _Ctx
from tools.station_book import card, main, parse_card, read_book, register


class StationBookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cards = self.root / "cards"
        self.cards.mkdir()
        self.a, self.b, self.hub = (self.provision(n) for n in (1, 2, 250))
        for mc in (self.a, self.b, self.hub):
            (self.cards / f"{mc.address}.adpc").write_bytes(card(mc))
        self.book, self.checked = read_book(self.cards)

    def provision(self, number, fixture=None):
        mc = MeshConfig(number, state_dir=str(self.root / str(number)), node_name=f"局{number}",
                        contact_stations=(250,) if number < 250 else (), hop_limit=7, airtime_cap_mode="priority",
                        mobile_routing=True, municipal_routing=True)
        path = Path(mc.identity_path)
        path.parent.mkdir()
        path.write_bytes(bytes([fixture or number]) * 64)
        return mc

    def test_hub_and_devices_can_use_the_first_data_without_announcing_a_location(self):
        self.assertEqual(register(self.hub, self.cards, self.checked), (2, 0))
        self.assertEqual(register(self.a, self.cards, self.checked, contacts_only=True), (1, 0))
        a = make_router_factory(self.a)[0](_Ctx(self.a.address))
        b = make_router_factory(self.hub)[0](_Ctx(self.hub.address))
        self.assertEqual(set(a.nodedb.nodes), {250})
        self.assertEqual(set(b.nodedb.nodes), {1, 2})
        self.assertEqual(a.nodedb.get(250).last_heard, 0.)
        self.assertFalse(a.nodedb.presence or a.nodedb.neighbors or a._near_target(250))
        self.assertIsNone(a.route_for(250))
        inbox = []
        b.ctx.deliver = inbox.append
        a.send(250, b"ADPR|1|12345678|1797902400|1|250|OK")
        self.assertEqual(P.Packet.decode(a.ctx.sent[0]).type, P.TYPE_DATA)
        b.on_receive(a.ctx.sent[0], -105)
        a.on_receive(b.ctx.sent[0], -102)
        self.assertEqual((a.stats.acked, len(inbox)), (1, 1))

    def test_full_book_does_not_turn_registered_peers_into_radio_observations(self):
        # 一時ディレクトリの試験局のみ。最後に生成した1000番局から受付へ送る。
        tmp = self.provision(3)
        for addr in range(3, 1001):
            if addr == self.hub.address:
                continue
            peer = replace(tmp, address=addr, node_name=f"局{addr}")
            Path(peer.identity_path).write_bytes(os.urandom(64))
            (self.cards / f"{addr}.adpc").write_bytes(card(peer))
        book, checked = read_book(self.cards)
        self.assertEqual(len(book), 1000)
        self.assertEqual(register(self.hub, self.cards, checked), (999, 0))
        self.assertEqual(register(peer, self.cards, checked, contacts_only=True), (1, 0))
        target = make_router_factory(self.hub)[0](_Ctx(self.hub.address))
        origin = make_router_factory(peer)[0](_Ctx(peer.address))
        self.assertEqual(len(target.nodedb.nodes), 999)
        self.assertEqual(target.nodedb.get(1000).name, "局1000")
        self.assertFalse(target.nodedb.presence or target.nodedb.neighbors)
        self.assertIsNone(target.route_for(1000))
        self.assertEqual(set(origin.nodedb.nodes), {250})
        inbox = []
        target.ctx.deliver = inbox.append
        origin.send(250, b"ADPR|1|12345678|1797902400|1000|250|OK")
        target.on_receive(origin.ctx.sent[0], -98)
        origin.on_receive(target.ctx.sent[0], -98)
        self.assertEqual((len(inbox), origin.stats.acked), (1, 1))

    def test_same_card_is_a_noop_even_with_real_observations(self):
        register(self.hub, self.cards, self.checked)
        path = Path(self.hub.nodedb_path)
        db = NodeDB(str(path))
        db.heard(1, 2, 2, -99, 1101.2)
        db.save()
        old = path.read_bytes()
        self.assertEqual(register(self.hub, self.cards, self.checked), (0, 2))
        self.assertEqual(path.read_bytes(), old)

    def test_no_partial_registration_if_the_last_entry_conflicts(self):
        path = Path(self.hub.nodedb_path)
        db = NodeDB(str(path))
        other = self.provision(4)
        db.learn(2, parse_card(card(other))[1], 42)
        old = path.read_bytes()
        with self.assertRaises(ValueError):
            register(self.hub, self.cards, self.checked)
        self.assertEqual(path.read_bytes(), old)
        self.assertIsNone(NodeDB(str(path)).get(1))

    def test_duplicate_keys_duplicate_station_and_incomplete_roster(self):
        for mc in (self.a, self.provision(5, fixture=1)):
            with tempfile.TemporaryDirectory() as tmp:
                d = Path(tmp)
                (d / "extra.adpc").write_bytes(card(mc))
                (d / "own.adpc").write_bytes(card(self.a))
                with self.assertRaises(ValueError):
                    read_book(d)
        with self.assertRaises(ValueError):
            register(replace(self.a, contact_stations=(2, 99)), self.cards, self.checked, contacts_only=True)
        with self.assertRaises(ValueError):
            register(self.a, self.cards, "unreviewed")
        self.assertFalse(Path(self.a.nodedb_path).exists())

    def test_invalid_card_fails_and_export_does_not_generate_private_files(self):
        raw = card(self.a)
        packets = (raw[:-1], raw[:-1] + bytes([raw[-1] ^ 1]), b"", raw * 2,
                   replace(P.Packet.decode(raw), msg_id=1).encode())
        for data in packets:
            with self.assertRaises(ValueError):
                parse_card(data)
        missing = MeshConfig(42, state_dir=str(self.root / "missing"))
        with self.assertRaises(OSError):
            card(missing)
        self.assertFalse(Path(missing.identity_path).exists())
        for text in ("a\tb", "本部本部本部", "end\n"):
            with self.assertRaises(ValueError):
                card(replace(self.a, node_name=text))
        private = Path(self.a.identity_path).read_bytes()
        self.assertNotIn(private[:32], raw)
        self.assertEqual(Identity.from_seed(private).ed_pub, parse_card(raw)[1].ed_pub)

    def test_review_digest_depends_on_contents_and_not_file_names(self):
        other = self.root / "other"
        other.mkdir()
        for mc in (self.hub, self.b, self.a):
            (other / f"local-{mc.address}.adpc").write_bytes(card(mc))
        self.assertEqual(read_book(other), (self.book, self.checked))
        (other / "local-2.adpc").write_bytes(card(replace(self.b, node_name="別館")))
        with self.assertRaises(ValueError):
            register(self.hub, other, self.checked)
        self.assertFalse(Path(self.hub.nodedb_path).exists())

    def test_commands_only_export_public_card_and_the_requested_peers(self):
        ini = self.root / "setting.ini"
        ini.write_text(f"[{SECTION}]\nown_address=1\nnode_name=局1\nstate_dir={self.a.state_dir}\n"
                       "contact_stations=250\n", encoding="utf-8")
        directory = self.root / "public"
        text = StringIO()
        with redirect_stdout(text):
            main(["export", str(ini), str(directory)])
            main(["review", str(self.cards)])
            main(["apply", str(ini), str(self.cards), "--reviewed", self.checked, "--contacts-only"])
        self.assertEqual([p.name for p in directory.iterdir()], ["1.adpc"])
        self.assertEqual((directory / "1.adpc").read_bytes(), card(self.a))
        self.assertIn(self.checked, text.getvalue())
        self.assertEqual(set(NodeDB(self.a.nodedb_path).nodes), {250})
