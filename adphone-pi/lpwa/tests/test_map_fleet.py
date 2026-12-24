"""Cross-station checks consume only public rosters and filtered self reports."""
from __future__ import annotations

import configparser
import json
from pathlib import Path
import tempfile
import unittest

from mesh import map_fleet as F, map_setup as S, mapwire as W
from sim.map_trial import make_book


class FleetChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        paths = [self.path/"one",self.path/"two"]
        cards = [self.path/"one.json", self.path/"two.json"]
        for i,p in enumerate(paths,1):
            S.init(p,i,2,"private-example-name",cards[i-1])
        roster = paths[0]/"map-roster.json"
        digest = S.roster(cards,roster)
        (paths[1]/roster.name).write_bytes(roster.read_bytes())
        self.book = W.Roster.load(roster,digest)
        self.rows = []
        for i,path in enumerate(paths,1):
            cfg = configparser.ConfigParser()
            cfg["E220-900JP"] = dict(own_address=str(i),routing="map",map_listen="on",
                map_service="dispatch",sf="9",bw="125",state_dir=str(path),map_roster_sha256=digest,
                baud_rate="9600",transmission_method_type="2",subpacket_size="200",
                rssi_byte_flag="1",transmitting_power="13",own_channel="0")
            config = path/"profile.ini"
            with config.open("w",encoding="utf-8") as f:
                cfg.write(f)
            self.rows.append(S.check(config))

    def test_recovery_only_for_enrolled_desk_with_persistent_tx_accounting(self):
        from mesh.mapledger import RadioLedger
        first,second = self.rows
        for changed in ([first|dict(service="recall",accounting="durable"),second],
                        [first,second|dict(service="recall")]):
            result = F.compare(self.book,changed)
            self.assertEqual(result["errors"],{"invalid_recovery_desk":1})
        for i,folder in enumerate(("one","two"),1):
            directory = self.path/folder
            RadioLedger(directory,i).initialize()
            file = directory/"profile.ini"
            cfg = configparser.ConfigParser()
            cfg.read(file,encoding="utf8")
            cfg["E220-900JP"].update(map_service="recall",map_accounting="durable")
            with file.open("w",encoding="utf8") as f:
                cfg.write(f)
            if i==1:
                with self.assertRaises(ValueError):
                    S.check(file)
            else:
                row=S.check(file)
                self.assertEqual((row["service"],row["accounting"]),("recall","durable"))
                result=F.compare(self.book,[first,row])
                self.assertTrue(result["complete"] and result["compatible_reviewed"])
                self.assertIn("different_service_profiles",result["warnings"])

    def test_public_checks_are_keys_and_gps_free(self):
        data = "".join(json.dumps(row)+"\n" for row in self.rows)
        checks = self.path/"export.jsonl"
        checks.write_text(data,encoding="utf8")
        result = F.compare(self.book,F.read_checks(checks))
        self.assertTrue(result["complete"] and result["compatible_reviewed"])
        self.assertEqual(result["warnings"],{"volatile_accounting":2})
        self.assertFalse(result["hardware_checked"])
        for field in ("identity","lat", "name", "phone_key","encryption_key","state_dir"):
            self.assertNotIn(field,self.rows[0])
        for private in ("private-example-name", str(self.path), S.phone_key(self.path/"one").hex()):
            self.assertNotIn(private, data)

    def test_compatibility_and_completeness_are_independent(self):
        first,second = self.rows
        missing = F.compare(self.book,[first])
        self.assertTrue(missing["compatible_reviewed"])
        self.assertFalse(missing["complete"])
        self.assertEqual(missing["missing_desks"],1)
        for change,error in (
                (dict(sf=7),"mixed_modulation"),(dict(own_address=9),"invalid_check"),
                (dict(paths="compact"),"incompatible_rank_forwarding"),
                (dict(roster_sha256="0"*64),"roster_mismatch"),(dict(addr=1),"duplicate_address"),
                (dict(addr=9),"unknown_address"),(dict(desk=1),"desk_mismatch"),
                (dict(power=20),"invalid_check"),(dict(rssi=2),"invalid_check"),
                (dict(quick_fetch=True),"incompatible_fetch"),
                (dict(service="community"),"incompatible_fetch"),
                (dict(bytes_per_minute=True),"invalid_check"),(dict(hardware_rx=1),"wrong_expected_rx"),
                (dict(monitor=False),"requires_monitor"),(dict(airtime_sec=float("nan")),"invalid_check")):
            with self.subTest(change=change):
                result = F.compare(self.book,[first, second | change])
                self.assertFalse(result["compatible_reviewed"])
                self.assertIn(error,result["errors"])

    def test_compare_different_compatible_service_profiles_and_reject_ambiguous_json(self):
        first,second = self.rows
        other = second | dict(service="standard",hop_limit=7)
        result = F.compare(self.book,[first,other])
        self.assertTrue(result["compatible_reviewed"])
        self.assertIn("different_hop_limits",result["warnings"])
        community = second | dict(service="community",quick_fetch=True,economy=True,invited=True)
        contact = first | dict(service="contact")
        self.assertTrue(F.compare(self.book,[community,contact])["compatible_reviewed"])
        checks = self.path/"export.jsonl"
        for data in (b'{"addr":1,"addr":2}', b"x"*4097):
            checks.write_bytes(data)
            with self.assertRaises(ValueError):
                list(F.read_checks(checks))

    def test_thousand_station_roster_with_missing_duplicate_and_wrong_phy(self):
        members = {a:1000 for a in range(1,1001)}
        _, book = make_book(members,410)
        base = self.rows[0] | dict(desk=1000,members=1000,roster_sha256=book.domain.hex())
        full = F.compare(book,(base | dict(addr=a) for a in members))
        self.assertTrue(full["complete"] and full["compatible_reviewed"])
        subset = [base | dict(addr=a) for a in range(1,1000)]
        subset.append(base | dict(addr=1))
        subset[10]["sf"] = 7
        result = F.compare(book,subset)
        self.assertEqual(result["missing_desks"],1)
        self.assertEqual(result["errors"],{"duplicate_address":1,"mixed_modulation":1})
