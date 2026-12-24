"""Local-only station integration test. No serial port, BLE adapter or sockets.

One spawned OS process per station, a real RealtimeNode polling an in-memory
port and an independent temporary state directory. The coordinator moves
encoded radio packets over private pipes on a deterministic one-second clock.
It has no routing tables and never supplies next hops. This is deliberately
not an RF, operating-system scheduling, multi-phone or throughput model.
"""
from __future__ import annotations

import argparse
from collections import deque
import configparser
import json
import multiprocessing as mp
from pathlib import Path
import random
import tempfile

from mesh import bleproto as B, map_setup, mapwire as W
from mesh.config import load_mesh_config, make_router_factory
from mesh.mapbridge import MapGateway, lock_phone, unlock_phone
from mesh.mapledger import RadioLedger
from mesh.realtime import RealtimeNode
from .process_audit import MODES

WARM = 120
STOP = WARM+195
EPOCH = 1800000000


def check(ok, message):
    if not ok:
        raise ValueError(message)


class PipeRadio:
    last_rssi = -92

    def __init__(self, addr):
        self.address=addr
        self.rx=deque()
        self.tx=[]

    def recv(self, timeout):
        return self.rx.popleft() if self.rx else None

    def send(self, packet):
        raise AssertionError("no group sends in a map test")

    def send_to(self, dest, packet):
        magic, _, src, target, _, _ = W.HEADER.unpack_from(packet)
        check(magic==W.MAGIC and src==self.address and dest==target and
              0<dest<65535 and dest!=src and len(packet)+10<=200, "invalid radio handoff")
        self.tx.append(packet.hex())


def send(pipe, value):
    pipe.send_bytes(json.dumps(value,separators=(",",":")).encode())


def receive(pipe, timeout=90):
    if timeout is not None and not pipe.poll(timeout):
        raise TimeoutError("local station timed out")
    return json.loads(pipe.recv_bytes(maxlength=262144))


class Station:
    def __init__(self, root, addr, desk, seed, digest, now, service):
        self.now=now
        self.radio=PipeRadio(addr)
        self.status=[]
        self.phone=B.Reassembler()
        self.points=[]
        self.directed=[]
        self.phone_ready=False
        self.addr,self.desk=addr,desk
        config=configparser.ConfigParser(interpolation=None)
        config["E220-900JP"]=dict(own_address=str(addr), sf="9", routing="map", map_listen="on",
                                  map_roster_sha256=digest, state_dir=str(root), map_service=service,
                                  map_accounting="durable", hop_limit="7",map_interval_sec="12")
        mc=load_mesh_config(config, str(root/"virtual.ini"))
        factory,_,_=make_router_factory(mc,on_event=self.event)

        def create(ctx):
            r=factory(ctx)
            r.wall=lambda: EPOCH+self.now
            return r

        self.node=RealtimeNode(self.radio, create, clock=lambda:self.now,
                               rng=random.Random(10000*seed+addr), on_deliver=self.deliver)
        self.gateway=MapGateway(self.node,self.node.router,map_setup.phone_key(root),self.notify)
        self.gateway.start()
        self.write_phone(b"SYNC|"+b"a"*32, 1)
        self.node.poll(0)
        check(self.phone_ready, "no authenticated local handshake")

    def deliver(self, packet):
        self.gateway.on_deliver(packet)

    def event(self, kind, fields):
        if kind=="map_desk":
            self.directed.append([self.now, fields["src"], fields["hops"]])
        self.gateway.on_event(kind,fields)

    def write_phone(self, text, msg_id):
        g=self.gateway
        locked=lock_phone(g.key,g._up,text)
        frame=B.Frame(B.KIND_MSG,msg_id,0,self.addr,locked)
        for chunk in B.chunk(frame.encode()):
            self.node.post(lambda data=chunk: g.on_ble_write(data))

    def notify(self, chunk):
        ready=self.phone.add(chunk,self.now)
        if not ready:
            return
        frame=B.Frame.decode(ready[1])
        g=self.gateway
        value=unlock_phone(g.key,g._down,frame.payload)
        if value.startswith(b"READY|"):
            self.phone_ready=(value==f"READY|{self.addr}|{self.desk}|{EPOCH+self.now}|".encode()+b"a"*32)
        if value.startswith(b"ADMS|"):
            self.status.append([self.now,value.split(b"|")[3].decode("ascii")])
        if value.startswith(W.APP):
            p=W.Point.from_phone(value)
            self.points.append([self.now,p.src,p.dest])
        check(not value.startswith(b"TXSTOP|"), "ledger fault")

    def step(self, now, incoming, post):
        self.now=now
        if post:
            point=W.Point(self.addr,self.desk,1000+self.addr,EPOCH+now,1,265905,1279795)
            self.write_phone(point.text(), 2)
        self.radio.rx.extend(bytes.fromhex(raw) for raw in incoming)
        for _ in range(max(1,len(incoming))):
            self.node.poll(0)
        packets,self.radio.tx=self.radio.tx,[]
        return packets

    def report(self):
        r=self.node.router
        check(not r.accounting_fault and not r.stats["send_error"],"local admission failure")
        return dict(addr=self.addr, desk=self.desk, ready=self.phone_ready, status=self.status,
                    copies=self.points, directed=self.directed, cached=len(r.snapshot()),
                    restored=r.stats["restored"], duplicates=r.stats["duplicate"],
                    peak_bytes=r.stats["max_bytes60"], sent_errors=r.stats["send_error"])


def worker(pipe, path, addr, desk, seed, restart):
    root=Path(path)/str(addr)
    try:
        if not restart:
            map_setup.init(root,addr,desk,"Lab",Path(path)/f"{addr}.json")
            RadioLedger(root,addr).initialize()
        send(pipe,{"registered":addr})
        config=receive(pipe)
        node=Station(root,addr,desk,seed,**config)
        send(pipe,node.report())
        while True:
            cmd=receive(pipe,None)
            if cmd=="stop":
                send(pipe,node.report())
                return
            send(pipe,node.step(*cmd))
    finally:
        pipe.close()


class Network:
    """Deterministic packet switch. Only the workers can route or sign a report."""
    def __init__(self,path,modes,seed):
        self.ctx=mp.get_context("spawn")
        self.path=path
        self.modes=modes
        self.seed=seed
        self.workers={}
        self.restarts=[]
        self.addrs=range(1,4*len(modes)+1)
        self.final={}
        self.traffic=[]
        self.tx=self.injected=self.lost=self.max_bytes=0
        self.txdata=0

    def launch(self,a,restart=False):
        upstream,child=self.ctx.Pipe(duplex=True)
        desk=4*((a-1)//4)+3
        task=self.ctx.Process(target=worker,args=(child,self.path,a,desk,self.seed,restart))
        task.start()
        child.close()
        self.workers[a]=(upstream,task)

    def collect(self,a):
        pipe,task=self.workers[a]
        send(pipe,"stop")
        report=receive(pipe)
        task.join(30)
        check(task.exitcode==0 and report["addr"]==a, "unclean worker shutdown")
        pipe.close()
        task.close()
        del self.workers[a]
        return report

    def close(self):
        for pipe,task in self.workers.values():
            pipe.close()
            if task.is_alive():
                task.terminate()
            task.join(30)
            task.close()
        self.workers.clear()

    def boot(self,a,tick):
        service="recall" if a%4==3 and self.modes[(a-1)//4]=="restart" else "dispatch"
        send(self.workers[a][0],dict(digest=self.pin,now=tick,service=service))

    def prepare(self):
        for a in self.addrs:
            self.launch(a)
        for a in self.addrs:
            check(receive(self.workers[a][0])==dict(registered=a),"missing worker")
        out=self.path/"public.json"
        self.pin=map_setup.roster([self.path/f"{a}.json" for a in self.addrs],out,
                                  expect_members=len(self.addrs),expect_desks=len(self.modes))
        for a in self.addrs:
            map_setup.write_new(self.path/str(a)/"map-roster.json",out.read_bytes())
            self.boot(a,0)
        for a in self.addrs:
            check(receive(self.workers[a][0])["ready"],"worker did not pair")

    def edges(self, tick):
        graph={a:set() for a in self.addrs}
        def join(a,b):
            graph[a].add(b)
            graph[b].add(a)
        for d,mode in enumerate(self.modes):
            start=4*d+1
            if tick<=WARM or mode in ("steady","restart"):
                join(start,start+1)
                join(start+1,start+2)
            elif mode=="change" or (mode=="rejoin" and tick>=WARM+85):
                join(start,start+3)
                join(start+3,start+2)
            else:
                join(start,start+1)
            if d:
                join(start+3,start-1)
        return graph

    def step(self,tick,previous):
        if tick==WARM+40:
            for d,mode in enumerate(self.modes):
                if mode=="restart":
                    a=4*d+3
                    old=self.collect(a)
                    self.launch(a,True)
                    check(receive(self.workers[a][0])==dict(registered=a),"bad reboot")
                    self.boot(a,tick)
                    new=receive(self.workers[a][0])
                    check(new["ready"] and new["restored"]>0 and not new["cached"],"no reboot evidence")
                    self.restarts.append(dict(at=tick,addr=a,before=old,after=new))
        graph=self.edges(tick)
        incoming={a:[] for a in self.addrs}
        for raw in previous:
            _,kind,src,dst,_,_=W.HEADER.unpack_from(bytes.fromhex(raw))
            if dst not in graph[src]:
                self.lost+=1
            for a in sorted(graph[src]):
                # A monitor also sees other stations' fixed-address packets.
                incoming[a].append(raw)
                if a==dst and kind in (W.REPORT,W.RECEIPT):
                    incoming[a].append(raw)
                    self.injected+=1
        for a in self.addrs:
            send(self.workers[a][0],[tick,incoming[a],tick==WARM and a%4==1])
        packets=[]
        for a in self.addrs:
            for raw in receive(self.workers[a][0]):
                packet=bytes.fromhex(raw)
                _,kind,src,dst,_,_=W.HEADER.unpack_from(packet)
                check(src==a and dst in self.addrs and src!=dst,"unregistered radio")
                self.tx+=1
                self.max_bytes=max(self.max_bytes,len(packet)+10)
                if kind in (W.REPORT,W.RECEIPT):
                    self.txdata+=1
                    self.traffic.append([tick,src,dst,"report" if kind==W.REPORT else "receipt"])
                packets.append(raw)
        return packets

    def run(self):
        try:
            self.prepare()
            packets=[]
            for t in range(STOP+1):
                packets=self.step(t,packets)
            for a in self.addrs:
                self.final[a]=self.collect(a)
        finally:
            self.close()
        return dict(seed=self.seed,processes=len(self.addrs),modes=list(self.modes),
                    warm=WARM,stop=STOP,tx=self.tx,directed_frames=self.txdata,max_bytes=self.max_bytes,
                    unavailable=self.lost,replayed=self.injected,restarts=self.restarts,
                    paths=self.traffic,stations=list(self.final.values()))


def run(modes, seed=17):
    if not 1<=len(modes)<=8 or not set(modes)<=set(MODES) or not 1<=seed<=10000:
        raise ValueError("use 1..8 groups with a supported mode and seed")
    with tempfile.TemporaryDirectory(prefix="adphone-local-lab-") as tmp:
        return Network(Path(tmp),modes,seed).run()


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--modes",nargs="+",choices=MODES,default=list(MODES))
    cli.add_argument("--seeds",nargs="+",type=int,default=[17])
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    if len(set(args.seeds))!=len(args.seeds) or not 1<=len(args.seeds)<=100:
        cli.error("choose 1..100 distinct seeds")
    with args.out.open("x",encoding="utf8",newline="") as f:
        for seed in args.seeds:
            data=run(args.modes,seed)
            f.write(json.dumps(data,sort_keys=True,separators=(",",":"))+"\n")
            f.flush()
            print(seed,data["processes"],data["tx"],data["replayed"],flush=True)


if __name__=="__main__":
    main()
