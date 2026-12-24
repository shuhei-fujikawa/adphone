import { useCallback, useEffect, useRef, useState } from "react";
import { decodeChatMessage } from "../lib/chatPayload";
import { decodePayload } from "../lib/postPayload";
import { cellFor, contact, currentAck, decodeZone, encodeZone, observe, peerSummary, probeTargets, recent, record, TTL,
  type Action, type Internet, type Radio, type Receipt, type Zone } from "./contact";
import { accuracyOk, ageMs, valid, type Fix } from "./geo";
import type { Block } from "./route";
import { encodeReport, MESSAGES } from "./report";
import { captureStation, decodeStation, encodeStation, recentStations, recordStation, sameObservation,
  STATION_PREFIX, STATION_TTL, STATION_FIX_AGE, stillInArea, type StationDraft, type StationRecord } from "./station";

export type PlatformFeed = {
  foreground: boolean;
  internet: Internet;
  radio: Radio;
  blocks: Block[];
  watch(receive: (fix: Fix) => void, fail: (reason: string) => void): Promise<() => void>;
  openChat?: () => void;
  openStudy?: () => void;
  back?: () => void;
  cache?: "file" | "saving" | "ready" | "unavailable";
  checkWeb?(): Promise<boolean>;
  checkedAt?: number;
};
export type { Action } from "./contact";
export type QuickMessage = { text: string; at: number };
export { MESSAGES };
export const token = () => Math.floor(Math.random() * 0x100000000).toString(16).padStart(8, "0");

// Survive re-opening the map in this session. Retain only random nonces, never cell codes or locations.
const sent = new Map<string, number>();
function remember(id: string, at: number) {
  for (const [nonce, t] of sent) if (ageMs(t, at) >= TTL) sent.delete(nonce);
  if (sent.size >= 96) sent.delete(sent.keys().next().value!);
  sent.set(id, at);
}
function isMine(text: string, at: number) {
  const parts = text.split("|");
  const nonce = parts[0] === "ADZN" ? parts[5] : parts[2];
  return ageMs(sent.get(nonce) ?? 0, at) < TTL;
}

export function useField(feed: PlatformFeed, enabled: boolean, now: number) {
  const { foreground, radio, watch, internet } = feed;
  const active = enabled && foreground;
  const [fix, setFix] = useState<Fix | null>(null);
  const [locating, locate] = useState(false);
  const [problem, setProblem] = useState("");
  const [zones, updateZones] = useState<Zone[]>([]);
  const [stations, updateStations] = useState<StationRecord[]>([]);
  const [gpsRun, refresh] = useState(0);
  const [watching, setWatching] = useState<{ session: number; addr?: number; since: number } | null>(null);
  const [reports, setReports] = useState<Block[]>([]);
  const [chats, setChats] = useState<QuickMessage[]>([]);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [probe, setProbe] = useState<Receipt | null>(null);
  const [probeArea, setProbeArea] = useState<{ key: string; observation: StationDraft | null } | null>(null);
  const [error, setError] = useState("");
  const [last, setLast] = useState(0);
  const [lastShare, setLastShare] = useState(0);
  const [lastStation, setLastStation] = useState(0);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const ack = currentAck(radio, probe, now);
  const condition = contact(radio, internet, now, ack);
  const peers = peerSummary(radio, now);
  const ready = accuracyOk(fix, now);
  const sendWait = Math.max(0, Math.ceil((last + 15_000 - now) / 1000));
  const shareWait = Math.max(0, Math.ceil((lastShare + 120_000 - now) / 1000));
  const stationWait = Math.max(sendWait, Math.ceil((lastStation + 120_000 - now) / 1000));
  const addr = radio.gateway?.addr;
  const { listen, requestNodes, session, connection } = radio;
  // Bind a probe to at most one observation, even if GPS crosses a cell
  // boundary while the status is displayed. Never move the ACK with the phone.
  useEffect(() => {
    if (probeArea?.observation && (!active || !locating || !ack ||
        ageMs(probeArea.observation.at, now) > STATION_FIX_AGE)) {
      setProbeArea({key: probeArea.key, observation: null});
      return;
    }
    if (!ack || !probe || probeArea?.key === probe.key || ageMs(ack, now) > STATION_FIX_AGE) return;
    const matched = active && locating && watching?.session === session && watching.addr === addr
      ? captureStation(radio, fix, watching.since, now, ack) : null;
    // GPS and BLE callbacks may arrive together. Only a fix taken at or
    // before the ACK is eligible, even if React processes that fix later.
    if (matched?.ack) setProbeArea({ key: probe.key, observation: matched });
  }, [ack, probe, probeArea, active, locating, watching, session, addr, radio, fix, now]);
  const stationAt = (time: number) => {
    if (!active || !locating || watching?.session !== session || watching.addr !== addr) return null;
    const current = captureStation(radio, fix, watching.since, time);
    const previous = probeArea?.observation;
    return previous && previous.at >= Math.floor(watching.since / 1000) * 1000 &&
      probeArea.key === probe?.key && currentAck(radio, probe, time) &&
      stillInArea(previous, current, time) ? previous : current;
  };
  const stationDraft = stationAt(now);

  const clear = useCallback(() => {
    locate(false);
    setFix(null);
    updateZones([]);
    updateStations([]);
    setWatching(null);
    setChats([]);
    setReports([]);
    setProblem("");
    setReceipt(null);
    setProbe(null);
    setProbeArea(null);
    setError("");
  }, []);
  useEffect(() => { if (!enabled) clear(); }, [enabled, clear]);
  useEffect(() => {
    if (!active || !locating) { setWatching(null); return; }
    // Restart on BLE handover and foreground return. Never associate a fix
    // collected before this connection with the new Pi.
    const since = Date.now();
    setWatching({session, addr, since});
    setFix(null);
    let closed = false;
    let stop: (() => void) | undefined;
    const fail = (reason: string) => {
      if (closed) return;
      setFix(null);
      setProblem(reason);
      locate(false);
    };
    const timeout = setTimeout(() => fail("測位できません。移動せずに地図で出発点を指定できます。"), 25_000);
    watch(p => {
      if (closed || !valid(p) || p.source !== "gps" || !Number.isFinite(p.at)) return;
      clearTimeout(timeout);
      setProblem("");
      setFix(p);
    }, fail).then(unsubscribe => {
      if (closed) unsubscribe();
      else stop = unsubscribe;
    }).catch(() => fail("GPSを使用できません。権限を確認するか地図で指定してください。"));
    return () => { closed = true; clearTimeout(timeout); stop?.(); };
  }, [active, locating, watch, gpsRun, session, addr]);

  useEffect(() => {
    if (!active) return;
    const off = listen((text, source) => {
      const at = Date.now();
      if (text.length > 512 || isMine(text, at)) return;
      if (text.startsWith(STATION_PREFIX)) {
        const observation = decodeStation(text, at, "mesh", source);
        if (observation && observation.station !== addr) updateStations(prev => recordStation(prev, observation, at));
        return;
      }
      const zone = decodeZone(text, at);
      if (zone) updateZones(prev => record(prev, zone, at));
      if (text.startsWith("ADPH|") && text.length <= 512) {
        const p = decodePayload(text);
        if (p && p.lat != null && p.lon != null && valid({lat:p.lat,lng:p.lon}) &&
            ageMs(p.timestamp * 1000, at) < 6 * 3600_000) {
          const mark = { lat:p.lat, lng:p.lon, label:"被害報告（未確認）", radius:60 };
          setReports(prev => prev.length >= 129 || prev.some(b => b.lat === mark.lat && b.lng === mark.lng) ?
            prev : [...prev, mark]);
        }
      }
      if (!text.startsWith("ADCH|") || text.length > 512) return;
      const chat = decodeChatMessage(text);
      if (!chat || !chat.text.trim() || ageMs(chat.timestamp * 1000, at) >= TTL) return;
      setChats(prev => [{ text: chat.text.slice(0, 120), at: chat.timestamp * 1000 },
        ...prev.filter(item => item.at !== chat.timestamp * 1000 || item.text !== chat.text)].slice(0, 8));
    });
    return off;
  }, [active, listen, addr]);
  useEffect(() => {
    if (!active || connection !== "connected") return;
    const update = () => { requestNodes().catch(() => setError("局の情報を取得できません。")); };
    update();
    const timer = setInterval(update, 20_000);
    return () => clearInterval(timer);
  }, [active, connection, requestNodes, session]);

  const proof = condition === "ack" ? ack : condition === "internet" ? feed.checkedAt :
    condition === "gap" ? radio.scanEmptyAt : undefined;
  useEffect(() => {
    if (!active) return;
    const next = observe(fix, condition, now, proof);
    updateZones(prev => {
      if (next && !prev.some(z => z.source === "mine" &&
          ((proof !== undefined && z.at === proof && z.kind === next.kind) ||
          (z.cell === next.cell && z.kind === next.kind && ageMs(z.at, now) < 10_000)))) return record(prev, next, now);
      return prev.some(z => ageMs(z.at, now) >= TTL) ? recent(prev, now) : prev;
    });
    setChats(prev => prev.some(c => ageMs(c.at, now) >= TTL) ? prev.filter(c => ageMs(c.at, now) < TTL) : prev);
    updateStations(prev => prev.some(s => ageMs(s.at, now) >= STATION_TTL)
      ? recentStations(prev, now) : prev);
  }, [active, condition, proof, now, fix]);

  function makeCode(nonce: string, at: number) {
    if (!active || !fix) return null;
    const measured = contact(radio, internet, at, currentAck(radio, probe, at));
    const verifiedHere = zones.some(z => z.source === "mine" && z.cell === cellFor(fix).cell &&
      z.kind === measured && ageMs(z.at, at) < 60_000 && (proof === undefined || proof === z.at));
    return encodeZone(fix, verifiedHere ? measured : "unknown", at, nonce);
  }

  function note(positive: boolean) {
    const at = Date.now();
    if (!active || !fix || fix.source !== "gps" || !accuracyOk(fix,at) || ageMs(fix.at,at) > 20_000) return;
    const next: Zone = { ...cellFor(fix), kind:positive ? "worked":"tried", at, source:"manual" };
    updateZones(prev => record(prev, next, at));
  }
  function issue() {
    const nonce = token(), at = Date.now();
    const code = makeCode(nonce,at);
    if (code) remember(nonce, at);
    return code;
  }
  function accept(text: string) {
    const at = Date.now(), code = text.trim();
    const zone = decodeZone(code, at);
    if (!active || !zone || isMine(code, at)) return false;
    updateZones(prev => record(prev, zone, at));
    return true;
  }

  function stationPayload(draft: StationDraft, nonce: string, at: number) {
    return sameObservation(draft, stationAt(at), at) ? encodeStation(draft, nonce, at) : null;
  }
  function issueStation(draft: StationDraft) {
    const at = Date.now(), nonce = token();
    const code = stationPayload(draft, nonce, at);
    if (code) remember(nonce, at);
    return code;
  }
  function acceptStation(text: string) {
    const at = Date.now(), code = text.trim();
    const s = decodeStation(code, at, "code");
    if (!active || !s || isMine(code, at) || s.station === addr) return false;
    updateStations(prev => recordStation(prev, s, at));
    return true;
  }
  async function send(action: Action, value?: number | string, station?: number, draft?: StationDraft) {
    const at = Date.now();
    const gate = radio.gateway;
    if (pending.current || !active || !gate || !peerSummary(radio, at).online ||
        at - last < 15_000 || (action === "share" && at - lastShare < 120_000) ||
        (action === "station" && at - lastStation < 120_000)) return;
    const nonce = token();
    const individual = action === "probe" || action === "report";
    const to = action === "probe" && typeof value === "number" ? value : action === "report" ? station : undefined;
    if (individual && (gate.routing !== "routed" || to === undefined ||
        !probeTargets(radio, at).some(p => p.addr === to))) {
      setError("宛先の局情報を更新してください。");
      return;
    }
    if (!individual && gate.group !== true) { setError("グループ通信の設定を確認してください。"); return; }
    if ((action === "message" || action === "report") && !MESSAGES.includes(String(value))) return;
    const text = action === "probe" ? "ADCK|1|" + nonce :
      action === "station" ? (draft ? stationPayload(draft, nonce, at) : null) :
      action === "report" ? (to === undefined ? null : encodeReport(gate.addr, to, nonce, at, String(value))) :
      action === "message" ? ["ADCH", "v1", nonce, "近くの端末", "", Math.floor(at / 1000), value].join("|") :
      makeCode(nonce, at);
    if (!text) { setError(individual ? "宛先と報告内容を確認してください。" : "位置が古いか精度が足りません。GPSを更新してください。"); return; }
    const request = { action, session, at, key: "map-" + at + "-" + nonce, gateway: gate.addr, to };
    setError("");
    pending.current = true;
    setBusy(true);
    remember(nonce, at);
    setReceipt(request);
    if (action === "probe") { setProbeArea(null); setProbe(request); }
    setLast(at);
    if (action === "share") setLastShare(at);
    if (action === "station") setLastStation(at);
    try {
      const result = await radio.send(text, request.key, to);
      if (!result) setError("接続が切れました。送信結果は未確認です。");
    } catch {
      setError("送信結果を確認できませんでした。");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return {
    active, fix, locating, problem, condition, peers, zones: recent(zones, now), chats, reports,
    inbox: active && connection === "connected" ? (radio.stationInbox ?? []).filter(row =>
      row.dest === radio.gateway?.addr && ageMs(row.at, now) < TTL) : [],
    ack, probe, receipt, error, busy, sendWait, shareWait, radio, send, clear, note, issue, accept,
    stations: recentStations(stations, now).filter(s => !s.conflict && s.station !== addr),
    stationDraft, stationWait, issueStation, acceptStation,
    refreshGps() { setWatching(null); setFix(null); setProblem(""); refresh(n => n + 1); },
    shareable: ready && fix?.source === "gps" && ageMs(fix.at, now) <= 20_000,
    gps() { setProblem(""); setFix(null); locate(!locating); },
    manual(p: Fix) { locate(false); setProblem(""); setFix(p); },
  };
}
export type Field = ReturnType<typeof useField>;
