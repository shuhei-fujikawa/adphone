"""Local provisioning only. Exchange public cards over a trusted offline channel.

No generated secret or pairing string is ever written to stdout. Files are
created exclusively. The operator controls the distribution of the roster
digest, pairing card, permitted members and revocation/re-provisioning.
"""
from __future__ import annotations

import argparse
import configparser
import hashlib
import io
import json
import os
from pathlib import Path

from . import mapwire as W
from .identity import Identity


def write_new(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(data)


def _public(row):
    if not isinstance(row, dict) or not set(row) <= {"addr","desk","ed","dh","name"}:
        raise ValueError("expected a public member card")
    return W.Member(row["addr"],row["desk"],bytes.fromhex(row["ed"]),bytes.fromhex(row["dh"]),row.get("name",""))


def _json(data):
    return (json.dumps(data, sort_keys=True, separators=(",",":"), ensure_ascii=False)+"\n").encode()


def phone_key(state):
    key = (state/"map-phone.key").read_bytes()
    if len(key)!=32 or not any(key):
        raise ValueError("missing or invalid local pairing key")
    return key


def init(state, addr, desk, name, out):
    if (not W.address(addr) or not W.address(desk) or len(name.encode())>48 or
            any(not c.isprintable() for c in name)):
        raise ValueError("invalid logical address, desk or station label")
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    identity = Identity.load_or_create(str(state/"identity.key"))
    if not (state/"map-phone.key").exists():
        write_new(state/"map-phone.key",os.urandom(32))
    phone_key(state)
    public = dict(addr=addr,desk=desk,ed=identity.ed_pub.hex(),dh=identity.dh_pub.hex(),name=name)
    write_new(out,_json(public))


def public_cards(folder):
    """Read only individual JSON registration cards from a reviewed, flat directory."""
    for path in folder.iterdir():
        if path.suffix.lower() != ".json":
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("expected ordinary public cards")
        yield path


def roster(cards, out, *, expect_members=None, expect_desks=None):
    members = []
    for path in cards:
        if len(members) >= 65534:
            raise ValueError("too many public cards")
        if path.stat().st_size > 2048:
            raise ValueError("oversize public member card")
        member = json.loads(path.read_bytes())
        _public(member)
        members.append(member)
    members.sort(key=lambda item:item["addr"])
    raw = _json(dict(version=1,members=members))
    digest = hashlib.sha256(raw).digest()
    book = W.Roster([_public(row) for row in members],digest)
    if (expect_members is not None and len(book.members) != expect_members or
            expect_desks is not None and len(book.desks) != expect_desks):
        raise ValueError("unexpected number of stations or desks")
    if len(raw) > W.MAX_ROSTER_BYTES:
        raise ValueError("roster exceeds receiver limit")
    write_new(out,raw)
    return digest.hex()


def pair(state, addr, digest, out):
    if not (state/"identity.key").is_file():
        raise ValueError("station has not been provisioned")
    book = W.Roster.load(str(state/"map-roster.json"),digest)
    book.check_self(addr,Identity.load_or_create(str(state/"identity.key")))
    data = f"ADPHONE-MAP/1/{addr}/".encode()+phone_key(state).hex().encode()
    if out.name.endswith(".map-card.png"):
        try:
            import qrcode
        except ImportError as exc:
            raise ValueError("optional local PNG output needs qrcode[pil]") from exc
        buf = io.BytesIO()
        qrcode.make(data).save(buf,format="PNG")
        write_new(out,buf.getvalue())
    elif out.name.endswith(".map-card.txt"):
        write_new(out,data+b"\n")
    else:
        raise ValueError("private card filenames must end in .map-card.txt or .map-card.png")


def check(path):
    from .config import load_mesh_config, make_router_factory
    cfg = configparser.ConfigParser()
    with open(path, encoding="utf-8") as stream:
        cfg.read_file(stream)
    mc = load_mesh_config(cfg,str(path.resolve()))
    if mc.routing != "map":
        raise ValueError("choose routing=map in this dedicated station configuration")
    factory, _, _ = make_router_factory(mc)
    phone_key(Path(mc.state_dir))
    import random
    from types import SimpleNamespace
    router = factory(SimpleNamespace(address=mc.address, random=lambda: random.Random(0)))
    if router.ledger is not None:
        router.ledger.check()
    section = "E220-900JP"
    required_rf = ("own_channel","baud_rate","transmission_method_type","subpacket_size",
                   "sf","bw","rssi_byte_flag","transmitting_power")
    return dict(schema="adphone-map-check/2", addr=mc.address,desk=router.desk,members=len(router.book.members),
                roster_sha256=router.book.domain.hex(), sf=mc.sf, bw_hz=mc.bw_hz,
                rf_explicit=all(cfg.has_option(section, field) for field in required_rf),
                channel=cfg.getint(section, "own_channel", fallback=0),
                power=cfg.getint(section, "transmitting_power", fallback=None),
                rssi=cfg.getint(section, "rssi_byte_flag", fallback=None),
                airtime_sec=mc.airtime_budget,
                hardware_rx=65535 if router.listen else mc.address,monitor=router.listen,
                hop_limit=router.hop_limit,interval=router.interval,paths=mc.map_paths,
                bytes_per_minute=router.byte_budget,quick_fetch=router.quick_fetch,
                economy=router.economy,dense=router.dense,invited=router.invited,priority=router.priority,
                service=mc.map_service,accounting=mc.map_accounting,offer_signal=router.offer_signal,
                hardware_checked=False)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action",required=True)
    for kind in ("init","pair"):
        parser = sub.add_parser(kind)
        parser.add_argument("--state",type=Path,required=True)
        parser.add_argument("--addr",type=int,required=True)
        parser.add_argument("--out",type=Path,required=True)
        if kind=="init":
            parser.add_argument("--desk",type=int,required=True)
            parser.add_argument("--name",default="")
        else:
            parser.add_argument("--digest",required=True)
    parser = sub.add_parser("roster")
    parser.add_argument("cards",type=Path,nargs="*")
    parser.add_argument("--cards-dir",type=Path,help="directory of verified public .json cards, no recursion")
    parser.add_argument("--expect-members",type=int,help="check the station count before writing")
    parser.add_argument("--expect-desks",type=int,help="check the mobile desk count before writing")
    parser.add_argument("--out",type=Path,required=True)
    sub.add_parser("check").add_argument("config",type=Path)
    ledger = sub.add_parser("init-ledger", help="create a new empty admission ledger once, before first use")
    ledger.add_argument("--state",type=Path,required=True)
    ledger.add_argument("--addr",type=int,required=True)
    a = cli.parse_args()
    try:
        if a.action=="init":
            init(a.state,a.addr,a.desk,a.name,a.out)
        elif a.action=="roster":
            if bool(a.cards)==(a.cards_dir is not None):
                cli.error("supply individual public cards or --cards-dir")
            cards = a.cards if a.cards else public_cards(a.cards_dir)
            digest = roster(cards, a.out, expect_members=a.expect_members, expect_desks=a.expect_desks)
            print("map_roster_sha256="+digest)
        elif a.action == "init-ledger":
            from .mapledger import RadioLedger
            RadioLedger(a.state, a.addr).initialize()
        elif a.action=="pair":
            pair(a.state,a.addr,a.digest,a.out)
        else:
            print(json.dumps(check(a.config),sort_keys=True))
    except (ValueError,KeyError,TypeError,AttributeError,OSError,configparser.Error) as exc:
        # Do not include input contents or secret material in diagnostics.
        cli.error("could not provision or validate station ("+type(exc).__name__+
                  "). Check files, addresses, membership, pins and permissions.")


if __name__=="__main__":
    main()
