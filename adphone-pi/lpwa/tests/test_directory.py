# -*- coding: utf-8 -*-
"""スマホの局一覧を BLE チャンクの境界まで検証する。"""
import configparser
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mesh import bleproto as B
from mesh.config import SECTION, load_mesh_config
from mesh.directory import COLUMNS, MAX_ROWS, PAGE_SIZE
from mesh.gateway import MeshGateway
from mesh.nodedb import NodeInfo
from mesh.reliable import ReliableRouter
from mesh.store import Store
from sim.engine import Simulator
from sim.scenarios import _share_keys


def directory(n, *, pages=True, named=False, stations=(), heard=None, share=False):
    # 大規模な一覧だけを試すときはダミー行を用いる。小規模なケースでは実際の登録処理も通す。
    sim = Simulator({i: (i, 0) for i in range(1, (n if share else 1) + 1)},
                    lambda ctx: ReliableRouter(ctx, announce_interval=None), seed=4144)
    node = sim.nodes[1]
    db = node.router.nodedb
    if share:
        _share_keys(sim)
    else:
        for a in range(2, n + 1):
            db.nodes[a] = NodeInfo(a, b"", b"", name="名護市役所" if named else "")
    sim.run(188)
    if heard is not None:
        db.saw(heard, sim.now - 1, direct=True)
    data = []
    store = Store()
    try:
        gw = MeshGateway(node, node.router, store, data.append,
                         info={"contact_stations": stations}, wall=lambda: sim.now)
        req = B.Frame(B.KIND_NODES_REQ, msg_id=0xDEADBEEF, payload=b"\x01" if pages else b"")
        for part in B.chunk(req.encode(), stream=45):
            gw.on_ble_write(part)
        frames = []
        reassembler = B.Reassembler()
        for part in data:
            done = reassembler.add(part, sim.now)
            if done:
                assert len(done[1]) <= B.MAX_CHUNKS * B.CHUNK_DATA
                frames.append(B.Frame.decode(done[1]))
        return frames, len(data)
    finally:
        store.close()


class DirectoryTest(unittest.TestCase):
    def test_full_snapshot_and_page_boundaries(self):
        for n in (1, 40, 41, 42, 100, 225, 1000, 1025):
            with self.subTest(n=n):
                frames, chunks = directory(n, named=True, share=n in (100, 225))
                self.assertEqual(len(frames), max(1, (n - 2 + PAGE_SIZE) // PAGE_SIZE))
                peers = []
                for i, f in enumerate(frames):
                    self.assertEqual((f.kind, f.src, f.msg_id), (B.KIND_NODE_PAGE, 1, 0xDEADBEEF))
                    p = json.loads(f.payload)
                    self.assertEqual((p["v"], p["i"], p["total"], p["pages"]), (1, i, n - 1, len(frames)))
                    self.assertLessEqual(len(p["rows"]), PAGE_SIZE)
                    for values in p["rows"]:
                        self.assertEqual(len(values), len(COLUMNS))
                        row = dict(zip(COLUMNS, values))
                        self.assertTrue(row["known"])
                        peers.append(row["addr"])
                self.assertEqual(peers, list(range(2, n + 1)))
                self.assertEqual(chunks, sum(len(B.chunk(f.encode())) for f in frames))

    def test_priorities_include_unknown_neighbors_but_do_not_register_them(self):
        frames, _ = directory(1200, stations=(1199, 1200), heard=1220)
        data = json.loads(frames[0].payload)
        self.assertEqual(data["total"], 1200)
        self.assertEqual(sum(len(json.loads(f.payload)["rows"]) for f in frames), MAX_ROWS)
        self.assertEqual([p[0] for p in data["rows"][:3]], [1199, 1200, 1220])
        unknown = dict(zip(COLUMNS, data["rows"][2]))
        self.assertFalse(unknown["known"])
        self.assertEqual(unknown["direct_sec"], 1)

    def test_legacy_one_complete_frame(self):
        for n in (1, 9, 80, 100, 225, 1025):
            with self.subTest(n=n):
                frames, chunks = directory(n, named=True, pages=False, stations=(n,), heard=n - 1 if n >= 9 else None)
                self.assertEqual(len(frames), 1)
                self.assertLessEqual(chunks, B.MAX_CHUNKS)
                f = frames[0]
                self.assertEqual((f.kind, f.msg_id), (B.KIND_NODES, 0))
                rows = json.loads(f.payload)
                if n <= 80:
                    self.assertEqual([r["addr"] for r in rows], list(range(2, n + 1)))
                else:
                    self.assertEqual([r["addr"] for r in rows[:2]], [n, n - 1])
                    self.assertLess(len(rows), n - 1)
                self.assertTrue(all(r["name"] == "名護市役所" and set(r) == set(COLUMNS) for r in rows))

    def test_paced_snapshot_shared_with_two_phones_intersperse_status(self):
        sim = Simulator({1: (0, 0)}, lambda ctx: ReliableRouter(ctx, announce_interval=None), seed=7)
        node = sim.nodes[1]
        db = node.router.nodedb
        for i in range(2, 101):
            db.nodes[i] = NodeInfo(i, b"", b"", name="名護市役所")
        collector = B.Reassembler()
        frames = []
        store = Store()
        self.addCleanup(store.close)

        def consume(chunk):
            complete = collector.add(chunk, sim.now)
            if complete:
                frames.append(B.Frame.decode(complete[1]))

        gw = MeshGateway(node, node.router, store, consume, wall=lambda: sim.now, node_notify_gap=0.02)

        def request(ident):
            for chunk in B.chunk(B.Frame(B.KIND_NODES_REQ, ident, payload=b"\x01").encode(), stream=ident):
                gw.on_ble_write(chunk)

        request(11)
        request(12)
        request(12)
        sim.run(0.16)
        self.assertEqual(len(frames), 1)
        gw._send(B.status_frame(16, B.ST_SENT))
        db.nodes[101] = NodeInfo(101, b"", b"")
        request(13)
        sim.run(3.0)
        self.assertEqual([f.kind for f in frames], [B.KIND_NODE_PAGE, B.KIND_STATUS] + [B.KIND_NODE_PAGE]*5)
        self.assertEqual([f.msg_id for f in frames], [11, 16, 11, 11, 13, 13, 13])
        pages = [json.loads(f.payload) for f in frames if f.kind == B.KIND_NODE_PAGE]
        for page in pages[:3]:
            self.assertEqual((page["ids"], page["total"]), ([11, 12], 99))
        self.assertTrue(all(p["total"] == 100 and "ids" not in p for p in pages[3:]))
        self.assertFalse(gw._node_sending)

    def test_config(self):
        def read(raw):
            cfg = configparser.ConfigParser()
            cfg[SECTION] = {"own_address": "1", "contact_stations": raw}
            return load_mesh_config(cfg, "settings.ini").contact_stations
        self.assertEqual(read(""), ())
        self.assertEqual(read("89, 3,65534 # 連絡先"), (89, 3, 65534))
        for bad in ("0", "65535", "1", "2,2", "3,  ", "８", "-3", "2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18"):
            with self.subTest(raw=bad), self.assertRaises(ValueError):
                read(bad)
