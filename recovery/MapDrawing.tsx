import React, { memo, useMemo } from "react";
import { Circle, G, Line, Path, Rect, Text as SvgText } from "react-native-svg";
import background from "../assets/recovery/background.json";
import { CELL, type Evidence, type Zone } from "./contact";
import { METRES, scaleX, type Point } from "./geo";
import { streets } from "./roads";
import type {Atlas} from "./localAtlas";
import type { Block } from "./route";
import { STATION_CELL } from "./station";
import type { StationHint } from "./stationRoute";
import {ISSUES,mapKey,type Incident} from "./incident";
import { C } from "./ui";

export type Frame = { origin: Point; width: number; height: number; ppm: number };
export function viewport({ origin, width, height, ppm }: Frame) {
  const mx = scaleX(origin) * ppm;
  const my = METRES * ppm;
  return {
    x: (lng: number) => Math.round(width / 2 + (lng - origin.lng) * mx),
    y: (lat: number) => Math.round(height / 2 - (lat - origin.lat) * my),
    toPoint: (x: number, y: number) => ({ lng: origin.lng + (x - width / 2) / mx, lat: origin.lat - (y - height / 2) / my }),
    w: CELL * mx, h: CELL * my,
  };
}
type Boxed = { rings: number[][][]; west: number; east: number; north: number; south: number };
function box(rings: number[][][]): Boxed {
  let west = 180, east = -180, north = -90, south = 90;
  for (const ring of rings) for (const [lng, lat] of ring) {
    west = Math.min(west, lng); south = Math.min(south, lat);
    east = Math.max(east, lng); north = Math.max(north, lat);
  }
  return { west, east, north, south, rings };
}
const water = background.water.map(box);
const rail = background.rail.map(line => box([line]));
const rivers = background.stream.map(line => box([line]));
function drawing(frame: Frame, atlas?:Atlas|null) {
  const { width, height, origin, ppm } = frame;
  const { x, y } = viewport(frame);
  function lines(items: Boxed[], closed: boolean) {
    let d = "";
    for (const b of items) {
      if (x(b.west) > width || x(b.east) < 0 || y(b.north) > height || y(b.south) < 0) continue;
      for (const line of b.rings) {
        d += "M" + line.map(p => x(p[0]) + "," + y(p[1])).join("L") + (closed ? "Z" : "");
      }
    }
    return d;
  }
  const roads = (atlas?.roads??streets()).near(origin, width / (2 * ppm) + 10, height / (2 * ppm) + 10);
  const labels: { x: number; y: number; name: string }[] = [];
  const placed = new Set<string>();
  function nameAt(name: string, left: number, top: number) {
    if (!name || placed.has(name) || name.length > 13 || /^\d+$/.test(name)) return;
    const x0 = Math.round(left), y0 = Math.round(top);
    if (x0 < name.length * 6 + 6 || x0 > width - name.length * 6 - 10 || y0 < 25 || y0 > height - 24) return;
    if (labels.some(l => Math.abs(l.x - x0) < (name.length + l.name.length) * 7 + 18 && Math.abs(l.y - y0) < 42)) return;
    placed.add(name); labels.push({ x: x0, y: y0, name });
  }
  if(!atlas)for (const p of background.labels) nameAt(p.name, x(p.lng), y(p.lat));
  const paths = ["", "", "", ""];
  for (const { a, b, road, width: weight } of roads) {
    const x1 = x(a.lng), y1 = y(a.lat), x2 = x(b.lng), y2 = y(b.lat);
    if (x1 === x2 && y1 === y2) continue;
    if (weight === 1 && ppm < 0.23) continue;
    paths[weight] += "M" + x1 + "," + y1 + "L" + x2 + "," + y2;
    if (weight >= 2 && ppm >= 0.26) nameAt(road, (x1+x2)/2, (y1+y2)/2);
  }
  return { paths, labels, lake: lines(water, true), river: lines(rivers, false), railway: lines(rail, false), streets: roads.length };
}

export const StreetLayer = memo(function StreetLayer({ frame,atlas }: { frame: Frame;atlas?:Atlas|null }) {
  const data = useMemo(() => drawing(frame,atlas), [frame,atlas]);
  const widths = [0, 2.2, 4.8, 8.4].map(n => Math.max(1, n * Math.min(2.4, Math.max(0.46, frame.ppm * 1.25))));
  return <G>
    <Rect width={frame.width} height={frame.height} fill="#E6ECE9" />
    {!!data.lake && <Path d={data.lake} fill="#AEDCE9" stroke="#9BCDDC" strokeWidth={1} fillRule="evenodd" />}
    {!!data.river && <Path d={data.river} stroke="#92CCD9" strokeWidth={3.8} fill="none" />}
    {!!data.railway && <Path d={data.railway} stroke="#9DAAAA" strokeWidth={2.7} fill="none" strokeDasharray="7 4" />}
    {[1, 2, 3].map(i => data.paths[i] && <Path key={"border"+i} d={data.paths[i]} stroke="#D2DEDC"
      strokeWidth={widths[i] + 1.8} strokeLinecap="round" fill="none" />)}
    {[1, 2, 3].map(i => data.paths[i] && <Path key={i} d={data.paths[i]} stroke={i === 3 ? "#FFF5CF" : "#FFF"}
      strokeWidth={widths[i]} strokeLinecap="round" fill="none" />)}
    {data.labels.map(l => <G key={l.name}>
      <SvgText x={l.x} y={l.y} fontWeight="bold" fontSize={12} fill="#fff" stroke="#fff" strokeWidth={3} textAnchor="middle">{l.name}</SvgText>
      <SvgText x={l.x} y={l.y} fontWeight="bold" fontSize={12} fill="#49616B" textAnchor="middle">{l.name}</SvgText>
    </G>)}
    {!data.streets && <SvgText x={frame.width/2} y={frame.height/2 - 36} fontSize={14} fontWeight="bold"
      textAnchor="middle" fill={C.muted}>道路データの範囲外</SvgText>}
  </G>;
});

export const ZONE_STYLES: Record<Evidence, { bg: string; edge: string; label: string }> = {
  gap: { bg: "#FF956C", edge: "#AF3B1E", label: "途絶" },
  netDown: { bg: "#FFB865", edge: "#924800", label: "圏外" },
  internet: { bg: "#40CEA2", edge: C.teal, label: "ネット" },
  ack: { bg: "#40CEA2", edge: C.teal, label: "応答" },
  heard: { bg: "#7CBBFF", edge: "#264E8A", label: "受信" },
  local: { bg: "#7CBBFF", edge: "#264E8A", label: "接続" },
  present: { bg: "#B0A4F5", edge: "#5942A6", label: "共有" },
  worked: { bg: "#40CEA2", edge: C.teal, label: "成功" },
  tried: { bg: "#FFB865", edge: "#924800", label: "未達" },
};
export function ZoneLayer({ zones, frame }: { zones: Zone[]; frame: Frame }) {
  const { x, y, w, h } = viewport(frame);
  return <G>{zones.map(z => {
    const l = Math.round(x(z.lng) - w/2), t = Math.round(y(z.lat) - h/2);
    if (l > frame.width || t > frame.height || l+w < 0 || t+h < 0) return null;
    const { bg, edge, label } = ZONE_STYLES[z.kind];
    const gap = z.kind === "gap" || z.kind === "netDown" || z.kind === "tried";
    const size = w > 94 ? 12 : 10;
    const width = size*label.length + 16;
    // A route can enter only the bottom of a cell. Keep its label visible,
    // clear of the map buttons, when the upper edge is outside the viewport.
    const tag = t < 0 && l > 54 && l + width + 10 < frame.width - 102 ? 9 : t + 8;
    return <G key={z.cell}>
      <Rect x={l+2} y={t+2} width={w-4} height={h-4} rx={Math.min(12, w/8)}
        fill={bg} fillOpacity={0.28} stroke={edge} strokeOpacity={0.78}
        strokeWidth={1.6} strokeDasharray={gap ? "5 4" : undefined} />
      {gap && w > 44 && Array.from({ length: Math.min(44, Math.round(w / 15)) }, (_, i) => {
        const pos = (i+1) / (Math.min(44, Math.round(w/15)) + 1);
        return <G key={i}>
          <Line x1={l+6} y1={t+6+pos*(h-12)} x2={l+6+pos*(w-12)} y2={t+6} stroke={edge} strokeOpacity={0.13} />
          <Line x1={l+6+pos*(w-12)} y1={t+h-6} x2={l+w-6} y2={t+6+pos*(h-12)} stroke={edge} strokeOpacity={0.13} />
        </G>;
      })}
      {w > width+14 && tag >= 0 && tag + size + 12 < t+h && <G>
        <Rect x={l+7} y={tag} rx={6} width={width} height={size+10} fill={edge} />
        <SvgText x={l+7+width/2} y={tag+size+3} textAnchor="middle" fill="#fff" fontWeight="bold" fontSize={size}>{label}</SvgText>
      </G>}
    </G>;
  })}</G>;
}

export function StationLayer({ frame, hint }: { frame: Frame; hint: StationHint }) {
  const { x, y, w, h } = viewport(frame);
  const a = hint.station;
  const wide = w * STATION_CELL / CELL, high = h * STATION_CELL / CELL;
  const left = x(a.lng) - wide/2, top = y(a.lat) - high/2;
  const line = "M" + hint.points.map(p => x(p.lng) + "," + y(p.lat)).join("L");
  const color = "#7C408B";
  return <G>
    <Rect x={left} y={top} width={wide} height={high} fill="#BC8ADC" fillOpacity={0.12}
      stroke={color} strokeWidth={2} strokeDasharray="5 4" />
    <Path d={line} fill="none" stroke={color} strokeWidth={16} strokeLinejoin="round" strokeLinecap="round" />
    {wide >= 35 && <G>
      <Rect x={left} y={top} width={34} height={21} fill={color} rx={4}/>
      <SvgText x={left+17} y={top+15} textAnchor="middle" fill="#fff" fontWeight="bold" fontSize={12}>局</SvgText>
    </G>}
  </G>;
}

export function IncidentLayer({frame,incidents}:{frame:Frame;incidents:Incident[]}) {
  const {x,y}=viewport(frame);
  return <G>{[...incidents].reverse().map(p=>{
    const cx=x(p.lng), cy=y(p.lat), issue=ISSUES[p.kind-1];
    if(cx< -20||cx>frame.width+20||cy< -10||cy>frame.height+40)return null;
    return <G key={mapKey(p)}>
      <Path d={"M"+cx+","+cy+"l-8 -15h16Z"} fill={issue.color} stroke="#fff" strokeWidth={2}/>
      <Circle cx={cx} cy={cy-22} r={13} stroke="#fff" strokeWidth={2.5} fill={issue.color}/>
      <SvgText x={cx} y={cy-17} textAnchor="middle" fontWeight="bold" fontSize={14} fill="#fff">{issue.short}</SvgText>
    </G>;
  })}</G>;
}

export function DangerLayer({ blocks, frame }: { blocks: Block[]; frame: Frame }) {
  const { x, y } = viewport(frame);
  return <G>{blocks.map((p, i) => {
    const a = x(p.lng), b = y(p.lat), r = Math.max(12, frame.ppm*p.radius);
    if (a+r < 0 || b+r < 0 || a-r > frame.width || b-r > frame.height) return null;
    return <G key={i}>
      <Circle cx={a} cy={b} r={r} fill="#FF9886" fillOpacity={0.43} stroke="#AB211B" strokeDasharray="5 3" strokeWidth={2} />
      <Circle cx={a} cy={b} r={11} fill="#AC241C" stroke="#fff" strokeWidth={2} />
      <Line x1={a-5} y1={b} x2={a+5} y2={b} stroke="#fff" strokeWidth={3} />
    </G>;
  })}</G>;
}
