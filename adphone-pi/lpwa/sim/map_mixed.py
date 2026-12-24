"""Read-only cross-version lab. Compare the pinned earlier map code to today's.

Runs in a temporary namespace built from the seven listed source files.
Takes no executable code, configuration or private state from a running Pi.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import itertools
import random
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .map_faults import run
from mesh.mapdispatch import ContactRouter
from mesh.maproute import MapRouter

BASE = "94398f1b8b5ac0d4dd4f4266fe96e396d48b5bc8"
FILES = {
    "maproute":"9a4c37a708f29f40e25bd6698305ea559051e56cfb707d231eb32d7d91b3449a",
    "mapwire":"5ab5d4830eab8e883d470aded29ce616513e9848262ac0fac8153a7dab6d13bc",
    "core":"1999f9785b11d9231ecaf54610a765645effd76b9eca7b032bbbb20716343f7b",
    "airtime":"1df4eab8e33f0c0cf070a54cb77653a45e75fb3710bf935ee4a01a6daabbc2e4",
    "airtime_cap":"358580180bf13790cbe530e6757b4bc655c04066174df399243108fc88fe4ed1",
    "identity":"9fc154e9a068b045009fb6b8ba2058b2b6e5e69be1a634f0464d542822264f80",
    "packet":"3fc0453e4bcceea19df63251b7d2f453617576e866b8760230f90cfc7e373997",
}
# O = previous standard, N = new contact, S = current standard.
# Triplet positions represent the sender, both relays, and the receiving desk.
STACKS = ("SSS",)+tuple("".join(x) for x in itertools.product("ON",repeat=3))
SCENARIOS = ("stable","change","return85","isolated")


def file_bytes(name, directory):
    if directory is None:
        return subprocess.check_output(["git","show",BASE+":lpwa/mesh/"+name+".py"],
                                       cwd=Path(__file__).parent)
    return (Path(directory)/(name+".py")).read_bytes()


@contextmanager
def load_previous(directory=None):
    with tempfile.TemporaryDirectory() as tmp:
        name = "adphone_previous_94398f1"
        dst = Path(tmp)/name
        dst.mkdir()
        (dst/"__init__.py").write_bytes(b"")
        for mod,expected in FILES.items():
            data = file_bytes(mod,directory).replace(b"\r\n",b"\n")
            if hashlib.sha256(data).hexdigest()!=expected:
                raise ValueError(f"unexpected source file: {mod}")
            (dst/(mod+".py")).write_bytes(data)
        if name in sys.modules:
            raise ValueError("previous version already loaded")
        sys.path.insert(0,tmp)
        try:
            yield importlib.import_module(name+".maproute")
        finally:
            sys.path.remove(tmp)
            for k in list(sys.modules):
                if k==name or k.startswith(name+"."):
                    del sys.modules[k]


class Mixed:
    def __init__(self, previous, profile, seed):
        if profile not in STACKS:
            raise ValueError("invalid version profile")
        self.prev=previous
        self.profile=profile
        # Generate the same synthetic public roster independently on the
        # earlier stack, never share signing objects across implementations.
        rng=random.Random(87000000+seed)
        self.ids={i:previous.Identity.from_seed(rng.randbytes(64)) for i in range(1,5)}
        self.book=previous.W.Roster([previous.W.Member(i,3,x.ed_pub,x.dh_pub)
                                     for i,x in self.ids.items()],rng.randbytes(32))

    def router(self, node, opts):
        addr=node.address
        implementation=self.profile[{1:0,2:1,3:2,4:1}[addr]]
        if implementation=="O":
            if opts["roster"].domain!=self.book.domain:
                raise ValueError("different domains")
            self.book.check_self(addr,opts["identity"])
            return self.prev.MapRouter(node,**(opts|dict(identity=self.ids[addr],roster=self.book)))
        return (ContactRouter if implementation=="N" else MapRouter)(node,**opts)

    def submission(self,point):
        return self.prev.W.Point.from_phone(point.text()) if self.profile[0]=="O" else point


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path,required=True)
    cli.add_argument("--reference",type=Path,help="pinned earlier mesh files, otherwise read local Git")
    cli.add_argument("--seeds",type=int,default=50)
    args=cli.parse_args()
    if not 1<=args.seeds<=10000:
        cli.error("choose 1..10000 seeds")
    writer=None
    with load_previous(args.reference) as previous, args.out.open("x",encoding="utf8",newline="") as f:
        for case in SCENARIOS:
            for profile in STACKS:
                rows=[]
                for seed in range(1,args.seeds+1):
                    row=run(case,"quiet",seed,240,stack=Mixed(previous,profile,seed))
                    row["mode"]=profile
                    if case=="isolated" and (row["desk180"] or row["ack180"]):
                        raise ValueError("receipt during isolation")
                    rows.append(row)
                if writer is None:
                    writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
                    writer.writeheader()
                writer.writerows(rows)
                f.flush()
                print(case,profile,*(sum(r[k] for r in rows) for k in ("desk180","ack180","tx")),flush=True)


if __name__=="__main__":
    main()
