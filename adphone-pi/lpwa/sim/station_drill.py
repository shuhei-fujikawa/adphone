"""Three simulated handheld radios. Export two probe results for the phone drill."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from mesh import packet as P
from mesh.reliable import ReliableRouter
from .engine import Simulator
from .radio import RadioParams
from .scenarios import _share_keys


def probe(connected: bool):
    # One intermediate radio. All three move together. With the mask removed
    # from the second link the first radio is still in Bluetooth range.
    radio = RadioParams(sf=7, shadowing_sigma_db=0, fading_sigma_db=0, packet_error_rate=0)
    mask = {frozenset((1, 2))}
    if connected:
        mask.add(frozenset((2, 3)))
    record = {"connected": connected, "arrived_s": None, "ack_s": None, "relay": False}

    def create(ctx):
        def observe(kind, info):
            if kind == "delivered" and ctx.address == 1 and info["msg_id"] == key.msg_id:
                record["ack_s"] = round(sim.now, 3)
        return ReliableRouter(ctx, hop_limit=7, announce_interval=None, on_event=observe,
                              role="CLIENT", airtime_cap_mode="priority", mobile_routing=True,
                              relay_slotting=True, route_feedback=True, municipal_routing=True)

    positions = {1: (0, 0), 2: (75, 0), 3: (150, 0)}
    sim = Simulator(positions, create, radio, mask=mask, seed=62)
    for a, (x, y) in positions.items():
        sim.medium.set_track(a, [(0, x, y), (60, x, y + 60)])
    _share_keys(sim)
    body = b"ADCK|1|a17c00de"

    def receive(addr, delivery):
        if addr == 3 and delivery.src == 1 and delivery.payload == body and record["arrived_s"] is None:
            record["arrived_s"] = round(sim.now, 3)

    def air(tx):
        if tx.sender == 2 and P.Packet.decode(tx.pkt).type == P.TYPE_DATA:
            record["relay"] = True

    sim.deliver_hooks.append(receive)
    sim.air_hooks.append(air)
    key = sim.nodes[1].router.send(3, body)
    sim.run(60)
    if (record["arrived_s"] is not None) != connected or (record["ack_s"] is not None) != connected:
        raise AssertionError(record)
    if connected and not (record["relay"] and record["arrived_s"] < record["ack_s"]):
        raise AssertionError(record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("station-probes.json"))
    args = parser.parse_args()
    results = {"linked": probe(True), "split": probe(False)}
    print(results)
    args.out.write_text(json.dumps(results, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
