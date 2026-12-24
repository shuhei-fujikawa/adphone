/** Coordinates in degrees, distances in metres, times in milliseconds since epoch. */
export type Point = { lat: number; lng: number };
export type Fix = Point & { accuracy: number; at: number; source: "gps" | "manual" | "drill" };
export const METRES = 111195;
export function scaleX(at: Point) {
  return METRES * Math.cos((at.lat * Math.PI) / 180);
}
export function valid(p: Point) {
  return Number.isFinite(p.lat) && Number.isFinite(p.lng) &&
    Math.abs(p.lat) < 89 && Math.abs(p.lng) < 180;
}
export function distance(a: Point, b: Point) {
  return Math.hypot((a.lng - b.lng) * scaleX(a), (a.lat - b.lat) * METRES);
}
export function shift(p: Point, east: number, north: number): Point {
  return { lat: p.lat + north / METRES, lng: p.lng + east / scaleX(p) };
}
export function direction(a: Point, b: Point) {
  const angle = Math.atan2((b.lng - a.lng) * scaleX(a), (b.lat - a.lat) * METRES);
  return ["北", "北東", "東", "南東", "南", "南西", "西", "北西"][(Math.round(4 * angle / Math.PI) + 8) % 8];
}
export function between(a: Point, b: Point, t: number): Point {
  return { lat: a.lat + (b.lat - a.lat) * t, lng: a.lng + (b.lng - a.lng) * t };
}
export function project(p: Point, a: Point, b: Point) {
  const mx = scaleX(p);
  const x = (b.lng - a.lng) * mx;
  const y = (b.lat - a.lat) * METRES;
  const dot = (p.lng - a.lng) * mx * x + (p.lat - a.lat) * METRES * y;
  const t = Math.max(0, Math.min(1, dot / (x*x + y*y || 1)));
  const point = between(a, b, t);
  return { point, t, gap: distance(p, point) };
}
export function onPath(points: Point[], metres: number) {
  let left = Math.max(0, metres);
  for (let i = 1; i < points.length; i++) {
    const d = distance(points[i-1], points[i]);
    if (d > left) return between(points[i-1], points[i], left / d);
    left -= d;
  }
  return points[points.length - 1];
}
export function ageMs(at: number, now: number) {
  return Number.isFinite(at) && at > 0 && at <= now ? now - at : Infinity;
}
export function accuracyOk(fix: Fix | null, now: number): fix is Fix {
  return !!fix && valid(fix) && (fix.source === "manual" ||
    (ageMs(fix.at, now) <= 45_000 && Number.isFinite(fix.accuracy) && fix.accuracy > 0 && fix.accuracy <= 50));
}
export function distanceLabel(m: number) {
  if (!Number.isFinite(m)) return "距離不明";
  return m < 10 ? "10 m未満" : m >= 1000 ? (m / 1000).toFixed(1) + " km" : Math.round(m / 10) * 10 + " m";
}
export function ageLabel(at: number, now: number) {
  const age = ageMs(at, now);
  return !Number.isFinite(age) ? "時刻不明" : age < 60_000 ? "1分以内" : Math.floor(age / 60_000) + "分前";
}
export function cellDistanceLabel(origin: Point, z: Point) {
  const d = distance(origin, z);
  if (d < 160) return "この付近";
  return direction(origin, z) + " 約" + distanceLabel(Math.round(d / 100) * 100);
}

// Clip the route against actual cell boundaries. Only annotate the already chosen
// route. No radio measurement or check-in can change a destination or a road cost.
export function inCell(a: Point, b: Point, zone: Point, size: number) {
  let enter = 0;
  let leave = 1;
  for (const key of ["lat", "lng"] as const) {
    const delta = b[key] - a[key], base = zone[key] - a[key];
    if (!delta) {
      if (Math.abs(base) >= size / 2 - 1e-12) return null;
      continue;
    }
    const p = (base - size / 2) / delta, q = (base + size / 2) / delta;
    enter = Math.max(enter, Math.min(p, q));
    leave = Math.min(leave, Math.max(p, q));
    if (leave <= enter) return null;
  }
  return { enter, leave };
}
