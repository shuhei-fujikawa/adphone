import type { DeliveryState } from "../lib/bleProtocol";
import { accuracyOk, ageMs, distance, type Fix, type Point } from "./geo";

export type Internet = "up" | "down" | "unknown";
export type Connection = "disconnected" | "scanning" | "connecting" | "connected";
export type Peer = {
  addr: number; name?: string; known?: boolean; heard_sec?: number | null;
  seen_sec?: number | null; direct_sec?: number | null; t_ok?: number;
  announcement?: {seconds: number; hops: number};
};
export type Gateway = { addr: number; name?: string; routing?: string; group?: boolean;
  map_desk?: number; map_listen?: boolean; map_boot?: string;
  contact_stations?: number[]; node_pages?: number; mobile_routing?: string;
  area_hops?: number;
  extended_unicast?: boolean; return_receipts?: boolean; hop_limit?: number };
export type Transfer = { state: DeliveryState; updatedAt: number };
export type Action = "probe" | "share" | "message" | "report" | "station";
export type Receipt = {
  action: Action; session: number; key: string; at: number; gateway: number; to?: number;
};
export type Receiver = {
  connection: Connection;
  gateway: Gateway | null;
  clients: number | null; // META includes this phone. null until a notification arrives.
  nodes: Peer[];
  nodeTotal?: number;
  sampledAt: number;
  scanEmptyAt: number; // a completed native foreground scan, never a cancelled picker
};
export type Device = { id: string; name: string | null; rssi: number | null };
export type Radio = Receiver & {
  mapFrames?: string[];
  stationInbox?: import("./report").StationReport[];
  session: number;
  devices: Device[];
  fault: string;
  deliveries: Record<string, Transfer>;
  scan(): Promise<void>;
  connect(id: string): Promise<void>;
  disconnect(): Promise<void>;
  requestNodes(): Promise<void>;
  send(text: string, key: string, to?: number): Promise<string | null>;
  listen(handler: (body: string, source: number) => void): () => void;
};
export function network(connected?: boolean | null, reachable?: boolean | null): Internet {
  if (connected === false || reachable === false) return "down";
  return connected === true && reachable === true ? "up" : "unknown";
}
export function isAddr(n: unknown): n is number {
  return typeof n === "number" && Number.isInteger(n) && n >= 0 && n < 65535;
}

// Only a unicast probe explicitly submitted in this connection may confirm a reply.
// HELLO can replay all earlier STATUS frames, with no original timestamp.
export function currentAck(radio: Pick<Radio,"session" | "connection" | "gateway" | "deliveries">,
                           r: Receipt | null, now: number) {
  if (!r || r.action !== "probe" || !isAddr(r.to) || r.to === r.gateway || r.session !== radio.session ||
      radio.connection !== "connected" || r.gateway !== radio.gateway?.addr) return 0;
  const d = radio.deliveries[r.key];
  return d?.state === "delivered" && d.updatedAt >= r.at &&
    ageMs(r.at, now) <= 60_000 && ageMs(d.updatedAt, now) <= 60_000 ? d.updatedAt : 0;
}

export function peerSummary(r: Receiver, now: number) {
  const online = r.connection === "connected" && r.gateway != null && isAddr(r.gateway.addr);
  const elapsed = ageMs(r.sampledAt, now);
  const active: { addr: number; name: string; seconds: number; direct: boolean; known: boolean }[] = [];
  if (online && elapsed <= 45_000) {
    const seen = new Set<number>();
    for (const peer of r.nodes) {
      if (!peer || !isAddr(peer.addr) || peer.addr === r.gateway?.addr || seen.has(peer.addr)) continue;
      const age = (n?: number | null) => typeof n === "number" && Number.isFinite(n) && n >= 0
        ? n + elapsed / 1000 : Infinity;
      const sec = Math.min(age(peer.seen_sec ?? peer.heard_sec), age(peer.direct_sec));
      // The Pi can retain a distant node for 37+ minutes. Do not describe this as current.
      const limit = typeof peer.t_ok === "number" ? Math.min(120, peer.t_ok) : 120;
      if (!(sec <= limit)) continue;
      seen.add(peer.addr);
      active.push({
        addr: peer.addr, name: typeof peer.name === "string" ? peer.name.slice(0, 22) : "",
        seconds: Math.ceil(sec), direct: age(peer.direct_sec) <= limit,
        known: peer.known === true || (peer.known === undefined && peer.heard_sec != null),
      });
    }
  }
  active.sort((a, b) => Number(b.direct) - Number(a.direct) || a.seconds - b.seconds);
  const otherPhones = online && Number.isInteger(r.clients) && r.clients! >= 1 && r.clients! <= 255
    ? r.clients! - 1 : null;
  return { online, active, direct: active.filter(p => p.direct).length, otherPhones };
}

export type ProbeTarget = { addr: number; name: string; designated: boolean; active: boolean; direct: boolean };

/** 登録済みの指定局から受け取った局通知。現在の到達・開設や人の存在は推定しない。 */
export function recentStation(r: Receiver, now: number) {
  const pi = r.gateway, age = ageMs(r.sampledAt, now);
  if (r.connection !== "connected" || !pi || pi.routing !== "routed" || pi.node_pages !== 1 ||
      !r.sampledAt || age > 45_000 || !pi.contact_stations?.length) return null;
  for (const n of r.nodes) {
    const a = n?.announcement;
    if (!a || !isAddr(n.addr) || n.addr === pi.addr || !pi.contact_stations.includes(n.addr) ||
        !n.known || !Number.isInteger(a.seconds) || a.seconds < 0 ||
        !Number.isInteger(a.hops) || a.hops < 0 || a.hops > 2) continue;
    const seconds = a.seconds + Math.ceil(age / 1000);
    if (seconds <= 120) return {addr:n.addr, seconds, hops:a.hops};
  }
  return null;
}

/** 一覧の古さと電波の古さを分ける。事前登録だけでは開通済みにしない。 */
export function probeTargets(r: Receiver, now: number): ProbeTarget[] {
  if (r.connection !== "connected" || r.gateway?.routing !== "routed" || !isAddr(r.gateway.addr) ||
      !r.sampledAt || ageMs(r.sampledAt, now) > 45_000) return [];
  const recent = new Map(peerSummary(r, now).active.map((p, i) => [p.addr, { ...p, i }]));
  const fixed = r.gateway.contact_stations || [];
  const result = new Map<number, ProbeTarget>();
  for (const node of r.nodes) {
    if (!node || !isAddr(node.addr) || node.addr === r.gateway.addr || result.has(node.addr)) continue;
    const heard = recent.get(node.addr);
    if (!heard?.known && node.known !== true) continue;
    result.set(node.addr, { addr: node.addr, name: typeof node.name === "string" ? node.name.slice(0, 22) : "",
      designated: fixed.includes(node.addr), active: !!heard, direct: !!heard?.direct });
  }
  const order = (n: ProbeTarget) => n.designated ? fixed.indexOf(n.addr) : fixed.length + (recent.get(n.addr)?.i ?? 65536);
  return [...result.values()].sort((a,b) => order(a) - order(b) || a.addr - b.addr);
}

export function findTargets(targets: ProbeTarget[], text: string): ProbeTarget[] {
  const term = text.trim().replace(/^#/, "").toLowerCase();
  if (!term) return targets.filter(n => n.designated || n.active);
  return targets.filter(n => String(n.addr).startsWith(term) || n.name.toLowerCase().includes(term))
    .sort((a,b) => Number(String(b.addr) === term) - Number(String(a.addr) === term));
}

export type Contact = "internet" | "ack" | "heard" | "local" | "gap" | "netDown" | "unknown";
export const LABEL: Record<Contact, string> = {
  internet: "ネット接続を確認", ack: "相手局の応答あり", heard: "ほかの局を受信",
  local: "手元の局に接続", gap: "通信先が見つかりません", netDown: "ネット圏外", unknown: "通信状況を確認",
};
export const DETAILS: Record<Contact, string> = {
  internet: "インターネットへの接続あり。個別の通話や送達は未確認です。",
  ack: "直近1分に指定した局から受領確認が返りました。移動後の通信や相手の既読は未確認です。",
  heard: "アドフォンの電波を受信。送信先からの応答は未確認です。",
  local: "Bluetoothで接続中。ほかの局へ届くかは未確認です。",
  gap: "ネット圏外で、直近の検索でも局が見つかりません。避難を優先してください。",
  netDown: "インターネットに接続できません。アドフォンで連絡できるかは未確認です。",
  unknown: "接続先を確認しましょう。圏外でも保存済みの地図が使えます。",
};

export function contact(r: Receiver, internet: Internet, now: number, ackAt = 0): Contact {
  const peers = peerSummary(r, now);
  if (peers.online && ageMs(ackAt, now) <= 60_000) return "ack";
  if (internet === "up") return "internet";
  if (peers.online) return peers.active.length > 0 ? "heard" : "local";
  if (internet === "down" && r.connection === "disconnected" && ageMs(r.scanEmptyAt, now) <= 30_000) return "gap";
  if (internet === "down") return "netDown";
  return "unknown";
}

export type Evidence = Exclude<Contact, "unknown"> | "present" | "worked" | "tried";
export type Zone = Point & { cell: string; kind: Evidence; at: number; source: "mine" | "shared" | "drill" | "manual" };
export const CELL = 0.002; // ~200 m near Nago. Send cell indexes, never raw coordinates.
export const TTL = 10 * 60_000;
export const MAX_ZONES = 96;
export const EVIDENCE: Record<Evidence, string> = {
  internet: "ネット接続", ack: "相手局の応答", heard: "他局の電波", local: "手元の局に接続",
  gap: "ネット圏外・局未発見", netDown: "ネット圏外", present: "エリア共有",
  worked: "連絡できた", tried: "連絡できず",
};
export function cellFor(p: Point) {
  const x = Math.floor(p.lng / CELL);
  const y = Math.floor(p.lat / CELL);
  return { lng: (x + 0.5) * CELL, lat: (y + 0.5) * CELL, cell: x + "," + y };
}

export function observe(fix: Fix | null, kind: Contact, now: number, proofAt?: number): Zone | null {
  if (!accuracyOk(fix, now) || fix.source !== "gps" || ageMs(fix.at, now) > 20_000) return null;
  if (kind === "unknown") return null;
  // One reply is evidence at its original time only. Walking into a second cell
  // must not turn the last ACK (or a web reachability check) into a new observation.
  if (proofAt !== undefined && (ageMs(proofAt, now) > 5000 || fix.at > proofAt + 1500 ||
      Math.abs(proofAt - fix.at) > 20_000)) return null;
  return { ...cellFor(fix), at: proofAt ?? now, kind, source:"mine" };
}

// A coarse check-in is a single, explicit action. No stable sender ID or automatic re-broadcast.
export function encodeZone(fix: Fix | null, kind: Contact, now: number, nonce: string) {
  if (!accuracyOk(fix, now) || fix.source !== "gps" || ageMs(fix.at, now) > 20_000 ||
      !/^[a-f0-9]{8}$/.test(nonce)) return null;
  const status = kind === "internet" ? "I" : kind === "ack" ? "A" : "P";
  return ["ADZN", "1", Math.floor(now / 60_000), cellFor(fix).cell, status, nonce].join("|");
}
export function decodeZone(body: string, now: number): Zone | null {
  if (body.length > 60) return null;
  const match = /^ADZN\|1\|(\d{8})\|(-?\d{1,5}),(-?\d{1,5})\|([IAP])\|[a-f0-9]{8}$/.exec(body);
  if (!match) return null;
  const [, minute, x, y, status] = match;
  const at = Number(minute) * 60_000;
  const lng = (Number(x) + 0.5) * CELL;
  const lat = (Number(y) + 0.5) * CELL;
  if (ageMs(at, now) >= TTL || Math.abs(lat) >= 89 || Math.abs(lng) >= 180) return null;
  return { ...cellFor({ lat, lng }), at, kind: status === "I" ? "internet" : status === "A" ? "ack" : "present", source: "shared" };
}
export function recent(zones: Zone[], now: number) {
  return zones.filter(z => ageMs(z.at, now) < TTL).slice(0, MAX_ZONES);
}
export function record(zones: Zone[], next: Zone, now: number) {
  const items = recent(zones, now);
  if (ageMs(next.at, now) >= TTL) return items;
  const same = (z: Zone) => z.cell === next.cell && z.source === next.source;
  if (items.some(z => same(z) && z.at >= next.at)) return items;
  return [next, ...items.filter(z => !same(z))].sort((a, b) => b.at - a.at).slice(0, MAX_ZONES);
}
export function around(zones: Zone[], p: Point | null, now: number) {
  if (!p) return [];
  return latestByCell(zones.filter(z => (z.source === "shared" || z.source === "drill") &&
    z.kind !== "gap" && distance(z, p) <= 800), now);
}
export function latestByCell(zones: Zone[], now: number) {
  const byCell = new Map<string, Zone>();
  for (const z of recent(zones, now)) {
    const prev = byCell.get(z.cell);
    // A local Bluetooth association does not supersede a recent explicit user report.
    const stronger = (a: Zone, b: Zone) => a.source === "manual" && b.source === "mine" &&
      ["local", "heard", "netDown"].includes(b.kind) && ageMs(a.at, now) < 60_000;
    if (!prev || stronger(z, prev) || (!stronger(prev, z) && (prev.at < z.at ||
        (prev.at === z.at && z.source === "mine")))) byCell.set(z.cell, z);
  }
  return [...byCell.values()];
}
