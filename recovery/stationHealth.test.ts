import { spawnSync } from "node:child_process";
import { describe, expect, it } from "vitest";
import {
  Kind, BROADCAST, chunk, decodeFrame, encodeFrame, Reassembler, utf8Encode, utf8Decode, type Frame,
} from "../lib/bleProtocol";
import { stationRequests, stationUpdate, describeStation } from "../lib/stationHealth";

const pi = { addr:7, routing:"routed", gnss:1, airtime:1 };
function packet(kind:number, payload:Uint8Array):Frame {
  return { kind, msgId:0, dest:BROADCAST, src:7, payload };
}
function fake(kind=1) {
  const bytes = new Uint8Array(19).subarray(2,17);
  bytes[0]=kind;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  view.setInt32(1,-123456789);
  view.setInt32(5,1514567890);
  view.setUint16(9,65535);
  view.setUint8(11,255);
  view.setUint16(12,4);
  return packet(Kind.GNSS,bytes);
}
describe("局の状態は通常版 BLE の宣言した機能に限定", () => {
  it("未接続、未対応、地図専用局には要求しない", () => {
    for (const device of [null, {addr:7}, {...pi,routing:"map"}, {...pi,addr:BROADCAST}]) {
      expect(stationRequests(device)).toEqual([]);
      expect(stationUpdate(device,fake())).toBeNull();
    }
    expect(stationRequests(pi).map(f=>f.kind)).toEqual([14,16]);
    expect(stationRequests({...pi,airtime:0})).toEqual([
      {kind:14,msgId:0,dest:7,src:0,payload:new Uint8Array(0)},
    ]);
  });
  it("座標を保持せず時刻の逆行と保存位置を区別する", () => {
    const info = stationUpdate(pi,fake(),1000)!;
    expect(info).toEqual({fix:{source:"live",accuracyM:null,satellites:null,ageSec:4,at:1000}});
    expect(describeStation(info,27000)[0]).toContain("30秒前");
    expect(describeStation(info,27001)[0]).toContain("確認できません");
    expect(describeStation(info,999)[0]).toContain("再取得");
    expect(describeStation(stationUpdate(pi,fake(2),1000)!,1000)[0]).toContain("保存済み");
  });
  it("別の局、壊れた座標、未定義種別と長さ違いを除く", () => {
    const frame = fake();
    for (const update of [{src:4},{msgId:1},{dest:7},{kind:Kind.MSG},
      {payload:frame.payload.slice(0,14)}, {payload:new Uint8Array(16)}]) {
      expect(stationUpdate(pi,{...frame,...update})).toBeNull();
    }
    frame.payload.set([127,255,255,255],5);
    for (const f of [frame,fake(0),fake(3)]) expect(stationUpdate(pi,f)).toBeNull();
  });
  it("送信時間は仮の値のみを採用し有効期限を設ける", () => {
    const valid = { window:3600, budget:360, used:45.3, provisional:true };
    const read = (o:object) => stationUpdate(pi,packet(Kind.AIRTIME,
      utf8Encode(JSON.stringify({...valid,...o}))),300);
    expect(describeStation(read({})!,310)[0]).toContain("45.30");
    expect(describeStation(read({})!,60400)[0]).toContain("再取得");
    for (const bad of [{window:0},{budget:-1},{used:"0"},{used:4000},{provisional:false}])
      expect(read(bad)).toBeNull();
    expect(stationUpdate(pi,packet(Kind.AIRTIME,new Uint8Array(0)))).toBeNull();
  });
  const root = process.env.ADPHONE_LPWA_TEST_ROOT;
  it.runIf(!!root)("TypeScript の要求を Python の実装に通し、分割通知を復元する", () => {
    const hello: Frame = { kind:Kind.HELLO, msgId:0, dest:BROADCAST, src:0, payload:new Uint8Array(12) };
    const requests = stationRequests(pi);
    const input = [hello,...requests,requests[0]].flatMap(f=>
      chunk(encodeFrame(f),44).map(b=>Array.from(b)));
    const run = spawnSync(process.env.PYTHON || "python",["-B","scripts/station-fixture.py",root!],
      { input:JSON.stringify(input),encoding:"utf8",timeout:30000 });
    expect(run.status,run.stderr).toBe(0);
    const output = JSON.parse(run.stdout) as number[][];
    const reasm = new Reassembler();
    const frames: Frame[] = [];
    for (const bytes of output) {
      const rec = reasm.add(Uint8Array.from(bytes));
      if (rec) {
        expect(rec.stream).toBe(0);
        frames.push(decodeFrame(rec.frame)!);
      }
    }
    expect(output.length).toBeGreaterThan(frames.length);
    expect(frames.map(f=>f.kind)).toEqual([4,15,15,17,15]);
    const device = JSON.parse(utf8Decode(frames[0].payload));
    expect(device).toMatchObject(pi);
    const updates = frames.slice(1).map(f=>stationUpdate(device,f,2000));
    expect(updates[0]?.fix).toEqual({source:"live",at:2000,accuracyM:8,satellites:7,ageSec:4});
    expect(updates[1]?.fix?.source).toBe("saved");
    expect(updates[2]?.usage).toMatchObject({used:0,budget:360});
    expect(updates[3]?.fix?.source).toBe("none");
  },35000);
});
