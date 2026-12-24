"""No external network, hardware, or stored station keys required."""
import configparser
import hashlib
import json
import random
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from mesh import bleproto as B, map_setup, mapwire as W
from mesh.config import load_mesh_config, make_router_factory
from mesh.core import TxMeta
from mesh.envelope import payload_for_log
from mesh.identity import CryptoError, Identity
from mesh.mapbridge import MapGateway, lock_phone, phone_aad, unlock_phone
from mesh.maproute import MapRouter
from mesh.realtime import E220Port, RealtimeNode
from sim.map_playback import Demo, EPOCH, WARMUP
from sim.map_trial import make_book


def report(**values):
    return replace(W.Point(1,3,74,EPOCH,1,265905,1279795),**values)


class MapWire(unittest.TestCase):
    def setUp(self):
        self.ids,self.book=make_book({1:3,2:3,3:3,4:4},3)

    def test_public_and_encrypted_sizes(self):
        p=report()
        self.assertEqual(p,W.Point.from_phone(p.text()))
        signed=p.signed(self.ids[1],self.book)
        self.assertEqual((len(p.pack()),len(signed)),(21,85))
        self.assertEqual(W.Point.verified(signed,self.book,EPOCH),p)
        body=b"\0"+W.pack_path((1,2,3))+signed
        raw=W.seal(self.ids[1],self.book,W.REPORT,1,2,EPOCH,2,body)
        self.assertEqual(len(raw),136)
        self.assertNotIn(p.pack(),raw)
        self.assertEqual(W.unseal(raw,self.ids[2],self.book,2,EPOCH)[-1],body)
        for node,stamp in ((1,EPOCH),(3,EPOCH),(2,EPOCH+45),(2,EPOCH-6)):
            with self.assertRaises(CryptoError):
                W.unseal(raw,self.ids[node],self.book,node,stamp,True)
        for index in (0,2,5,11,len(raw)-1):
            damaged=bytearray(raw)
            damaged[index]^=1
            with self.assertRaises(CryptoError):
                W.unseal(bytes(damaged),self.ids[2],self.book,2,EPOCH)
        with self.assertRaises(CryptoError):
            W.unseal(raw,self.ids[4],self.book,2,EPOCH)
        with self.assertRaises(CryptoError):
            W.Point.verified(signed,W.Roster(list(self.book.members.values()),bytes(32)),EPOCH)
        with self.assertRaises(CryptoError):
            W.Point.verified(signed[:21]+bytes(64),self.book,EPOCH)

    def test_invalid_records(self):
        p=report()
        for change in (dict(kind=6),dict(kind=0),dict(src=0),dict(dest=2),dict(nonce=0),
                       dict(at=EPOCH-900),dict(at=EPOCH+6),dict(lat=890000),dict(lng=-1800000)):
            with self.assertRaises(ValueError):
                replace(p,**change).validate(self.book,EPOCH)
        for data in (p.text()+b"\n",b"ADMP|1|",p.text().replace(b"|1|3|",b"|01|3|"),
                     p.text().replace(b"0000004a",b"4A"),b"X"*81):
            with self.assertRaises(ValueError):
                W.Point.from_phone(data)
        for data in (b"",b"\xff",b"\x02\x01",W.pack_path([1,2,1]),W.pack_path([1,9])):
            with self.assertRaises(ValueError):
                W.split_path(data,self.book)

    def test_monitor_limited_to_signed_control(self):
        for addr in (0,1,65535,5):
            with self.assertRaises(ValueError):
                W.seal(self.ids[1],self.book,W.VECTOR,1,addr,EPOCH,2,b"")
        data=W.seal(self.ids[1],self.book,W.VECTOR,1,2,EPOCH,2,b"hello")
        self.assertEqual(W.unseal(data,self.ids[3],self.book,3,EPOCH,True)[-1],b"hello")
        with self.assertRaises(ValueError):
            W.unseal(data,self.ids[3],self.book,3,EPOCH,False)
        with self.assertRaises(CryptoError):
            W.unseal(data[:-64]+bytes(64),self.ids[3],self.book,3,EPOCH,True)

    def test_logs_omit_gps_and_pairing(self):
        for payload in (report().text(),b"ADMX1|deadbeef",b"ADPHONE-MAP/1/1/card"):
            self.assertIn("非表示",payload_for_log(payload))


class EndToEnd(unittest.TestCase):
    def test_moving_relay_and_restoration(self):
        from itertools import product
        from sim.map_playback import POLICIES, SCENES
        for name,policy in product(SCENES,POLICIES):
            with self.subTest(name=name,policy=policy):
                row=Demo(name,policy=policy).run()
                events=row["events"]
                self.assertEqual(row["route"],(1,3) if name=="direct" else (1,2,3))
                self.assertTrue(all(0<e["dest"]<65535 and e["size"]<=203 for e in events if "size" in e))
                self.assertLessEqual(sum(e["event"] in ("map_send","map_retry") for e in events),3)
                desk=[e for e in events if e["event"]=="point" and e["addr"]==3]
                receipt=[e for e in events if e["event"]=="map_delivered"]
                pull_only=name=="return" and policy=="invited"
                missing=name=="offline" or pull_only
                self.assertEqual(len(desk),int(name!="offline"))
                self.assertEqual(len(receipt),int(not missing))
                if pull_only:
                    self.assertIsNone(desk[0]["via"])
                    self.assertFalse(any(e["event"]=="map_desk" for e in events))
                if receipt:
                    self.assertLess(desk[0]["t"],receipt[0]["t"])
                if name in ("change","return"):
                    self.assertTrue(any(e["event"]=="map_retry" and e["dest"]==4 for e in events))
                if missing:
                    self.assertTrue(any(e["event"]=="map_failed" and e["t"]>=180 for e in events))

    def test_repeat_single_and_expiry(self):
        d=Demo()
        r=d.sim.nodes[1].router
        r.submit(report())
        with self.assertRaises(ValueError):
            r.submit(report(nonce=2))
        with self.assertRaises(ValueError):
            r.send(65535,b"text")
        d.sim.run(WARMUP+25)
        self.assertFalse(r.pending)
        with self.assertRaises(ValueError):
            r.submit(report())
        self.assertEqual(d.sim.nodes[3].router.snapshot(),[report()])
        d.sim.run(WARMUP+900)
        self.assertTrue(all(not node.router.snapshot() for node in d.sim.nodes.values()))

    def test_no_route_or_cache_side_effect_from_rejected_traffic(self):
        d=Demo()
        r=d.sim.nodes[1].router
        old=dict(r.peers)
        for raw in (b"",b"ADPH|",b"\xab"*200,b"\0"*53):
            r.on_receive(raw,-60)
        self.assertEqual(old,r.peers)
        self.assertFalse(r.snapshot())
        self.assertFalse(r.pending)

    def test_rate_and_no_ffff_at_adapter(self):
        ids,book=make_book({1:3,2:3,3:3},1)
        port=Mock(address=1)
        n=RealtimeNode(port,lambda ctx: MapRouter(ctx,roster=book,identity=ids[1],sf=7,
                       wall=lambda:EPOCH,airtime_budget=10),clock=lambda:0.,rng=random.Random(41))
        r=n.router
        for _ in range(500):
            r._wire(2,W.ASK,r._id(),bytes(27),"map_poll")
        self.assertTrue(0<r.air.used(0)<=3.2)
        self.assertGreater(r.stats["air_limited"],0)
        self.assertFalse(port.send.called)
        self.assertTrue(port.send_to.called)
        self.assertTrue(all(c.args[0]==2 for c in port.send_to.call_args_list))
        with self.assertRaises(ValueError):
            n.transmit(b"",TxMeta("test",next_hop=65535))
        hw=E220Port.__new__(E220Port)
        hw.address=1
        hw._radio=Mock()
        hw.send_to(2,b"test")
        hw._radio.lora_send.assert_called_once_with(b"test",target=2)
        for bad in (0,1,65535):
            with self.assertRaises(ValueError):
                hw.send_to(bad,b"bad")

    def test_receipt_requires_desk_proof(self):
        d=Demo()
        a,b=d.sim.nodes[1].router,d.sim.nodes[2].router
        a.submit(report())
        d.sim.run(WARMUP+.6)
        out=next(iter(a.pending.values()))
        xid,path=next(iter(out.attempts.items()))
        tag=hashlib.sha256(out.signed).digest()[:16]
        body=b"\0"+W.pack_path(path)+tag+bytes(64)
        msg=W.seal(b.identity,b.book,W.RECEIPT,2,1,EPOCH,xid,body)
        a.on_receive(msg,-50)
        self.assertIn(report().key,a.pending)
        self.assertEqual(a.stats["confirmed"],0)
        d.sim.run(WARMUP+55)
        self.assertFalse(a.pending)
        self.assertEqual(a.stats["confirmed"],1)

    def test_one_request_one_answer_no_secondary_fanout(self):
        d=Demo()
        s=d.sim
        a,b,c=(s.nodes[n].router for n in (1,2,3))
        # Leave the response hold-down from the warm-up exchange first.
        s.run(max(s.now,a._last_answer.get(2,0)+.001))
        a.submit(report())
        xid=b._id()
        ask=b._control(3,1)+bytes(20)
        msg=W.seal(b.identity,b.book,W.VECTOR,2,1,EPOCH,xid,ask)
        initial=a.stats["map_delta"]
        other=c.stats["map_delta"]
        for _ in range(30):
            a.on_receive(msg,-50)
            c.on_receive(msg,-50)
        self.assertEqual(a.stats["map_delta"],initial+1)
        self.assertEqual(c.stats["map_delta"],other)
        self.assertGreaterEqual(a.stats["duplicate"],29)


class LocalLink(unittest.TestCase):
    def setUp(self):
        self.demo=Demo()
        self.out=[]
        self.key=bytes(range(32))
        node=self.demo.sim.nodes[1]
        self.g=MapGateway(node,node.router,self.key,self.out.append,boot="ab"*12)
        self.up=phone_aad(1,self.g.boot,"up")
        self.down=phone_aad(1,self.g.boot,"down")

    def send(self, data, addr=1):
        frame=B.Frame(B.KIND_MSG,89,0,addr,data)
        for c in B.chunk(frame.encode(),stream=5):
            self.g.on_ble_write(c)

    def decode(self):
        reasm=B.Reassembler()
        out=[]
        for chunk in self.out:
            done=reasm.add(chunk,0)
            if done:
                frame=B.Frame.decode(done[1])
                self.assertEqual((frame.src,frame.dest,frame.msg_id),(1,1,0))
                self.assertNotIn(b"265905",frame.payload)
                out.append(unlock_phone(self.key,self.down,frame.payload))
        self.out.clear()
        return out

    def test_authentication_and_local_ack(self):
        plain=report().text()
        valid=lock_phone(self.key,self.up,plain)
        for invalid in (plain,valid[:-1],lock_phone(self.key,self.down,plain),
                        lock_phone(self.key,phone_aad(1,"cd"*12,"up"),plain),
                        lock_phone(b"\2"*32,self.up,plain)):
            self.send(invalid)
        self.send(valid,65535)
        self.assertFalse(self.out)
        self.assertFalse(self.g.router.snapshot())
        self.send(valid)
        self.send(valid)
        self.assertEqual(len(self.g.router.pending),1)
        msgs=self.decode()
        self.assertEqual(len(msgs),1)
        self.assertIn(b"|queued|",msgs[0])
        self.assertNotIn(b"|received|",msgs[0])

    def test_challenge_bound_and_omitted_on_bad_key(self):
        sync=lock_phone(self.key,self.up,b"SYNC|"+b"a"*32)
        self.send(sync)
        results=self.decode()
        self.assertTrue(results[0].startswith(b"READY|1|3|"))
        self.assertTrue(results[0].endswith(b"a"*32))
        self.assertIn(b"CHOICE|3|2|",results[1])
        self.send(sync)
        self.assertFalse(self.out)

    def test_refuse_unselected_desk(self):
        self.send(lock_phone(self.key,self.up,report(dest=2).text()))
        self.assertIn(b"|refused|",self.decode()[0])
        self.assertFalse(self.g.router.snapshot())

    def test_local_pages_read_by_cursor_without_rf_or_echo(self):
        r=self.g.router
        # Share the same epoch across two origins. The unique ID breaks
        # ties, so that an intervening newer report cannot shift a page.
        for src in (2,3):
            for nonce in range(1,9):
                p=report(src=src,nonce=nonce)
                r._accept(p,p.signed(self.demo.sim.nodes[src].router.identity,r.book),None)
        self.out.clear()
        original=r.stats["bytes"]
        a=b"1"*32
        first=lock_phone(self.key,self.up,b"CACHE|"+a+b"|0")
        self.send(first)
        page=self.decode()
        self.assertEqual(len(page),14)
        self.assertTrue(page[-2].startswith(b"MSUM|"))
        self.assertEqual(int(page[-2].split(b"|")[-1]),16)
        self.assertTrue(page[-1].startswith(b"PAGE|"+a+b"|"))
        cursor=page[-1].split(b"|")[-1]
        self.assertNotEqual(cursor,b"0")
        self.send(first)
        self.assertFalse(self.out)
        self.assertEqual(original,r.stats["bytes"])
        self.demo.sim.run(WARMUP+3)
        newer=report(src=4,nonce=9,at=EPOCH+3)
        r._accept(newer,newer.signed(self.demo.sim.nodes[4].router.identity,r.book),None)
        self.out.clear()
        before=r.stats["bytes"]
        self.send(lock_phone(self.key,self.up,b"CACHE|"+b"2"*32+b"|"+cursor))
        rest=self.decode()
        self.assertTrue(rest[-1].endswith(b"|4|0"))
        keys=[W.Point.from_phone(data).key for data in page[:-2]+rest[:-2]]
        self.assertEqual(len(set(keys)),16)
        self.assertNotIn(newer.key,keys)
        self.assertEqual(before,r.stats["bytes"])

    def test_route_comparison_uses_authentication_and_no_radio_transmission(self):
        token = b"4"*32
        cmd = b"ROUTES|"+token
        self.send(cmd)
        self.assertFalse(self.out)
        request = lock_phone(self.key,self.up,cmd)
        self.send(request)
        reply, meter = self.decode()
        self.assertEqual(reply,b"ROUTES|"+token+f"|{EPOCH}|3|2|3|2".encode())
        self.assertTrue(meter.startswith(b"MSUM|"))
        self.assertFalse(self.demo.events)
        self.assertFalse(self.g.router.pending)
        self.send(request)
        self.assertFalse(self.out)
        self.demo.sim.run(WARMUP+3)
        self.send(request)
        self.assertFalse(self.out)
        self.g.router.peers.clear()
        self.g.router.closest=Mock(return_value=(1,4))
        self.send(lock_phone(self.key,self.up,b"ROUTES|"+b"b"*32))
        reply, meter = self.decode()
        self.assertTrue(reply.endswith(b"|3|-1|4|1"))
        self.assertEqual(self.g.router.desk,3)

    def test_manual_lookup_is_local_and_challenge_is_single_use(self):
        nonce=b"d"*32
        request=lock_phone(self.key,self.up,b"LOOKUP|3|"+nonce)
        self.send(request)
        msg,=self.decode()
        self.assertTrue(msg.startswith(b"DESK|3|2|"))
        self.assertIn(nonce,msg)
        self.assertFalse(self.demo.events)
        self.send(request)
        self.assertFalse(self.out)
        self.send(lock_phone(self.key,self.up,b"MAPTO|"+nonce+b"|"+report().text()))
        self.assertIn(b"|queued|",self.decode()[0])
        self.send(lock_phone(self.key,self.up,b"MAPTO|"+nonce+b"|"+report(nonce=75).text()))
        self.assertIn(b"|refused|",self.decode()[0])
        self.assertEqual(self.g.router.snapshot(),[report()])

    def test_manual_unknown_or_expired_number_is_not_sent(self):
        nonce=b"e"*32
        self.send(lock_phone(self.key,self.up,b"LOOKUP|4|"+nonce))
        self.assertTrue(self.decode()[0].startswith(b"DESK|4|-2|"))
        self.send(lock_phone(self.key,self.up,b"MAPTO|"+nonce+b"|"+report().text()))
        self.assertIn(b"|refused|",self.decode()[0])
        self.demo.sim.run(WARMUP+2)
        nonce=b"f"*32
        self.send(lock_phone(self.key,self.up,b"LOOKUP|3|"+nonce))
        self.decode()
        self.demo.sim.run(WARMUP+63)
        self.send(lock_phone(self.key,self.up,b"MAPTO|"+nonce+b"|"+report(at=EPOCH+63).text()))
        self.assertIn(b"|refused|",self.decode()[0])
        self.assertFalse(self.g.router.snapshot())


class StationSetup(unittest.TestCase):
    def test_public_directory_has_the_same_pin_and_checks_totals_before_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root/"approved"
            folder.mkdir()
            files = []
            for n in (4, 2, 3, 1):
                path = folder/f"station-{n}.json"
                map_setup.init(root/str(n),n,3,"",path)
                files.append(path)
            (folder/"notes.txt").write_text("ignore",encoding="utf8")
            (folder/"old").mkdir()
            (folder/"old"/"invalid.json").write_text("{}",encoding="utf8")
            def build(name, members=4, desks=1):
                return map_setup.roster(map_setup.public_cards(folder), root/name,
                                        expect_members=members, expect_desks=desks)
            previous = map_setup.roster(files,root/"one.json")
            self.assertEqual(build("two.json"),previous)
            self.assertEqual((root/"one.json").read_bytes(),(root/"two.json").read_bytes())
            for members, desks in ((5,1),(4,2),(3,1)):
                with self.assertRaises(ValueError):
                    build("unused",members,desks)
                self.assertFalse((root/"unused").exists())
            (folder/"copy.JSON").write_bytes(files[0].read_bytes())
            with self.assertRaises(ValueError):
                build("unused",5)
            self.assertFalse((root/"unused").exists())

    def test_provision_and_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            a=root/"a"
            b=root/"b"
            cards=[root/"a.json",root/"b.json"]
            map_setup.init(a,1,2,"A",cards[0])
            map_setup.init(b,2,2,"B",cards[1])
            self.assertNotEqual(map_setup.phone_key(a),map_setup.phone_key(b))
            roster=a/"map-roster.json"
            digest=map_setup.roster(cards,roster)
            data=json.loads(roster.read_bytes())
            self.assertEqual(set(data["members"][0]),{"ed","dh","addr","desk","name"})
            with self.assertRaises(ValueError):
                W.Roster.load(str(roster),"00"*32)
            pair=root/"test.map-card.txt"
            map_setup.pair(a,1,digest,pair)
            self.assertEqual(pair.read_text().strip(),"ADPHONE-MAP/1/1/"+map_setup.phone_key(a).hex())
            with self.assertRaises(FileExistsError):
                map_setup.pair(a,1,digest,pair)
            with self.assertRaises(ValueError):
                map_setup.pair(a,2,digest,root/"wrong.map-card.txt")
            config=root/"setting.ini"
            cfg=configparser.ConfigParser()
            cfg["E220-900JP"]=dict(own_address="1",routing="map",map_listen="on",state_dir=str(a),
                                     map_roster_sha256=digest,hop_limit="7")
            with config.open("w",encoding="utf8") as f:
                cfg.write(f)
            info=map_setup.check(config)
            self.assertEqual((info["desk"],info["hardware_rx"],info["members"]),(2,65535,2))
            self.assertEqual(info["paths"], "standard")
            from types import SimpleNamespace
            import random
            for paths in ("standard","compact","distances","alternates"):
                cfg.set("E220-900JP","map_paths",paths)
                factory, _, _ = make_router_factory(load_mesh_config(cfg,str(config)))
                router = factory(SimpleNamespace(address=1, random=lambda:random.Random(42)))
                self.assertEqual((router.gradient,router.compact,router.shortlist),
                                 (paths in ("distances","compact"),paths=="compact",paths=="alternates"))
            cfg.set("E220-900JP","map_listen","off")
            with self.assertRaises(ValueError):
                load_mesh_config(cfg,str(config))
            cfg.set("E220-900JP","map_listen","on")
            cfg.remove_option("E220-900JP","map_paths")
            cfg.set("E220-900JP","map_quick_fetch","priority")
            with self.assertRaises(ValueError):
                load_mesh_config(cfg,str(config))
            for option in ("invited","priority"):
                cfg.set("E220-900JP","map_paths","compact" if option=="priority" else "standard")
                cfg.set("E220-900JP","map_quick_fetch",option)
                factory,_,_=make_router_factory(load_mesh_config(cfg,str(config)))
                router=factory(SimpleNamespace(address=1,random=lambda:random.Random(42)))
                self.assertEqual((router.invited,router.priority),(option=="invited",option=="priority"))
                self.assertTrue(router.quick_fetch and router.economy)
            cfg.remove_option("E220-900JP","map_quick_fetch")
            cfg.remove_option("E220-900JP","map_paths")
            for key,value in [("own_address","65535"),("transport_frame_enabled","0"),
                              ("map_paths","unknown"),("hop_limit","11"),("map_bytes_per_minute","511"),
                              ("map_quick_fetch","sometimes"),
                              ("transport_legacy_fallback","1"),("transmission_method_type","1"),
                              ("subpacket_size","64"),("group_key_hex","01"*32),("map_roster_sha256","")]:
                cfg.set("E220-900JP",key,value)
                with self.assertRaises(ValueError):
                    make_router_factory(load_mesh_config(cfg,str(config)))
                cfg.read(config,encoding="utf8")
                if key not in ("own_address","map_roster_sha256"):
                    cfg.remove_option("E220-900JP",key)


if __name__=="__main__":
    unittest.main()
