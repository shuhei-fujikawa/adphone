import { cellFor, recent, type Zone } from "./contact";
import { ageMs, between, distance, inCell, METRES, scaleX, type Point } from "./geo";
import type { Block, Route } from "./route";
import { STATION_CELL, STATION_TTL, recentStations, type StationRecord } from "./station";

export type Crossing = { offset: number; end: number; points: Point[] };
export type StationHint = Crossing & { station: StationRecord; distance: number };
export const WALK_METRES_SEC = 1; // filter only, not a promised arrival time
export const SLOW_METRES_SEC = 0.6;
export const MIN_CROSSING = 12;

// These are expiry limits for guidance, not a radio range estimate. Repeated
// observations in one cell can stay eligible until the absolute four-minute
// cutoff. A move or a single sample receives a much shorter window.
export function hintLifetime(s: StationRecord) {
  return s.pattern === "changed" ? 45_000 : s.pattern === "repeated" ? STATION_TTL : 135_000;
}

// Only consider actual stretches of the selected street polyline. Merging
// consecutive pieces avoids losing a crossing at a junction or on a curve.
export function firstCrossing(path: Point[], spot: Point): Crossing | null {
  let run: Crossing | null = null;
  let travelled = 0;
  for (let i = 1; i < path.length; ++i) {
    const a = path[i-1], b = path[i], length = distance(a, b);
    if (!length) continue;
    const part = inCell(a, b, spot, STATION_CELL);
    if (part) {
      const offset = travelled + part.enter * length;
      if (!run) run = { offset, end: offset, points: [between(a, b, part.enter)] };
      run.end = travelled + part.leave * length;
      run.points.push(between(a, b, part.leave));
    }
    if (run && (!part || part.leave < 1)) {
      if (run.end - run.offset >= MIN_CROSSING) return run;
      run = null;
    }
    travelled += length;
  }
  return run && run.end - run.offset >= MIN_CROSSING ? run : null;
}

function intersectsBlock(p: Point, b: Block) {
  const x = Math.max(0, Math.abs(p.lng - b.lng) - STATION_CELL / 2) * scaleX(p);
  const y = Math.max(0, Math.abs(p.lat - b.lat) - STATION_CELL / 2) * METRES;
  return Math.hypot(x, y) <= b.radius;
}

// Never returns a destination or a new path. A connection to the local Pi
// alone is not evidence of an end-to-end message reaching its destination.
export function stationOnRoute(route: Route | null, records: StationRecord[], zones: Zone[],
                               blocks: Block[], now: number, myStation?: number, slow = false): StationHint | null {
  if (!route || route.length < 20 || route.path.length < 2) return null;
  const pace = slow ? SLOW_METRES_SEC : WALK_METRES_SEC;
  const negative = new Map<string, number>();
  for (const z of recent(zones, now)) {
    if (z.kind === "gap" || z.kind === "tried")
      negative.set(z.cell, Math.max(negative.get(z.cell) ?? 0, z.at));
  }
  // Cache street geometry per cell. Test age per station so a recently
  // moving radio cannot mask a still-eligible observation in the same cell.
  const byCell = new Map<string, Crossing | null>();
  let best: StationHint | null = null;
  for (const s of recentStations(records, now)) {
    const age = ageMs(s.at, now);
    if (s.conflict || s.station === myStation || age >= hintLifetime(s) ||
        (negative.get(cellFor(s).cell) ?? 0) >= s.at ||
        distance(route.path[0], s) > route.length + 90) continue;
    if (!byCell.has(s.cell)) {
      const crossing = firstCrossing(route.path, s);
      byCell.set(s.cell, crossing && !blocks.some(b => intersectsBlock(s, b)) ? crossing : null);
    }
    const crossing = byCell.get(s.cell);
    if (!crossing) continue;
    const ahead = route.startGap + crossing.offset;
    if (age + (ahead + MIN_CROSSING) / pace * 1000 >= hintLifetime(s)) continue;
    const previous = best?.station;
    const preferred = previous && ((previous.via === "code" && s.via !== "code") ||
      ((previous.via === "code") === (s.via === "code") &&
        (s.at > previous.at || (s.at === previous.at && s.ack && !previous.ack))));
    if (!best || ahead < best.distance || (ahead === best.distance && preferred))
      best = { ...crossing, distance: ahead, station: s };
  }
  return best;
}
