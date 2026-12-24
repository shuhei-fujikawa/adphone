"""Restart, budget, and failure tests with real temporary SQLite files and fake radios."""
from __future__ import annotations

import configparser
import multiprocessing
import os
import random
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from mesh import map_setup, mapwire as W
from mesh.mapbridge import MapGateway, unlock_phone
from mesh.config import load_mesh_config, make_router_factory
from mesh.mapdispatch import ContactRouter, DispatchRouter
from mesh.mapledger import LedgerError, RadioLedger
from mesh.maproute import MapRouter
from mesh.realtime import RealtimeNode
from sim.map_trial import EPOCH, make_book


def _interrupted_sender(folder, phase):
    """Exit only the spawned test process. No finally clause, no physical UART."""
    if multiprocessing.parent_process() is None:
        raise RuntimeError("requires isolated test child")

    class InterruptedLedger(RadioLedger):
        @contextmanager
        def _transaction(self, read_only=False):
            with super()._transaction(read_only) as db:
                yield db
                if self._owner is not None and phase == "before":
                    os._exit(71)
            if self._owner is not None and phase == "committed":
                os._exit(72)

    def mock_write(addr, raw):
        if phase == "handoff" and addr == 2 and len(raw)+10 == 138:
            os._exit(73)
        raise AssertionError("unexpected handoff")

    ids, book = make_book({1:2, 2:2}, 105)
    def create(ctx):
        return MapRouter(ctx, identity=ids[1], roster=book, listen=True, sf=9,
                         wall=lambda:EPOCH, bytes_per_minute=512, ledger=InterruptedLedger(folder,1))
    port = Mock(address=1)
    port.send_to.side_effect = mock_write
    r = RealtimeNode(port, create, clock=lambda:0., rng=random.Random(85)).router
    point = W.Point(1, 2, 42, EPOCH, 1, 265505, 1279555)
    r._wire(2, W.REPORT, 2342, point.signed(ids[1], book), "map_send", point)
    raise AssertionError("failure not exercised")


class LedgerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = RadioLedger(self.root, 1)
        self.db.initialize()
        self.ids, self.book = make_book({1:2, 2:2}, 105)
        self.t = 0.
        self.point = W.Point(1, 2, 42, EPOCH, 1, 265505, 1279555)
        self.events = []

    def router(self, **kw):
        self.port = Mock(address=1)
        def create(ctx):
            return MapRouter(ctx, identity=self.ids[1], roster=self.book, listen=True, sf=9,
                             wall=lambda: EPOCH+int(self.t), bytes_per_minute=512,
                             ledger=RadioLedger(self.root,1),
                             on_event=lambda k, i: self.events.append(k), **kw)
        return RealtimeNode(self.port, create, clock=lambda:self.t, rng=random.Random(85)).router

    def charge(self, router):
        return router._wire(2, W.REPORT, 2342, self.point.signed(self.ids[1], self.book),
                            "map_send", self.point)

    def test_persist_before_uart_and_keep_charge_after_short_write(self):
        def interrupted(addr, raw):
            with closing(sqlite3.connect(self.db.path)) as db:
                self.assertEqual(db.execute("SELECT size FROM charges").fetchone(), (len(raw)+10,))
            raise OSError("uncertain handoff")
        r = self.router()
        self.port.send_to.side_effect = interrupted
        self.assertFalse(self.charge(r))
        self.assertEqual(r.stats["send_error"], 1)
        self.t = -500000.
        reboot = self.router()
        self.assertEqual(reboot.stats["restored"], 1)
        self.assertEqual(reboot.byte_window.used(self.t), 138)
        self.assertGreater(reboot.air.used(self.t), .1)
        self.assertNotIn(self.point.pack(), self.db.path.read_bytes())
        self.assertNotIn(self.point.text(), self.db.path.read_bytes())
        self.assertFalse(reboot.records or reboot.pending)

    def test_process_exit_before_commit(self):
        self._exit_at("before",71,2)

    def test_process_exit_after_commit_before_handoff(self):
        self._exit_at("committed",72,3)

    def test_process_exit_during_handoff(self):
        self._exit_at("handoff",73,3)

    def _exit_at(self, phase, code, restored):
        r = self.router()
        self.assertTrue(self.charge(r))
        self.assertTrue(self.charge(r))
        child = multiprocessing.get_context("spawn").Process(
            target=_interrupted_sender, args=(self.root,phase))
        child.start()
        try:
            child.join(timeout=30)
            self.assertEqual(child.exitcode,code)
        finally:
            if child.is_alive():
                child.terminate()
                child.join(timeout=10)
            child.close()
        reboot = self.router()
        self.assertEqual(reboot.stats["restored"],restored)
        self.assertEqual(reboot.byte_window.used(0),138*restored)
        if phase=="before":
            self.assertTrue(self.charge(reboot))
        self.assertFalse(self.charge(reboot))
        self.assertEqual(reboot.stats["byte_limited"],1)
        self.assertEqual(self.port.send_to.call_count,int(phase=="before"))
        self.assertFalse(reboot.records or reboot.pending)
        self.db.check()

    def test_restarts_do_not_grant_a_fresh_byte_or_time_window(self):
        r = self.router()
        for _ in range(3):
            self.assertTrue(self.charge(r))
        reboot = self.router()
        self.assertFalse(self.charge(reboot))
        self.assertEqual(reboot.stats["byte_limited"], 1)
        self.t = 60.
        self.assertFalse(self.charge(reboot))
        self.t = 60.01
        self.assertTrue(self.charge(reboot))
        r2 = self.router(airtime_budget=1.)
        self.assertFalse(self.charge(r2))
        self.assertEqual(r2.stats["air_limited"], 1)
        self.t += 3600.01
        self.assertTrue(self.charge(r2))
        self.assertEqual(self.router().stats["restored"], 1)

    def test_ages_preserved_only_up_to_last_commit(self):
        self.db.start(200)
        self.db.reserve(200, 0.8, 140)
        self.db.reserve(280, 0.5, 100)
        self.t = 0
        r = self.router()
        self.assertEqual(r.byte_window.used(0), 100)
        self.assertAlmostEqual(r.air.used(0), 1.3)
        self.assertEqual(r.air.since(0, 60), .5)

    def test_fenced_after_second_writer_starts(self):
        r = self.router()
        old_port = self.port
        self.db.start(1)
        with self.assertLogs("mesh.maproute", level="ERROR"):
            self.assertFalse(self.charge(r))
        self.assertFalse(self.charge(r))
        self.assertTrue(r.accounting_fault)
        self.assertEqual(self.events, ["map_accounting_fault"])
        self.assertFalse(old_port.send_to.called or old_port.send.called)
        with self.assertRaises(ValueError):
            r.submit(self.point)

    def test_pairing_repeats_failure_without_exposing_exception_or_transmitting(self):
        r = self.router()
        g = MapGateway(r.ctx, r, b"t"*32, Mock())
        r.on_event = g.on_event
        sent = []
        g._send = lambda frame: sent.append(unlock_phone(g.key, g._down, frame.payload))
        g._meter()
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent.pop().startswith(b"MSUM|"))
        with patch.object(r.ledger, "reserve", side_effect=LedgerError("private test error")):
            self.assertFalse(self.charge(r))
        self.assertTrue(r.accounting_fault)
        self.assertEqual(sent, [b"TXSTOP|1|1|ledger"])
        g._sync(b"local-read")
        self.assertEqual(sent.count(b"TXSTOP|1|1|ledger"), 2)
        self.assertTrue(any(v.startswith(b"READY|") for v in sent))
        self.assertNotIn(b"private", b" ".join(sent))
        self.assertFalse(self.charge(r))
        self.port.send.assert_not_called()
        self.port.send_to.assert_not_called()

    def test_rollback_and_storage_error_disable_transmissions(self):
        self.db.start(7)
        self.db.reserve(9, 0.4, 124)
        with self.assertRaises(LedgerError):
            self.db.reserve(8, 0.5, 123)
        r = self.router()
        with patch("mesh.mapledger.sqlite3.connect", side_effect=sqlite3.OperationalError("full")):
            with self.assertLogs("mesh.maproute", level="ERROR"):
                self.assertFalse(self.charge(r))
        self.assertFalse(self.port.send_to.called or self.charge(r))
        self.assertEqual(self.router().stats["restored"], 1)

    def test_invalid_ledger_never_recreated(self):
        with self.assertRaises(FileExistsError):
            self.db.initialize()
        with self.assertRaises(LedgerError):
            RadioLedger(self.root, 2).check()
        self.db.start(0)
        self.db.reserve(0, .6, 100)
        with closing(sqlite3.connect(self.db.path)) as db:
            db.execute("DELETE FROM charges")
            db.commit()
        with self.assertRaises(LedgerError):
            self.router()
        self.db.path.write_bytes(b"not a database")
        with self.assertRaises(LedgerError):
            self.router()
        self.db.path.unlink()
        with self.assertRaises(LedgerError):
            self.router()
        self.assertFalse(self.db.path.exists())

    def test_configuration_check_is_read_only_and_does_not_claim_ownership(self):
        cards = [self.root/"a.json", self.root/"b.json"]
        map_setup.init(self.root, 1, 2, "A", cards[0])
        map_setup.init(self.root/"b", 2, 2, "B", cards[1])
        pin = map_setup.roster(cards, self.root/"map-roster.json")
        path = self.root/"setting.ini"
        config = configparser.ConfigParser()
        section = "E220-900JP"
        config[section] = dict(own_address="1", sf="9", routing="map", map_listen="on",
                               map_roster_sha256=pin, state_dir=str(self.root), map_service="dispatch",
                               map_accounting="durable", hop_limit="7")
        with path.open("w", encoding="utf8") as f:
            config.write(f)
        self.db.start(33)
        before = self.db.path.read_bytes()
        info = map_setup.check(path)
        self.assertEqual((info["accounting"],info["service"]), ("durable","dispatch"))
        self.assertFalse(info["hardware_checked"])
        self.assertEqual(before, self.db.path.read_bytes())
        self.db.reserve(34, .55, 140)
        factory, _, _ = make_router_factory(load_mesh_config(config, str(path)))
        r = RealtimeNode(Mock(address=1), factory).router
        self.assertIsInstance(r, DispatchRouter)
        self.assertEqual(r.stats["restored"], 1)
        config[section]["map_service"] = "contact"
        factory, _, _ = make_router_factory(load_mesh_config(config, str(path)))
        r = RealtimeNode(Mock(address=1), factory).router
        self.assertIsInstance(r, ContactRouter)
        self.assertFalse(r.quick_fetch or r.gradient)

    def test_fail_on_incompatible_options_but_leave_routed_alone(self):
        cfg = configparser.ConfigParser()
        base = dict(routing="map", own_address="1", map_listen="on", map_service="dispatch")
        for wrong in (dict(map_paths="alternates"), dict(map_listen="off"), dict(map_quick_fetch="invited"),
                      dict(map_paths="compact", map_service="community"),
                      dict(map_paths="distances", map_service="contact"),
                      dict(map_quick_fetch="on", map_service="notice"),
                      dict(map_service="recall"),dict(map_service="recall",map_paths="compact",map_accounting="durable"),
                      dict(transmitting_power="20"), dict(rssi_byte_flag="2"),
                      dict(map_quick_fetch="dense"), dict(map_service="noise"), dict(map_accounting="silent")):
            cfg["E220-900JP"] = base | wrong
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                load_mesh_config(cfg, "setting.ini")
        cfg["E220-900JP"] = base | dict(routing="routed", map_accounting="durable")
        mc = load_mesh_config(cfg, "setting.ini")
        self.assertEqual((mc.map_service, mc.map_accounting), ("standard","volatile"))
