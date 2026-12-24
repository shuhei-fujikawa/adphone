import { cellFor, type Contact, type Zone } from "./contact";
import type { Point } from "./geo";
import { recentStations, stationCell, type StationRecord } from "./station";

// This scenario uses real streets, with synthetic radio evidence only.
export const START = { lat: 26.5905, lng: 127.9795 };
export type StationScene = "normal" | "moved" | "stale";
// Scenario snapshots only. Changing the station's cell never changes a street.
export function drillStations(scene: StationScene, now: number) {
  const sample = (station: number, lat: number, lng: number, ack: boolean, age: number): StationRecord =>
    ({ station, ...stationCell({lat, lng}), ack, via:"drill", at:now - (scene === "stale" ? 245_000 : age) });
  return recentStations([
    scene === "moved" ? sample(17,26.5953,127.9774,false,5000) : sample(17,26.5914,127.9795,false,20_000),
    { ...sample(21,26.5922,127.9806,true,35_000), pattern:"repeated" },
  ], now);
}
export function drill(p: Point, now: number, tested = false, shared = false) {
  const zones: Zone[] = [];
  function sample(lat: number, lng: number, kind: Zone["kind"], minutes: number) {
    zones.push({ ...cellFor({ lat, lng }), kind, at: now - minutes * 60_000, source: "drill" });
  }
  sample(26.591, 127.979, "gap", 1);
  sample(26.593, 127.981, "ack", 2);
  sample(26.591, 127.981, "heard", 3);
  sample(26.593, 127.977, "present", 4);
  sample(26.591, 127.975, "internet", 3);
  sample(26.595, 127.983, "present", 6);
  const cell = cellFor(p);
  const zone = zones.find(z => z.cell === cell.cell);
  const heard = zone?.kind === "ack" || zone?.kind === "heard";
  if (shared) sample(p.lat, p.lng, "present", 0);
  const condition: Contact = heard ? (tested ? "ack" : "heard") : zone?.kind === "internet" ? "internet" : "gap";
  return { zones, heard, condition };
}
