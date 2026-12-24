// Build the app's actual route and observation functions for both synthetic studies.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { build } from "esbuild";

await build({
  stdin: { resolveDir: process.cwd(), contents:
    ["geo", "roads", "route", "station", "stationRoute"].map(m => 'export * from "./recovery/'+m+'";').join("\n") },
  outfile:"dist/station-walk.cjs", bundle:true, platform:"node",
});
export const { plan, streets, METRES, between, distance, onPath, scaleX, shift, stationOnRoute,
  captureStation, encodeStation, decodeStation, recordStation, STATION_TTL, hintLifetime } =
  createRequire(import.meta.url)("../dist/station-walk.cjs");
export const now = 1800000000000, center={lat:26.60,lng:128.02};
export function random(state) {
  return () => ((state = (Math.imul(state, 1664525)+1013904223)>>>0) / 4294967296);
}
export function sampleRoutes(seed) {
  assert(Number.isSafeInteger(seed));
  const starts = new Map();
  for (const {a,b,walk} of streets().near(center,15000)) {
    if (!walk) continue;
    const p=between(a,b,.5), x=(p.lng-center.lng)*scaleX(center)/500, y=(p.lat-center.lat)*METRES/500;
    const cell=Math.round(x)+"/"+Math.round(y);
    const gap=Math.hypot(x-Math.round(x),y-Math.round(y));
    if (!(starts.get(cell)?.gap <= gap)) starts.set(cell,{p,gap});
  }
  const rand=random(seed);
  const routes=[];
  for (const {p} of [...starts.values()].map(s=>({...s,draw:rand()})).sort((a,b)=>a.draw-b.draw)) {
    const start={...p,source:"gps",accuracy:7,at:now};
    const r=plan(start,4,[],now).routes[0];
    if (r && r.length >= 250) routes.push(r);
    if (routes.length===80) break;
  }
  assert(routes.length>=30);
  return routes;
}
