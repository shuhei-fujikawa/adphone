/** 指定局への定型報告。ADCH（全体チャット）、ADCK（応答確認）とは別に扱う。 */
import { isAddr, TTL } from "./contact";
import { ageMs } from "./geo";

const CODE = { OK: "無事です", MOVING: "避難中です", ARRIVED: "到着しました" } as const;
export const MESSAGES: readonly string[] = Object.values(CODE);
export type Envelope = { src: number; dest: number };
export type StationReport = Envelope & { nonce: string; at: number; text: string };

export function encodeReport(src: number, dest: number, nonce: string, at: number, text: string): string | null {
  const code = Object.keys(CODE).find(k => CODE[k as keyof typeof CODE] === text);
  if (!code || !isAddr(src) || !isAddr(dest) || dest === src || !/^[0-9a-f]{8}$/.test(nonce) ||
      !Number.isSafeInteger(at) || at <= 0) return null;
  return ["ADPR", "1", nonce, Math.floor(at / 1000), src, dest, code].join("|");
}

export function decodeReport(body: string, envelope: Envelope, own: number, now: number): StationReport | null {
  if (body.length > 64 || !isAddr(own) || envelope.dest !== own || !isAddr(envelope.src) ||
      envelope.src === own) return null;
  const match = /^ADPR\|1\|([0-9a-f]{8})\|([1-9][0-9]{0,10})\|([0-9]{1,5})\|([0-9]{1,5})\|(OK|MOVING|ARRIVED)$/.exec(body);
  if (!match || match[3] !== String(envelope.src) || match[4] !== String(own)) return null;
  const at = Number(match[2]) * 1000;
  if (ageMs(at, now) >= TTL) return null;
  return { src: envelope.src, dest: own, nonce: match[1], at, text: CODE[match[5] as keyof typeof CODE] };
}

export const INBOX_LIMIT = 1024;

/** 短い局番号とその番号を先頭に持つ別の局を混ぜない。入力中も元の受信順を保つ。 */
export function filterReports(rows: StationReport[], input: string, text: string): StationReport[] {
  const term = input.normalize("NFKC").trim();
  const digits = term.replace(/^#/, "");
  if (term && (!/^[0-9]{1,5}$/.test(digits) || !isAddr(Number(digits)))) return [];
  return rows.filter(r => (!term || r.src === Number(digits)) && (!text || r.text === text));
}

export function addReport(rows: StationReport[], row: StationReport, now: number): StationReport[] {
  // 同じ局を複数人で使えるため、別の報告を上書きしない。受信順は再送で前後し得る。
  const live = rows.filter(r => r.dest === row.dest && ageMs(r.at, now) < TTL);
  if (live.some(r => r.src === row.src && r.nonce === row.nonce && r.at === row.at)) return live;
  return [row, ...live].sort((a, b) => b.at - a.at).slice(0, INBOX_LIMIT);
}
