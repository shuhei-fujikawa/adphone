# -*- coding: utf-8 -*-
"""ブリッジの v2（mesh/）モードと mesh/config.py のテスト。

偽の無線（スレッドをまたいで共有するハブ）でブリッジと相手ノードをつなぎ、
BLE → メッシュ → 相手、相手 → メッシュ → BLE の往復を確かめる。
"""
from __future__ import annotations

import asyncio
import configparser
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from collections import deque

_LPWA_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _LPWA_DIR)
sys.path.insert(0, os.path.join(_LPWA_DIR, "tests"))

import test_phase1_routing as phase1  # noqa: E402  (setting.ini と bless のスタブを用意する)

from mesh import bleproto as B  # noqa: E402
from mesh import packet as P  # noqa: E402
from mesh.gateway import hello_payload  # noqa: E402
from mesh.config import load_mesh_config, make_router_factory  # noqa: E402
from mesh.realtime import RealtimeNode  # noqa: E402

GROUP_HEX = bytes(range(32)).hex()


def _cfg(state_dir: str, **kw) -> configparser.ConfigParser:
    cfg = configparser.ConfigParser()
    values = {"own_address": "2", "hop_limit": "3", "role": "ROUTER", "node_name": "避難所A",
              "group_key_hex": GROUP_HEX, "group_key_id": "1", "state_dir": state_dir}
    values.update(kw)
    cfg["E220-900JP"] = values
    return cfg


class _Hub:
    def __init__(self):
        self.ports = []
        self.lock = threading.Lock()


class _Port:
    def __init__(self, hub: _Hub, address: int):
        self.hub, self.address = hub, address
        self.inbox: deque[bytes] = deque()
        hub.ports.append(self)

    def send(self, pkt: bytes) -> None:
        with self.hub.lock:
            for p in self.hub.ports:
                if p is not self:
                    p.inbox.append(pkt)

    def recv(self, timeout: float):
        with self.hub.lock:
            if self.inbox:
                return self.inbox.popleft()
        time.sleep(min(timeout, 0.005))
        return None

    @property
    def last_rssi(self):
        return -100


class _Char:
    def __init__(self):
        self.value = bytearray()


class _FakeServer:
    def __init__(self):
        self.chars: dict[str, _Char] = {}
        self.notified: list[bytes] = []

    def get_characteristic(self, uuid):
        return self.chars.setdefault(uuid, _Char())

    def update_value(self, service, uuid):
        self.notified.append(bytes(self.chars[uuid].value))


class MeshConfigTest(unittest.TestCase):
    def test_load(self):
        with tempfile.TemporaryDirectory() as d:
            mc = load_mesh_config(_cfg(d), os.path.join(d, "setting.ini"))
            self.assertEqual((mc.address, mc.role, mc.hop_limit, mc.node_name), (2, "ROUTER", 3, "避難所A"))
            self.assertEqual((mc.group_key, mc.group_key_id), (bytes(range(32)), 1))
            self.assertEqual(mc.identity_path, os.path.join(d, "identity.key"))

    def test_field_routing_options_are_opt_in(self):
        from test_mesh_v2 import _Ctx
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "setting.ini")
            for value in (False, True):
                opts = dict(relay_slotting="on", route_feedback="yes", retry_offset_sec="10") if value else {}
                mc = load_mesh_config(_cfg(d, **opts), path)
                router = make_router_factory(mc)[0](_Ctx(2))
                self.assertEqual((router.relay_slotting, router.route_feedback), (value, value))
                self.assertEqual(router.retry_offset_sec, 10 if value else 0)
            for sec in ("-1", "31", "nan", "inf"):
                with self.assertRaisesRegex(ValueError, "retry_offset_sec"):
                    load_mesh_config(_cfg(d, retry_offset_sec=sec), path)
            mc = load_mesh_config(_cfg(d, relay_slotting="on", fixed_relay_slot="0"), path)
            self.assertEqual(make_router_factory(mc)[0](_Ctx(2)).fixed_relay_slot, 0)
            with self.assertRaisesRegex(ValueError, "relay_recovery"):
                load_mesh_config(_cfg(d, relay_recovery="on"), path)
            mc = load_mesh_config(_cfg(d, route_feedback="on", resend_on_recovery="on",
                                       relay_recovery="on"), path)
            self.assertTrue(make_router_factory(mc)[0](_Ctx(2)).relay_recovery)
            for opts in (dict(fixed_relay_slot="1"), dict(relay_slotting="on", fixed_relay_slot="3"),
                         dict(role="CLIENT", relay_slotting="on", fixed_relay_slot="0")):
                with self.assertRaisesRegex(ValueError, "fixed_relay_slot"):
                    load_mesh_config(_cfg(d, **opts), path)
            for name in ("relay_slotting", "route_feedback"):
                with self.assertRaisesRegex(ValueError, name):
                    load_mesh_config(_cfg(d, **{name: "unknown"}), path)

    def test_mobile_routing_and_storage_are_separate_opt_ins(self):
        from test_mesh_v2 import _Ctx
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "setting.ini")
            for mobile, carry in ((False, False), (True, False), (True, True)):
                mc = load_mesh_config(_cfg(d, role="CLIENT", mobile_routing=str(mobile),
                                           group_carry=str(carry)), path)
                router = make_router_factory(mc)[0](_Ctx(2))
                self.assertEqual(router.mobile_routing, mobile)
                self.assertEqual(router._carry is not None, carry)
                self.assertEqual((router.relay_slotting, router.route_feedback), (mobile, mobile))
            mc = load_mesh_config(_cfg(d, role="CLIENT", mobile_routing="on",
                                       group_carry="CheckIn # 合流"), path)
            self.assertEqual(mc.carry_mode, "checkin")
            self.assertTrue(make_router_factory(mc)[0](_Ctx(2))._carry.checkin)
            mc = load_mesh_config(_cfg(d, role="CLIENT", mobile_routing="paced"), path)
            self.assertEqual(mc.mobile_mode, "paced")
            self.assertTrue(make_router_factory(mc)[0](_Ctx(2)).mobile_pacing)
            for opts in (dict(mobile_routing="maybe"), dict(group_carry="yes"),
                         dict(mobile_routing="paced", role="ROUTER"),
                         dict(mobile_routing="on", group_carry="bad"), dict(group_carry="checkin"),
                         dict(mobile_routing="on", routing="flood"),
                         dict(mobile_routing="on", group_carry="on", role="CLIENT_MUTE")):
                with self.assertRaisesRegex(ValueError, "mobile_routing|group_carry"):
                    load_mesh_config(_cfg(d, **opts), path)

    def test_default_state_dir_is_next_to_setting_ini(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = _cfg("")
            mc = load_mesh_config(cfg, os.path.join(d, "setting.ini"))
            self.assertEqual(mc.state_dir, os.path.join(d, "state"))

    def test_routing_choice(self):
        from mesh.reliable import ReliableRouter
        from mesh.router import ManagedFloodRouter
        from test_mesh_v2 import _Ctx
        with tempfile.TemporaryDirectory() as d:
            for routing, cls in (("routed", ReliableRouter), ("flood", ManagedFloodRouter)):
                mc = load_mesh_config(_cfg(os.path.join(d, routing), routing=routing),
                                      os.path.join(d, "setting.ini"))
                factory, _, _ = make_router_factory(mc)
                self.assertIs(type(factory(_Ctx(2))), cls)
            with self.assertRaises(ValueError):
                load_mesh_config(_cfg(d, routing="aodv"), os.path.join(d, "setting.ini"))

    def test_hop_override_survives_restart(self):
        from mesh.config import OVERRIDES_FILE, apply_overrides, save_hop_override
        with tempfile.TemporaryDirectory() as d:
            mc = load_mesh_config(_cfg(d), os.path.join(d, "setting.ini"))
            self.assertEqual(apply_overrides(mc), 3)
            self.assertEqual(mc.hop_limit, 3, "上書きがなければ setting.ini の値")
            save_hop_override(d, 5)
            mc = load_mesh_config(_cfg(d), os.path.join(d, "setting.ini"))
            self.assertEqual((apply_overrides(mc), mc.hop_limit), (3, 5), "再起動してもアプリで変えた値")
            save_hop_override(d, None)
            mc = load_mesh_config(_cfg(d), os.path.join(d, "setting.ini"))
            self.assertEqual((apply_overrides(mc), mc.hop_limit), (3, 3), "戻したら setting.ini の値")
            # 範囲外・壊れたファイルは無視して setting.ini の値
            with open(os.path.join(d, OVERRIDES_FILE), "w") as f:
                f.write('{"hop_limit": 99}')
            mc = load_mesh_config(_cfg(d), os.path.join(d, "setting.ini"))
            apply_overrides(mc)
            self.assertEqual(mc.hop_limit, 3)
            with open(os.path.join(d, OVERRIDES_FILE), "w") as f:
                f.write("{broken")
            mc = load_mesh_config(_cfg(d), os.path.join(d, "setting.ini"))
            apply_overrides(mc)
            self.assertEqual(mc.hop_limit, 3)

    def test_bad_role(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            load_mesh_config(_cfg(d, role="KING"), os.path.join(d, "setting.ini"))

    def test_identity_survives_restart(self):
        with tempfile.TemporaryDirectory() as d:
            mc = load_mesh_config(_cfg(d), os.path.join(d, "setting.ini"))
            _, first, _ = make_router_factory(mc)
            _, again, _ = make_router_factory(mc)
            self.assertEqual(first.ed_pub, again.ed_pub)


class BleNameTest(unittest.TestCase):
    """スマホは広告名 "Adphone-<名前>" でノードを見分ける（アプリの lib/bleProtocol.ts nodeNameFromBle）。"""

    def _name(self, address: int = 4, **kw) -> str:
        bridge = phase1._load_bridge()
        radio = bridge.lora_e220_b
        saved = radio.load_config_parser, radio.SELF_ADDRESS
        radio.load_config_parser, radio.SELF_ADDRESS = (lambda *a: _cfg("", **kw)), address
        try:
            return bridge._ble_name()
        finally:
            radio.load_config_parser, radio.SELF_ADDRESS = saved

    def test_node_name(self):
        self.assertEqual(self._name(node_name="pi4"), "Adphone-pi4")
        self.assertEqual(self._name(node_name="避難所A"), "Adphone-避難所A")

    def test_address_when_no_name(self):
        self.assertEqual(self._name(node_name=" ", address=7), "Adphone-7")

    def test_long_name_is_cut_at_a_character(self):
        name = self._name(node_name="名護漁港前交差点")     # 24 バイト
        self.assertEqual(name, "Adphone-名護漁港前")          # 16 バイト目は文字の途中なので 15 バイトまで
        self.assertLessEqual(len(name.encode("utf-8")), 29)   # スキャン応答 31 バイト − 見出し 2


class BridgeV2Test(unittest.TestCase):
    def test_map_journal_omits_ble_addresses_and_delivery_details(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        bridge = phase1._load_bridge()
        gateway = Mock()
        client = "AA:BB:CC:DD:EE:FF"
        item = SimpleNamespace(src=9876, hops=3, payload=b"ADMP|1|9876|5|test-location")
        event = dict(msg_id=98765, src=9876, dest=9877, hops=3)
        with patch.object(bridge.lora_e220_b,"MAP_MODE",True), patch.multiple(
                bridge,_gateway=gateway,server=None,connected_devices=set()), \
                self.assertLogs(bridge.logger,level="INFO") as output:
            bridge.on_connect(client,None)
            bridge._mesh_on_deliver(item)
            bridge._mesh_on_event("map_delivered",event)
            bridge.on_disconnect(client,None)
        gateway.on_deliver.assert_called_once_with(item)
        gateway.on_event.assert_called_once_with("map_delivered",event)
        log=" ".join(output.output)
        self.assertIn("map_delivered",log)
        for value in (client,"test-location","98765","9876","0x2694","9877"):
            self.assertNotIn(value,log)

    def test_map_bridge_starts_with_stock_template_and_only_transmits_to_peer(self):
        from pathlib import Path
        from unittest.mock import patch
        from mesh import map_setup, mapwire as W
        from mesh.mapbridge import MapGateway, lock_phone, phone_aad
        from mesh.maproute import MapRouter
        import lora_e220_b as adapter
        import mesh.realtime as rt
        bridge = phase1._load_bridge()
        finished = threading.Event()
        transmissions = []

        class DedicatedPort(_Port):
            def send(self, raw):
                transmissions.append((65535,raw))
                finished.set()

            def send_to(self, dest, raw):
                transmissions.append((dest,raw))
                if W.HEADER.unpack_from(raw)[1] == W.REPORT:
                    finished.set()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root/"state"
            map_setup.init(state,2,3,"試験局",root/"a.json")
            map_setup.init(root/"b",3,3,"受付局",root/"b.json")
            digest = map_setup.roster([root/"b.json",root/"a.json"],state/"map-roster.json")
            cfg = configparser.ConfigParser()
            cfg.read(Path(_LPWA_DIR)/"config_code"/"setting.ini.example",encoding="utf8")
            cfg["E220-900JP"].update(own_address="2",routing="map",map_listen="on",
                map_roster_sha256=digest,state_dir=str(state),map_quick_fetch="balanced",map_bytes_per_minute="2048")
            port = DedicatedPort(_Hub(),2)
            with patch.object(rt,"E220Port",return_value=port), \
                    patch.multiple(adapter,load_config_parser=lambda:cfg,SELF_ADDRESS=2), \
                    patch.multiple(bridge,_loop=None,_gateway=None,_mesh_node=None,_ble_out=None,_mesh_stop=threading.Event()):
                thread = bridge._start_mesh()
                try:
                    gateway = bridge._gateway
                    self.assertIsInstance(gateway,MapGateway)
                    self.assertIsInstance(gateway.router,MapRouter)
                    self.assertTrue(gateway.router.economy)
                    self.assertEqual(gateway.router.byte_budget,2048)
                    self.assertIsNone(bridge._mesh_node.explog)
                    obs = W.Point(2,3,450,int(time.time()),2,265905,1279795)
                    data = lock_phone(map_setup.phone_key(state),phone_aad(2,gateway.boot,"up"),obs.text())
                    for value in (obs.text(),data):
                        for c in B.chunk(B.Frame(B.KIND_MSG,7,0,2,value).encode()):
                            bridge._mesh_node.post(lambda c=c:gateway.on_ble_write(c))
                    self.assertTrue(finished.wait(4))
                    self.assertTrue(all(a==3 and obs.pack() not in packet for a,packet in transmissions))
                    self.assertTrue(any(W.HEADER.unpack_from(p)[1]==W.REPORT for _,p in transmissions))
                    self.assertFalse((state/"store.db").exists())
                finally:
                    bridge._mesh_stop.set()
                    thread.join(2)
                    self.assertFalse(thread.is_alive())

    def test_ble_roundtrip_over_mesh(self):
        bridge = phase1._load_bridge()
        import lora_e220_b
        import mesh.realtime as rt

        hub = _Hub()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        orig_port, orig_cfg = rt.E220Port, lora_e220_b.load_config_parser
        orig_target = lora_e220_b.TARGET_ADDRESS
        rt.E220Port = lambda: _Port(hub, lora_e220_b.SELF_ADDRESS)
        lora_e220_b.load_config_parser = lambda path=None: _cfg(os.path.join(tmp.name, "bridge"))

        def restore():
            rt.E220Port, lora_e220_b.load_config_parser = orig_port, orig_cfg
            lora_e220_b.TARGET_ADDRESS = orig_target
            bridge._mesh_stop.set()
            bridge._mesh_node = None
            if bridge._gateway is not None:
                time.sleep(0.3)                 # メッシュのスレッドが止まるのを待ってから閉じる
                bridge._gateway.store.close()
            bridge._gateway = None
            bridge.server = None
        self.addCleanup(restore)

        # 相手ノード（アドレス 7）
        peer_mc = load_mesh_config(_cfg(os.path.join(tmp.name, "peer"), own_address="7"),
                                   os.path.join(tmp.name, "setting.ini"))
        factory, _, _ = make_router_factory(peer_mc)
        got = []
        peer = RealtimeNode(_Port(hub, 7), factory, address=7, on_deliver=got.append)

        def notified_frames():
            r = B.Reassembler()
            out = []
            for c in bridge.server.notified:
                got = r.add(c, 0)
                if got:
                    out.append(B.Frame.decode(got[1]))
            return out

        def statuses(app_id):
            return [f.payload[0] for f in notified_frames()
                    if f.kind == B.KIND_STATUS and f.msg_id == app_id]

        tx = types.SimpleNamespace(uuid=bridge.TX_CHAR_UUID)

        def phone_write(frame):
            for c in B.chunk(frame.encode(), stream=5):
                bridge.write_request(tx, bytearray(c))

        async def scenario():
            bridge._loop = asyncio.get_running_loop()
            bridge.server = _FakeServer()
            bridge._mesh_stop.clear()
            lora_e220_b.TARGET_ADDRESS = 7          # 旧アプリの生テキストの送り先
            thread = bridge._start_mesh()
            notifier = asyncio.create_task(bridge._ble_notifier())
            self.assertTrue(thread.is_alive())

            # 鍵を交換する
            bridge._mesh_node.post(bridge._mesh_node.router.announce)
            peer.router.announce()
            await self._pump(peer, 0.5)

            # スマホが HELLO → INFO が返る
            phone_write(B.Frame(B.KIND_HELLO, payload=hello_payload(b"phone-01", 0)))
            await self._pump(peer, 0.5, until=lambda: any(f.kind == B.KIND_INFO for f in notified_frames()))
            info = json.loads([f for f in notified_frames() if f.kind == B.KIND_INFO][0].payload)
            self.assertEqual((info["addr"], info["name"]), (lora_e220_b.SELF_ADDRESS, "避難所A"))

            # スマホ → 相手（7）。届いて、配送状態が「届いた」になる
            phone_write(B.Frame(B.KIND_MSG, 100, dest=7, payload="物資が足りません".encode()))
            await self._pump(peer, 3.0, until=lambda: B.ST_DELIVERED in statuses(100))
            self.assertEqual([d.payload.decode() for d in got], ["物資が足りません"])
            self.assertEqual(statuses(100), [B.ST_SENT, B.ST_DELIVERED])

            # 相手からブリッジ宛て → スマホに MSG で通知される
            peer.router.send(lora_e220_b.SELF_ADDRESS, "了解".encode())
            await self._pump(peer, 2.0, until=lambda: any(
                f.kind == B.KIND_MSG and f.payload == "了解".encode() for f in notified_frames()))
            msg = [f for f in notified_frames() if f.kind == B.KIND_MSG][-1]
            self.assertEqual((msg.src, msg.payload.decode()), (7, "了解"))

            # グループ鍵でのブロードキャスト
            phone_write(B.Frame(B.KIND_MSG, 101, dest=B.BROADCAST, payload=b"all hands"))
            # 無線の受信と BLE の通知は別の処理。両方が届くまで同じ期限内で待つ。
            await self._pump(peer, 2.0, until=lambda: len(got) >= 2 and bool(statuses(101)))
            self.assertEqual((got[-1].payload, got[-1].dest), (b"all hands", P.BROADCAST_ADDR))
            self.assertTrue(statuses(101), "全体あての送信状態が通知されなかった")
            self.assertEqual(statuses(101)[0], B.ST_SENT)

            # 旧アプリの生テキスト（エコーはしない）
            bridge.write_request(tx, bytearray("ADCH|v1|旧".encode()))
            await self._pump(peer, 2.0, until=lambda: len(got) >= 3)
            self.assertEqual(got[-1].payload.decode(), "ADCH|v1|旧")

            bridge._mesh_stop.set()
            thread.join(2)
            notifier.cancel()

        asyncio.run(scenario())

    @staticmethod
    async def _pump(node: RealtimeNode, seconds: float, until=None):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            node.poll(0)
            await asyncio.sleep(0.01)
            if until is not None and until():
                return


if __name__ == "__main__":
    unittest.main()
