/** Read-only v2 diagnostics. Do not retain coordinates or infer user location. */
import { BROADCAST, Kind, utf8Decode, type Frame } from "./bleProtocol";

type Device = { addr: number; routing?: string; gnss?: number; airtime?: number };
type Fix = {
  source: "live" | "saved" | "none";
  ageSec: number | null;
  accuracyM: number | null;
  satellites: number | null;
  at: number;
};
type Usage = { used: number; budget: number; at: number };
export type StationHealth = { fix?: Fix; usage?: Usage };

function supported(pi?: Device | null): pi is Device {
  return !!pi && Number.isInteger(pi.addr) && pi.addr >= 0 && pi.addr < BROADCAST &&
    pi.routing !== "map" && (pi.gnss === 1 || pi.airtime === 1);
}

export function stationRequests(pi?: Device | null): Frame[] {
  if (!supported(pi)) return [];
  const kinds: number[] = [];
  if (pi.gnss === 1) kinds.push(Kind.GNSS_REQ);
  if (pi.airtime === 1) kinds.push(Kind.AIRTIME_REQ);
  // These requests terminate at the paired Pi. No chat or LPWA data frame.
  return kinds.map(kind => ({ kind, msgId: 0, src: 0, dest: pi.addr, payload: new Uint8Array(0) }));
}

function readFix(bytes: Uint8Array, at: number): Fix | null {
  if (bytes.length !== 15 || bytes[14] !== 0) return null;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const kind = bytes[0], lat = view.getInt32(1), lon = view.getInt32(5);
  const accuracy = view.getUint16(9), sats = bytes[11], age = view.getUint16(12);
  if (kind === 0) {
    if (lat !== 0x7fffffff || lon !== 0x7fffffff) return null;
    return { source: "none", accuracyM: null, satellites: null, ageSec: null, at };
  }
  if ((kind !== 1 && kind !== 2) || Math.abs(lat) > 900000000 || Math.abs(lon) > 1800000000)
    return null;
  return {
    source: kind === 1 ? "live" : "saved",
    accuracyM: accuracy === 65535 ? null : accuracy,
    satellites: sats === 255 ? null : sats,
    ageSec: age === 65535 ? null : age,
    at,
  };
}

function readUsage(bytes: Uint8Array, at: number): Usage | null {
  if (bytes.length === 0 || bytes.length > 4096) return null;
  try {
    const report = JSON.parse(utf8Decode(bytes));
    if (report?.window !== 3600 || report?.provisional !== true) return null;
    const { used, budget } = report;
    if (![used,budget].every(x => typeof x === "number" && Number.isFinite(x) && x >= 0 && x <= 3600))
      return null;
    return { used, budget, at };
  } catch {
    return null;
  }
}

export function stationUpdate(pi: Device | null, frame: Frame, at = Date.now()): StationHealth | null {
  if (!supported(pi) || pi.addr !== frame.src || frame.dest !== BROADCAST || frame.msgId !== 0 ||
      !Number.isFinite(at)) return null;
  if (pi.gnss === 1 && frame.kind === Kind.GNSS) {
    const fix = readFix(frame.payload, at);
    return fix ? { fix } : null;
  }
  if (pi.airtime === 1 && frame.kind === Kind.AIRTIME) {
    const usage = readUsage(frame.payload, at);
    return usage ? { usage } : null;
  }
  return null;
}

export function describeStation(data: StationHealth, now: number): string[] {
  const { fix, usage } = data;
  const rows: string[] = [];
  if (fix) {
    const seconds = Math.ceil((now-fix.at)/1000);
    if (now < fix.at || seconds > 60) rows.push("局の測位状態を再取得してください");
    else if (fix.source === "none") rows.push("局は測位できていません");
    else if (fix.source === "saved") rows.push("保存済みの設置位置のみ。現在の局の位置は不明です");
    else if (fix.ageSec == null || fix.ageSec+seconds > 30) rows.push("直近30秒の測位を確認できません");
    else {
      rows.push("局の測位は約" + (fix.ageSec+seconds) + "秒前");
      if (fix.satellites != null) rows.push("受信衛星 " + fix.satellites + " 機");
      if (fix.accuracyM != null) rows.push("推定精度 " + fix.accuracyM + " m");
    }
  }
  if (usage) {
    if (now < usage.at || now-usage.at > 60000) rows.push("送信時間を再取得してください");
    else rows.push("直近1時間の推定送信時間 " + usage.used.toFixed(2) + " 秒" +
      (usage.budget > 0 ? "（仮の上限 " + usage.budget + " 秒）" : "（上限未設定）"));
  }
  return rows;
}
