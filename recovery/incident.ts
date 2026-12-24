import { accuracyOk, ageMs, distance, type Fix, type Point } from "./geo";
import type { Gateway } from "./contact";

export const MAP_TTL = 900_000;
export const MAP_MAX = 128;
export const ISSUES = [
  { name:"冠水", short:"水", color:"#1263A5" },
  { name:"通行不能", short:"止", color:"#AB3515" },
  { name:"火災", short:"火", color:"#BA242D" },
  { name:"土砂", short:"土", color:"#824820" },
  { name:"給水", short:"給", color:"#057669" },
] as const;
export type Incident = Point & {
  kind:number; at:number; src:number; dest:number; nonce:string; own?:boolean; drill?:boolean;
};
export type LocalMap = { addr:number; desk:number; boot:string; session:number; listen:boolean };

// Only call after verifying the station/boot-bound phone envelope and READY.
export function isTxStopped(text:string, link:LocalMap): boolean {
  return text===`TXSTOP|1|${link.addr}|ledger`;
}
export const STATUS = {
  queued:"手元の局で保管・経路を探索中", sent:"LPWAで送信・受領待ち",
  received:"受付局が受領", refused:"局で受け付けられませんでした", expired:"受付局の受領を確認できません",
  local:"この局が受付・地図に記録",
} as const;
export type NoticeState = { nonce:string; state:keyof typeof STATUS; hops:number; at:number };
export type Choice = {dest:number;links:number;at:number};
export type Desk = Choice & {token:string;name:string};
export type RouteCheck = Choice & {primaryLinks:number};
export function readRoutes(text:string,token:string,link:LocalMap,now:number):RouteCheck|null {
  const m=/^ROUTES\|([a-f0-9]{32})\|([1-9]\d{9})\|([1-9]\d{0,4})\|(-1|[0-9]|1[01])\|(0|[1-9]\d{0,4})\|([0-9]|1[01])$/.exec(text);
  if(!m || m[1]!==token || +m[3]!==link.desk || !fresh(+m[2]*1000,now,12_000))return null;
  const at=+m[2]*1000,primaryLinks=+m[4],dest=+m[5],links=+m[6];
  if(link.addr===link.desk){
    if(primaryLinks!==0 || dest!==link.addr || links!==0)return null;
  }else if(primaryLinks===0 || dest===link.addr)return null;
  else if(dest===0){
    if(links!==0 || primaryLinks!==-1)return null;
  }else if(!validAddr(dest) || links===0 || (dest===link.desk && links!==primaryLinks) ||
           (primaryLinks>0 && links>primaryLinks))return null;
  return {at,primaryLinks,dest,links};
}
export type MapMeter = {at:number;used:number;budget:number;peers:number;pending:number;records:number};
export function readMeter(text:string,now:number):MapMeter|null {
  const m=/^MSUM\|([1-9]\d{9})\|(\d{1,5})\|(\d{1,5})\|(\d{1,2})\|(\d{1,2})\|(\d{1,3})$/.exec(text);
  if(!m || !fresh(+m[1]*1000,now,45_000) || +m[2]>+m[3] || +m[3]<512 || +m[3]>65536 ||
    +m[4]>64 || +m[5]>12 || +m[6]>MAP_MAX)return null;
  return {at:+m[1]*1000,used:+m[2],budget:+m[3],peers:+m[4],pending:+m[5],records:+m[6]};
}
export function readPage(text:string,token:string,now:number) {
  const m=/^PAGE\|([a-f0-9]{32})\|([1-9]\d{9})\|(\d|1[0-2])\|(0|[1-9]\d{9}\.[1-9]\d{0,4}\.[a-f0-9]{8})$/.exec(text);
  if(!m || m[1]!==token || !fresh(+m[2]*1000,now,20_000) || (m[4]!=="0" && +m[3]!==12))return null;
  return {count:+m[3],cursor:m[4]};
}
export function readDesk(text:string,dest:number,token:string,now:number):Desk|null {
  const m=/^DESK\|([1-9]\d{0,4})\|(-2|-1|0|[1-9]|1[01])\|([1-9]\d{9})\|([a-f0-9]{32})\|([^|\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]{0,48})$/u.exec(text);
  if(!m || !validAddr(dest) || +m[1]!==dest || m[4]!==token || !fresh(+m[3]*1000,now,12_000))return null;
  return {dest,links:+m[2],at:+m[3]*1000,token,name:m[5]};
}
export function readChoice(text:string,now:number):Choice|null {
  const m=/^CHOICE\|([1-9]\d{0,4}|0)\|([0-9]{1,2})\|([1-9]\d{9})$/.exec(text);
  if (!m || (+m[1]!==0 && !validAddr(+m[1])) || +m[2]>11 || (+m[1]===0 && +m[2]!==0) ||
      !fresh(+m[3]*1000,now,45_000)) return null;
  return {dest:+m[1],links:+m[2],at:+m[3]*1000};
}
export function fresh(at:number,now:number,limit=MAP_TTL) {
  return Number.isFinite(at) && now-at>=-5000 && now-at<limit;
}
const validAddr = (a:unknown):a is number => typeof a==="number" && Number.isInteger(a) && a>=1 && a<65535;
const validIssue = (k:number) => Number.isInteger(k) && k>=1 && k<=ISSUES.length;

export function mapSession(pi:Gateway|null, session:number):LocalMap|null {
  if (!pi || pi.routing!=="map" || !validAddr(pi.addr) || !validAddr(pi.map_desk) ||
      typeof pi.map_boot!=="string" || !/^[a-f0-9]{24}$/.test(pi.map_boot)) return null;
  return {addr:pi.addr,desk:pi.map_desk,boot:pi.map_boot,session,listen:pi.map_listen===true};
}
export function gpsForIncident(f:Fix|null, now:number, training:boolean): f is Fix {
  return !!f && accuracyOk(f,now) && f.source===(training?"drill":"gps") && f.accuracy<=30 &&
    ageMs(Math.floor(f.at/1000)*1000,now)<=15_000;
}
export function draftIncident(fix:Fix|null, kind:number, link:LocalMap, nonce:string, now:number, drill=false) {
  if (!gpsForIncident(fix,now,drill) || !validIssue(kind) || !validAddr(link.addr) || !validAddr(link.desk) ||
      !/^[0-9a-f]{8}$/.test(nonce) || nonce==="00000000") return null;
  const row:Incident = {kind,at:Math.floor(fix.at/1000)*1000,src:link.addr,dest:link.desk,nonce,
    lat:Math.round(fix.lat*1e4)/1e4,lng:Math.round(fix.lng*1e4)/1e4,drill,own:true};
  return Math.abs(row.lat)<89 && Math.abs(row.lng)<180 ? row : null;
}
export function canSubmit(p:Incident, fix:Fix|null, current:LocalMap|null, before:LocalMap, now:number){
  return !!current && before.session===current.session && before.boot===current.boot &&
    before.addr===current.addr && before.desk===current.desk && p.src===current.addr && p.dest===current.desk &&
    gpsForIncident(fix, now, !!p.drill) && ageMs(p.at,now)<=15_000 && fix.at>=p.at && distance(p,fix)<=15;
}
export function pointText(p:Incident) {
  return ["ADMP","1",p.src,p.dest,p.nonce,p.at/1000,p.kind,Math.round(p.lat*1e4),Math.round(p.lng*1e4)].join("|");
}
export function readIncident(text:string,now:number):Incident|null {
  if(text.length>80)return null;
  const m=/^ADMP\|1\|(\d{1,5})\|(\d{1,5})\|([a-f0-9]{8})\|([1-9]\d{9})\|([1-5])\|(-?\d{1,6})\|(-?\d{1,7})$/.exec(text);
  if(!m)return null;
  const p={src:+m[1],dest:+m[2],nonce:m[3],at:+m[4]*1000,kind:+m[5],lat:+m[6]/1e4,lng:+m[7]/1e4};
  if(!validAddr(p.src)||!validAddr(p.dest)||p.nonce==="00000000"||p.at/1000>=2**32||
    Math.abs(p.lat)>=89||Math.abs(p.lng)>=180||!fresh(p.at,now)||pointText(p)!==text)return null;
  return p;
}
export function readStatus(text:string,now:number):NoticeState|null {
  const m=/^ADMS\|1\|([a-f0-9]{8})\|(queued|sent|received|expired|refused|local)\|(\d{1,2})\|([1-9]\d{9})$/.exec(text);
  if(!m || +m[3]>11 || !fresh(+m[4]*1000,now))return null;
  return {nonce:m[1],state:m[2] as keyof typeof STATUS,hops:+m[3],at:+m[4]*1000};
}
export function mapKey(p:Incident){return p.src+"-"+p.at+"-"+p.nonce;}
export function addIncident(rows:Incident[],p:Incident,now:number) {
  const active=rows.filter(r=>fresh(r.at,now));
  if(!readIncident(pointText(p),now)||active.some(r=>mapKey(r)===mapKey(p)))return active;
  const counts=new Map<number,number>();
  return [p,...active].sort((a,b)=>b.at-a.at).filter(r=>{
    const n=(counts.get(r.src)??0)+1;counts.set(r.src,n);return n<=8;
  }).slice(0,MAP_MAX);
}

export function cardKey(value:string,addr:number) {
  const pair=/^ADPHONE-MAP\/1\/([1-9]\d{0,4})\/([0-9a-f]{64})$/.exec(value.trim());
  return pair && +pair[1]===addr && validAddr(addr) && /[1-9a-f]/.test(pair[2])?pair[2]:null;
}
const toHex=(data:Uint8Array)=>Array.from(data,b=>b.toString(16).padStart(2,"0")).join("");
function bytes(value:string) {
  if(!value.length || value.length%2 || !/^[0-9a-f]+$/.test(value)) throw Error("encoding");
  return Uint8Array.from(value.match(/../g)!,v=>parseInt(v,16));
}
export function mapCryptoAvailable() {
  return !!globalThis.crypto?.subtle && typeof globalThis.crypto?.getRandomValues==="function" &&
    typeof TextEncoder==="function" && typeof TextDecoder==="function";
}
export function newMapNonce(){
  let n=0;
  while(!n) n=globalThis.crypto.getRandomValues(new Uint32Array(1))[0];
  return n.toString(16).padStart(8,"0");
}
export function challenge() { return toHex(globalThis.crypto.getRandomValues(new Uint8Array(16))); }
export async function pairMap(card:string,link:LocalMap) {
  const value=cardKey(card,link.addr);
  if(!value || !mapCryptoAvailable()) throw Error("key");
  const key=await globalThis.crypto.subtle.importKey("raw", bytes(value),"AES-GCM",false,["encrypt","decrypt"]);
  const aad=(dir:string)=>new TextEncoder().encode(["ADPHONE-BLE1",link.addr,link.boot,dir].join("|"));
  return {
    link,
    async seal(plain:string) {
      const iv=globalThis.crypto.getRandomValues(new Uint8Array(12));
      const encrypted=await globalThis.crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:aad("up")},
        key,new TextEncoder().encode(plain));
      return "ADMX1|"+toHex(iv)+toHex(new Uint8Array(encrypted));
    },
    async open(data:string) {
      if(!/^ADMX1\|[a-f0-9]{56,378}$/.test(data))throw Error("message");
      const raw=bytes(data.slice(6));
      const text=await globalThis.crypto.subtle.decrypt({name:"AES-GCM",iv:raw.slice(0,12),additionalData:aad("down")},
        key,raw.slice(12));
      return new TextDecoder("utf-8",{fatal:true}).decode(text);
    },
  };
}
export type Pair = Awaited<ReturnType<typeof pairMap>>;
