"""Offline BLE v2 interoperability fixture. Execute with lpwa as the test root."""
import json
import random
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(sys.argv[1]).resolve(strict=True)))

from mesh import gnss as G
from mesh.gateway import MeshGateway
from mesh.reliable import ReliableRouter
from mesh.store import Store
from sim.defaults import router_params


def simulate(inputs):
    ctx = Mock(address=7)
    ctx.now.return_value = 100.
    ctx.random.return_value = random.Random(17)
    router = ReliableRouter(ctx, **router_params("routed_v2", sf=9))
    replies = []
    gnss = Mock()
    fix = G.GnssFix(-12.3456789, 151.456789, 8., 7, None)
    gnss.snapshot.side_effect = [
        G.GnssSnapshot(G.KIND_LIVE, fix, 4.),
        G.GnssSnapshot(G.KIND_SAVED, fix, 205.),
        G.GnssSnapshot(G.KIND_NONE, None, None),
    ]
    with closing(Store()) as store:
        gateway = MeshGateway(ctx, router, store, lambda b:replies.append(list(b)),
                              info={"routing":"routed"}, gnss=gnss, wall=lambda:1000.)
        gateway.start()
        for data in inputs:
            gateway.on_ble_write(bytes(data))
        if ctx.transmit.called or store.last_seq():
            raise RuntimeError("unexpected radio submission or stored message")
    return replies


if __name__ == "__main__":
    print(json.dumps(simulate(json.load(sys.stdin)),separators=(",",":")))
