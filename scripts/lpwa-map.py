"""Standard I/O test adapter for the real BLE command parser and LPWA simulator."""
import argparse
import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from mesh.mapbridge import MapGateway
from sim.map_playback import Demo, POLICIES


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", choices=POLICIES, default="off")
    cli.add_argument("--service", choices=("dispatch","dispatch_compact","community","contact","notice"))
    cli.add_argument("--rejoin", action="store_true", help="restore a different path after 85 seconds")
    args=cli.parse_args(sys.argv[2:])
    gateways = {}
    frames = {1: [],3: []}

    def event(a, name, fields):
        if a in gateways:
            gateways[a].on_event(name, fields)

    extra = dict(service=args.service, sf=9) if args.service else {}
    demo = Demo("return" if args.rejoin else "change", event, policy=args.fetch, **extra)
    sim = demo.sim
    for a in frames:
        node = sim.nodes[a]
        # Static keys are confined to this test process. No station files.
        gateways[a] = MapGateway(node,node.router,bytes([a])*32,
                                 lambda c,a=a: frames[a].append(list(c)))
    sim.deliver_hooks.append(lambda a,d: gateways[a].on_deliver(d) if a in gateways else None)

    for line in sys.stdin:
        cmd = json.loads(line)
        if "write" in cmd:
            gateways[cmd["addr"]].on_ble_write(bytes(cmd["write"]))
        if "trip" in cmd:
            # Inject only the latched fault and event in this synthetic adapter.
            # tests/test_map_ledger.py separately induces a real reservation error.
            failed = gateways[cmd["trip"]]
            failed.router.accounting_fault = True
            failed.on_event("map_accounting_fault", {})
        if "disconnect" in cmd:
            sim.medium.mask = set()
        if "seconds" in cmd:
            sim.run(sim.now + cmd["seconds"])
        print(json.dumps({**frames, "events":demo.events}),flush=True)
        demo.events.clear()
        for f in frames.values():
            f.clear()

if __name__=="__main__":
    main()
