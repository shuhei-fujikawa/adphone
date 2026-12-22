/** BLE v2 局一覧。全スマホに通知されるため、ページは要求・接続ごとに分離する。 */
import { BROADCAST, Kind, utf8Decode, type Frame } from "./bleProtocol";
import { isAddr } from "../recovery/contact";

export type MeshNode = {
  addr: number;
  name: string;
  role: string | null;
  hops: number | null;
  heard_sec: number | null;
  seen_sec?: number | null;
  direct_sec?: number | null;
  t_ok?: number;
  known?: boolean;
  announcement?: {seconds: number; hops: number};
};

const PAGE_SIZE = 40, MAX_ROWS = 1024, WINDOW_MS = 25_000;

export function stationIds(raw: unknown, own: number): number[] {
  if (!Array.isArray(raw) || raw.length > 16) return [];
  return [...new Set(raw.filter((a): a is number => isAddr(a) && a !== own))];
}

function row(raw: unknown, own: number): MeshNode | null {
  if (!Array.isArray(raw) || raw.length !== 9) return null;
  const [addr, name, role, hops, heard_sec, seen_sec, direct_sec, t_ok, known] = raw;
  const seconds = (n: unknown) => n === null || (Number.isSafeInteger(n) && (n as number) >= 0);
  if (!isAddr(addr) || addr === own || typeof name !== "string" || name.length > 32 ||
      !(role === null || (typeof role === "string" && role.length <= 32)) ||
      ![hops, heard_sec, seen_sec, direct_sec].every(seconds) ||
      !Number.isSafeInteger(t_ok) || t_ok < 0 || typeof known !== "boolean") return null;
  return { addr, name, role, hops, heard_sec, seen_sec, direct_sec, t_ok, known };
}

type Snapshot = { nodes: MeshNode[]; at: number; total: number };
type Pending = { msgId: number; at: number; own?: number; next: number; total?: number; batch?: number; nodes: Map<number, MeshNode> };

export class NodeDirectory {
  private pending?: Pending;
  constructor(private sequence = Math.floor(Math.random() * 0xffff_ffff)) {}

  reset() { this.pending = undefined; }

  request(own?: number, now = Date.now()): Frame | null {
    // 初回はINFOより先に要求することがある。旧Piはpayloadを無視し従来の配列を返す。
    const last = this.pending;
    if (last && now >= last.at && now - last.at < WINDOW_MS) return null;
    this.sequence = (this.sequence + 1) >>> 0 || 1;
    this.pending = { msgId: this.sequence, at: now, own, next: 0, nodes: new Map() };
    return { kind: Kind.NODES_REQ, msgId: this.sequence, src: 0, dest: BROADCAST, payload: Uint8Array.of(1) };
  }

  consume(f: Frame, own?: number, pages = false, now = Date.now()): Snapshot | null {
    const p = this.pending;
    if (!p || !isAddr(f.src) || (own !== undefined && f.src !== own) || (p.own !== undefined && f.src !== p.own)) return null;
    if (now < p.at || now - p.at > WINDOW_MS) { this.reset(); return null; }
    if (f.kind === Kind.NODES && !pages && !p.next) {
      // 同じPiの旧版が他の端末にも返す一覧。単一のフレームだけを採用。
      try {
        const list = JSON.parse(utf8Decode(f.payload));
        if (!Array.isArray(list) || list.length > MAX_ROWS) return null;
        const nodes: MeshNode[] = [];
        const seen = new Set<number>();
        for (const n of list) {
          if (!n || !isAddr(n.addr) || n.addr === f.src || seen.has(n.addr) ||
              (n.name != null && (typeof n.name !== "string" || n.name.length > 64)) ||
              (n.role != null && (typeof n.role !== "string" || n.role.length > 32)) ||
              (n.known !== undefined && typeof n.known !== "boolean") ||
              [n.hops, n.heard_sec, n.seen_sec, n.direct_sec, n.t_ok].some(
                v => v != null && (!Number.isSafeInteger(v) || v < 0))) return null;
          seen.add(n.addr);
          // 旧形式に拡張の指定局情報はない。
          delete n.announcement;
          nodes.push(n);
        }
        this.reset();
        return { nodes, at: p.at, total: nodes.length };
      } catch { return null; }
    }
    if (f.kind !== Kind.NODE_PAGE || !f.msgId ||
        (p.batch !== undefined && f.msgId !== p.batch)) return null;
    const reject = () => { this.reset(); return null; };
    try {
      const data = JSON.parse(utf8Decode(f.payload));
      const { i, total, rows, ids } = data;
      if (f.msgId !== p.msgId && (!Array.isArray(ids) || !ids.includes(p.msgId))) return null;
      if (ids !== undefined && (!Array.isArray(ids) || ids.length > 32 || ids[0] !== f.msgId ||
          new Set(ids).size !== ids.length || !ids.every(id => Number.isInteger(id) && id > 0 && id <= 0xffff_ffff)))
        return reject();
      p.batch = f.msgId;
      const count = Math.min(total, MAX_ROWS);
      const expected = Math.max(1, Math.ceil(count / PAGE_SIZE));
      if (data.v !== 1 || !Number.isInteger(total) || total < 0 || total > 65535 ||
          (p.total !== undefined && total !== p.total) || data.pages !== expected ||
          i !== p.next || !Array.isArray(rows) || rows.length !== Math.min(PAGE_SIZE, count - i * PAGE_SIZE))
        return reject();
      p.total = total;
      p.own = f.src;
      for (const value of rows) {
        const node = row(value, f.src);
        if (!node || p.nodes.has(node.addr)) return reject();
        p.nodes.set(node.addr, node);
      }
      if (i === 0 && Array.isArray(data.signal) && data.signal.length === 3) {
        const [a, seconds, hops] = data.signal;
        const entry = p.nodes.get(a);
        if (entry?.known && Number.isInteger(seconds) && seconds >= 0 && seconds <= 120 &&
            Number.isInteger(hops) && hops >= 0 && hops <= 2)
          entry.announcement = {seconds, hops};
      }
      if (++p.next !== expected) return null;
      this.reset();
      // 古い局一覧を再び最新として見せない。受信開始よりも早い要求時刻を採用する。
      return { nodes: [...p.nodes.values()], at: p.at, total };
    } catch { return f.msgId === p.msgId || f.msgId === p.batch ? reject() : null; }
  }
}
