/** One consented observation of a BLE gateway. The receiver never gets a GPS fix. */
import { isAddr, type Receiver } from "./contact";
import { accuracyOk, ageMs, valid, type Fix, type Point } from "./geo";

export const STATION_CELL = 0.001; // about 99 x 111 m in Nago
export const STATION_TTL = 240_000;
export const STATION_LIMIT = 1024;
export const STATION_FIX_AGE = 15_000;
export const STATION_ACCURACY = 30;
export const STATION_PREFIX = "ADST|";
export type StationSource = "mesh" | "code" | "drill";
export type StationArea = Point & { cell: string; station: number; at: number; ack: boolean };
export type StationRecord = StationArea & {
  via: StationSource; conflict?: boolean; pattern?: "changed" | "repeated";
};
export type StationDraft = StationArea & { session: number };
type Link = Pick<Receiver, "connection" | "gateway" | "sampledAt"> & { session: number };

function grid(x: number, y: number) {
  return { cell: x + "," + y, lat: (y + 0.5) * STATION_CELL, lng: (x + 0.5) * STATION_CELL };
}
export function stationCell(p: Point) {
  return grid(Math.floor(p.lng / STATION_CELL), Math.floor(p.lat / STATION_CELL));
}

// A fresh GPS callback must belong to this live Bluetooth session. A node list
// proves recent BLE traffic, not a successful transmission to another station.
export function captureStation(r: Link, fix: Fix | null, since: number, now: number, ackAt = 0): StationDraft | null {
  const station = r.gateway?.addr;
  if (r.connection !== "connected" || !isAddr(station) || !Number.isSafeInteger(r.session) ||
      !Number.isFinite(since) || since <= 0 || ageMs(r.sampledAt, now) > 45_000 ||
      !accuracyOk(fix, now) || fix.source !== "gps" || fix.at < since ||
      ageMs(Math.floor(fix.at / 1000) * 1000, now) > STATION_FIX_AGE || fix.accuracy > STATION_ACCURACY) return null;
  const ack = ackAt >= since && ageMs(ackAt, now) <= STATION_FIX_AGE &&
    fix.at <= ackAt && ackAt <= fix.at + 5000;
  return { ...stationCell(fix), at: Math.floor(fix.at / 1000) * 1000, station, ack, session: r.session };
}

// Confirm exactly the area the user saw. Revalidate permission, age, session
// and position on the tap. A move or disconnect cancels the pending consent.
export function stillInArea(draft: StationDraft, current: StationDraft | null, now: number) {
  return current !== null && draft.station === current.station && draft.session === current.session &&
    draft.cell === current.cell && draft.at <= current.at &&
    ageMs(draft.at, now) <= STATION_FIX_AGE;
}
export function sameObservation(draft: StationDraft, current: StationDraft | null, now: number) {
  return stillInArea(draft, current, now) && (!draft.ack || current?.ack === true);
}

// Codes and group messages use the same format. Never include station or user
// names, coordinates below cell resolution, a device id or a track.
export function encodeStation(s: StationArea, nonce: string, now: number) {
  if (!isAddr(s.station) || !Number.isSafeInteger(s.at) || s.at % 1000 !== 0 ||
      ageMs(s.at, now) > STATION_FIX_AGE || !valid(s) || s.cell !== stationCell(s).cell ||
      !/^[0-9a-f]{8}$/.test(nonce)) return null;
  const body = ["ADST", "1", nonce, s.at / 1000, s.station, s.cell, s.ack ? "A" : "L"].join("|");
  return decodeStation(body, now, "mesh", s.station) ? body : null;
}
export function decodeStation(body: string, now: number, via: "mesh" | "code", frameSource?: number): StationRecord | null {
  if (body.length > 56) return null;
  const m = /^ADST\|1\|[0-9a-f]{8}\|([1-9]\d{9})\|(0|[1-9]\d{0,4})\|(-?\d{1,6}),(-?\d{1,5})\|([AL])$/.exec(body);
  if (!m) return null;
  const at = Number(m[1]) * 1000, station = Number(m[2]), spot = grid(Number(m[3]), Number(m[4]));
  if (!isAddr(station) || !Number.isFinite(now) || ageMs(at, now) >= STATION_TTL ||
      (via === "mesh" && frameSource !== station) || !valid(spot) || spot.cell !== m[3] + "," + m[4]) return null;
  return { ...spot, station, at, ack: m[5] === "A", via };
}

export function recentStations(records: StationRecord[], now: number) {
  return records.filter(s => ageMs(s.at, now) < STATION_TTL).slice(0, STATION_LIMIT);
}
export function recordStation(records: StationRecord[], next: StationRecord, now: number) {
  const fresh = recentStations(records, now);
  if (ageMs(next.at, now) >= STATION_TTL || !isAddr(next.station) || !valid(next)) return fresh;
  const prior = fresh.find(s => s.station === next.station);
  if (prior) {
    // A manually relayed code cannot displace a radio record. Two phones
    // attached to one Pi may disagree, including near a cell boundary.
    if (prior.via === "mesh" && next.via === "code") return fresh;
    if (prior.via === next.via) {
      if (prior.at > next.at) return fresh;
      if (prior.at === next.at) {
        if (prior.conflict) return fresh;
        if (prior.cell !== next.cell) next = { ...prior, conflict: true, ack: false };
        else if (prior.ack || !next.ack) return fresh;
        else next = { ...prior, ack: true };
      } else if (prior.via === "mesh" && !prior.conflict) {
        // A change could also be positioning error at a cell boundary.
        // Keep only a conservative label, never the previous location.
        if (prior.cell !== next.cell) next = { ...next, pattern: "changed" };
        else if (next.at-prior.at >= 60_000) next = { ...next, pattern: "repeated" };
        else if (prior.pattern) next = { ...next, pattern:prior.pattern };
      }
    }
  }
  const result = [next, ...fresh.filter(s => s.station !== next.station)];
  return result.sort((a, b) => b.at - a.at).slice(0, STATION_LIMIT);
}

export function stationEvidence(s: StationArea) {
  return s.ack ? "接続と他局の応答" : "Bluetooth接続のみ";
}
export function stationSource(s: StationRecord) {
  return s.via === "drill" ? "訓練" : s.via === "code" ? "手渡し・未確認" : "グループ共有";
}
export function observationNote(s: StationRecord) {
  if (s.pattern === "changed") return "前回と区画が違います。移動や測位誤差の可能性があります。";
  if (s.pattern === "repeated") return "同じ区画で複数回観測。今もいるかは未確認です。";
  return "局は移動している場合があります。";
}
