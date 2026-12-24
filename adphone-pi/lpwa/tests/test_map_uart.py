"""Run the simulator's real wire packets through the E220 serial adapter, offline."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from mesh import mapwire as W
from mesh.realtime import E220Port
from sim.map_playback import Demo, POLICIES, SCENES, SERVICES


def load_radio(temp):
    # Do not reuse a module configured by other tests or read a station's ini.
    config = Path(temp) / "test.ini"
    config.write_text(
        "[E220-900JP]\nrouting=map\nown_address=1\n"
        "target_address=65535\ntransport_frame_enabled=1\n"
        "transport_legacy_fallback=0\nrssi_byte_flag=1\n",
        encoding="utf-8")
    path = Path(__file__).resolve().parents[1] / "lora_e220_b.py"
    spec = importlib.util.spec_from_file_location("test_map_radio", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, ADREN_LPWA_CONFIG=str(config)):
        spec.loader.exec_module(module)
    return module


class E220Frames(unittest.TestCase):
    def test_address_and_size_of_every_demo_packet_survive_uart(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stdout(io.StringIO()):
            radio = load_radio(temp)
            self.assertTrue(radio.MAP_MODE)
            port = E220Port.__new__(E220Port)
            port._radio = radio
            uart = Mock(out_waiting=0)
            uart.write.side_effect = len
            kinds = set()
            with patch.object(radio, "_get_serial", return_value=uart):
                cases = [(policy, "standard", 7) for policy in POLICIES]
                cases.extend(("off", service, 9) for service in SERVICES)
                for scene in SCENES:
                    for policy, service, sf in cases:
                        with self.subTest(scene=scene, policy=policy, service=service, sf=sf):
                            sim = Demo(scene, policy=policy, service=service, sf=sf)
                            packets = []
                            sim.sim.air_hooks.append(packets.append)
                            sends = [e for e in sim.run()["events"] if "size" in e]
                            self.assertTrue(sends)
                            self.assertEqual(len(sends), len(packets))
                            for e, tx in zip(sends, packets):
                                port.address = radio.SELF_ADDRESS = tx.sender
                                uart.reset_mock()
                                port.send_to(tx.meta.next_hop, tx.pkt)
                                uart.write.assert_called_once()
                                uart.flush.assert_called_once()
                                data = uart.write.call_args.args[0]
                                magic, kind, src, dst, _, _ = W.HEADER.unpack_from(tx.pkt)
                                self.assertEqual((magic, src, dst), (W.MAGIC, tx.sender, e["dest"]))
                                self.assertTrue(0 < dst < 65535 and dst != src)
                                self.assertEqual(data[:3], dst.to_bytes(2, "big")+b"\x00")
                                self.assertEqual(len(data), e["size"])
                                self.assertLessEqual(len(data), 200)
                                kinds.add(kind)
                                # Receiver UART has no fixed-address prefix. Supply
                                # an artificial RSSI byte after the final fragment.
                                buf = bytearray()
                                for i in range(3, len(data), 17):
                                    buf.extend(data[i:i+17])
                                    self.assertEqual(radio._extract_frames(buf, True), [])
                                buf.append(156)
                                self.assertEqual(radio._extract_frames(buf, True), [(tx.pkt, -100)])
                                self.assertFalse(buf)
            self.assertTrue({W.REPORT, W.RECEIPT, W.VECTOR, W.ANSWER, W.FETCH} <= kinds)
