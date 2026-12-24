import nago from "../assets/recovery/nago.json";
import { CELL, latestByCell, type Zone } from "./contact";
import { accuracyOk, direction, distance, distanceLabel, inCell, project, valid, type Fix, type Point } from "./geo";
import { snap, streets, type Segment, type Streets } from "./roads";

export const HAZARD = ["未選択", "洪水", "土砂災害", "高潮", "地震", "津波", "大規模な火事", "内水氾濫", "火山現象"];
export const CATALOG = nago.sites;
export const AS_OF = nago.accessed;
export type Site = typeof CATALOG[number];
export type Block = Point & { radius: number; label: string };
export type Route = {
  site: Site; path: Point[]; length: number; startGap: number; endGap: number; steps: boolean;
};
export type Plan = { routes: Route[]; why: string; candidates: Site[] };
const LIMIT = 2500;
const clear = (a: Point, b: Point, blocks: Block[]) => !blocks.some(p => project(p, a, b).gap <= p.radius);

// Road nodes are shared by identity only at matching source vertices. A visual crossing
// (e.g. a bridge over a road) never becomes an invented intersection.
type Cost = { point: Point; cost: number };
class Nearest {
  private heap: Cost[] = [];
  add(v: Cost) {
    let i = this.heap.length;
    while (i > 0) {
      const parent = (i - 1) >> 1;
      if (this.heap[parent].cost <= v.cost) break;
      this.heap[i] = this.heap[parent];
      i = parent;
    }
    this.heap[i] = v;
  }
  take() {
    const first = this.heap[0];
    const last = this.heap.pop();
    if (!last || !this.heap.length) return first;
    let i = 0;
    while (i*2 + 1 < this.heap.length) {
      let child = i*2 + 1;
      if (child + 1 < this.heap.length && this.heap[child+1].cost < this.heap[child].cost) child++;
      if (this.heap[child].cost >= last.cost) break;
      this.heap[i] = this.heap[child];
      i = child;
    }
    this.heap[i] = last;
    return first;
  }
}

function distances(start: NonNullable<ReturnType<typeof snap>>, segments: Segment[]) {
  const neighbors = new Map<Point, Segment[]>();
  for (const edge of segments) {
    for (const point of [edge.a, edge.b]) {
      const items = neighbors.get(point);
      if (items) items.push(edge);
      else neighbors.set(point, [edge]);
    }
  }
  const queue = new Nearest();
  const best = new Map<Point, number>();
  const prev = new Map<Point, { via: Point; steps: boolean }>();
  function visit(point: Point, via: Point, cost: number, steps: boolean) {
    if (cost > LIMIT || (best.get(point) ?? Infinity) <= cost) return;
    best.set(point, cost);
    prev.set(point, { via, steps });
    queue.add({ point, cost });
  }
  for (const p of [start.edge.a, start.edge.b]) visit(p, start.point, distance(start.point, p), start.edge.steps);
  for (let item = queue.take(); item; item = queue.take()) {
    if (item.cost !== best.get(item.point)) continue;
    for (const edge of neighbors.get(item.point) ?? []) {
      const next = edge.a === item.point ? edge.b : edge.a;
      visit(next, item.point, item.cost + distance(item.point, next), edge.steps);
    }
  }
  return function pathTo(end: NonNullable<ReturnType<typeof snap>>) {
    if (start.edge === end.edge) {
      return { length: distance(start.point, end.point), path: [start.point, end.point], steps: start.edge.steps };
    }
    let steps = end.edge.steps;
    const lengthAt = (p: Point) => (best.get(p) ?? Infinity) + distance(p, end.point);
    let last = lengthAt(end.edge.a) <= lengthAt(end.edge.b) ? end.edge.a : end.edge.b;
    const length = lengthAt(last);
    if (!Number.isFinite(length) || length > LIMIT) return null;
    const path: Point[] = [end.point, last];
    for (let step = prev.get(last); step; step = prev.get(last)) {
      last = step.via;
      path.push(last);
      steps ||= step.steps;
    }
    return { path: path.reverse(), length, steps };
  };
}

export function plan(fix: Fix | null, hazard: number, blocks: Block[], now: number,
                     avoidSteps = false, catalog = CATALOG, source?: Streets): Plan {
  const stop = (why: string, candidates: Site[] = []): Plan => ({ why, routes: [], candidates });
  if (!hazard || !HAZARD[hazard]) return stop("災害の種類を選ぶと、対象の指定緊急避難場所を探せます。");
  if (!fix || !valid(fix)) return stop("現在地を取得するか、地図で出発点を指定してください。");
  if (!accuracyOk(fix, now)) return stop("位置情報が古いか誤差が大きいため、経路を一時停止しました。");
  const candidates = catalog.filter(s => s.hazards.includes(hazard) && distance(s, fix) <= LIMIT)
    .sort((a, b) => distance(fix, a) - distance(fix, b));
  if (!candidates.length) return stop("周囲2.5 kmに、この災害の指定を確認できる場所がありません。自治体の案内を優先してください。");
  const local = blocks.filter(h => valid(h) && distance(h, fix) <= LIMIT + h.radius + 250);
  if (local.some(b => distance(fix, b) <= b.radius + fix.accuracy))
    return stop("出発点の付近に危険報告があります。経路表示を止めています。現地の指示と身の安全を優先してください。", candidates);
  const segments = (source ?? streets()).near(fix, LIMIT + 150)
    .filter(e => e.walk && !(avoidSteps && e.steps) && clear(e.a, e.b, local));
  const start = snap(fix, segments, 35);
  if (!start || !clear(fix, start.point, local)) return stop("出発点の近くに対象の徒歩道が見つかりません。現地の案内を確認してください。", candidates);
  const pathTo = distances(start, segments);
  const routes: Route[] = [];
  for (const site of candidates) {
    // An emergency site is often a building centroid. Show only the mapped road; never
    // draw the unverified connector to a building/entrance or across a blocked segment.
    const end = snap(site, segments, 65);
    if (!end || !clear(end.point, site, local)) continue;
    const route = pathTo(end);
    if (!route || route.length + start.gap + end.gap > LIMIT) continue;
    routes.push({ ...route, site, startGap: start.gap, endGap: end.gap });
  }
  const cost = (r: Route) => r.length + r.startGap + r.endGap;
  routes.sort((a, b) => cost(a) - cost(b));
  return { routes, why: routes.length ? "" : "使える徒歩経路を確認できません。自治体の案内と現地の標識を確認してください。", candidates };
}

export function signalOnRoute(route: Route | null, zones: Zone[], now: number) {
  if (!route) return null;
  const signals = latestByCell(zones, now).filter(z => z.kind === "ack" || z.kind === "internet" || z.kind === "worked");
  let total = 0;
  for (let i = 1; i < route.path.length; i++) {
    const a = route.path[i - 1], b = route.path[i], length = distance(a, b);
    let match: { zone: Zone; distance: number } | null = null;
    for (const zone of signals) {
      const t = inCell(a, b, zone, CELL)?.enter;
      if (t != null && (!match || total + t * length < match.distance)) match = { zone, distance: total + t * length };
    }
    if (match) return match;
    total += length;
  }
  return null;
}

// Compute the direction along the actual first street. A straight bearing to a
// point farther down the route can cut across a corner or a building.
export function sections(path: Point[]) {
  const legs: { heading: string; offset: number; length: number }[] = [];
  let offset = 0;
  for (let i = 1; i < path.length; i++) {
    const start = path[i-1], end = path[i];
    const length = distance(start, end);
    if (!length) continue;
    const heading = direction(start, end);
    const last = legs[legs.length-1];
    if (last?.heading === heading) last.length += length;
    else legs.push({ heading, offset, length });
    offset += length;
  }
  return legs;
}

export function instructions(route: Route) {
  if (route.length < 20) return "経路の終点付近です。入口と利用可否を現地で確認";
  const first = sections(route.path)[0];
  if (!first || first.length < 10) return "始点付近で道が曲がります。青線を拡大して確認";
  return "青線の始点から" + first.heading + "方向に約" + distanceLabel(first.length);
}
