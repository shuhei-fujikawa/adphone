import { describe, expect, it } from "vitest";
import { BROADCAST, Kind, utf8Encode, type Frame } from "../lib/bleProtocol";
import { NodeDirectory, stationIds } from "../lib/nodeDirectory";
import { findTargets, peerSummary, probeTargets, recentStation, type Receiver } from "./contact";

const now = 1_797_902_400_000;
const node = (n: number) => [n, "局" + n, "CLIENT", null, null, null, null, 2250, true];
function page(req: Frame, total: number, i: number, override: object = {}): Frame {
  const count = Math.min(total, 1024);
  const rows = Array.from({length:Math.min(40, count - i * 40)}, (_,j) => node(2 + 40 * i + j));
  return {kind:Kind.NODE_PAGE, dest:BROADCAST, src:1, msgId:req.msgId, payload:utf8Encode(JSON.stringify({
    v:1, i, pages:Math.max(1, Math.ceil(count / 40)), total, rows, ...override,
  }))};
}

describe("BLEの局一覧", () => {
  it("照合した指定局の通知を受信から2分だけ候補にし、送信先を勝手に変えない", () => {
    const d = new NodeDirectory(), request = d.request(1,now)!;
    const snap = d.consume(page(request,10,0,{signal:[7,90,2]}),1,true,now+2000)!;
    const gateway = {addr:1,routing:"routed",node_pages:1,contact_stations:[8,7]};
    const r: Receiver = {connection:"connected",gateway,clients:1,nodes:snap.nodes,sampledAt:snap.at,scanEmptyAt:0};
    expect(recentStation(r,now+30000)).toEqual({addr:7,seconds:120,hops:2});
    expect(recentStation(r,now+30001)).toBeNull();
    expect(recentStation({...r,connection:"disconnected"},now)).toBeNull();
    expect(recentStation({...r,gateway:{...gateway, contact_stations:[8]}},now)).toBeNull();
    expect(probeTargets(r,now)[0].addr).toBe(8);
    expect(stationIds(Array.from({length:16},(_,i)=>i+2),1)).toHaveLength(16);
  });

  it.each([[7,121,2],[7,-1,2],[7,20,3],[7,"1",1],[18,11,1]])("誤った局通知を採用しない", (a,sec,hops) => {
    const d = new NodeDirectory(), req = d.request(1,now)!;
    const snap = d.consume(page(req,10,0,{signal:[a,sec,hops]}),1,true,now)!;
    expect(snap.nodes.some(n=>n.announcement)).toBe(false);
  });
  it.each([0, 1, 40, 41, 99, 224, 999, 1024, 2000])("%i 局は最後のページで一度だけ更新", (total) => {
    const directory = new NodeDirectory();
    const req = directory.request(1, now)!;
    expect(req.kind).toBe(Kind.NODES_REQ);
    expect(req.msgId).toBeGreaterThan(0);
    expect([...req.payload]).toEqual([1]);
    expect(directory.request(1, now + 1)).toBeNull();
    const count = Math.min(total, 1024);
    const last = Math.max(0, Math.ceil(count / 40) - 1);
    for (let i = 0; i < last; ++i) expect(directory.consume(page(req,total,i), 1, true, now + 100*i)).toBeNull();
    const data = directory.consume(page(req,total,last), 1, true, now + 5800)!;
    expect(data.at).toBe(now);
    expect(data.total).toBe(total);
    expect(data.nodes.map(n => n.addr)).toEqual(Array.from({length:count}, (_,i) => i+2));
    expect(directory.consume(page(req,total,last), 1, true, now + 6000)).toBeNull();
  });

  it("ほかの接続の通知を混ぜず、抜けたページを後で埋めて確定しない", () => {
    const d = new NodeDirectory(), a = d.request(undefined, now)!;
    expect(d.consume(page(a,81,0), undefined,true,now)).toBeNull();
    const b = page(a,81,1);
    expect(d.consume({...b,src:2},undefined,true,now)).toBeNull();
    expect(d.consume({...b,msgId:a.msgId+1},1,true,now)).toBeNull();
    expect(d.consume(page(a,81,2),1,true,now)).toBeNull();
    expect(d.consume(b,1,true,now)).toBeNull();
    expect(d.consume(page(a,81,2),1,true,now)).toBeNull();
    const r = d.request(1,now+20_000)!;
    expect(d.consume(page(a,1,0),1,true,now+20_000)).toBeNull();
    expect(d.consume(page(r,1,0),1,true,now+20_000)?.total).toBe(1);
  });

  it("同時要求は番号を含む端末だけが同じスナップショットを採用", () => {
    const a = new NodeDirectory(100), b = new NodeDirectory(200), c = new NodeDirectory(300);
    const req = a.request(1, now)!;
    const mine = b.request(1, now+100)!;
    c.request(1, now+120);
    const ids = [req.msgId,mine.msgId];
    for (const d of [a,b,c]) expect(d.consume(page(req,41,0,{ids}), 1,true,now+150)).toBeNull();
    const end = page(req,41,1,{ids});
    expect(a.consume(end,1,true,now+300)?.nodes).toHaveLength(41);
    expect(b.consume(end,1,true,now+300)?.at).toBe(now+100);
    expect(c.consume(end,1,true,now+300)).toBeNull();
  });

  it("別の一斉送信の末尾では要求を完成できない", () => {
    const d = new NodeDirectory(), req = d.request(1,now)!;
    const other = {...req, msgId: req.msgId > 2 ? 2 : 3};
    const ids = [other.msgId,req.msgId];
    expect(d.consume(page(other,41,0,{ids}),1,true,now)).toBeNull();
    expect(d.consume(page(req,41,1),1,true,now)).toBeNull();
    expect(d.consume(page(other,41,1,{ids}),1,true,now)?.nodes).toHaveLength(41);
  });

  it("送信し直し・切断・時計の巻き戻り・タイムアウト後は確定しない", () => {
    for (const offset of [-1, 25001, 0]) {
      const d = new NodeDirectory(), req = d.request(1,now)!;
      if (offset === 0) d.reset();
      expect(d.consume(page(req,1,0),1,true,now+offset)).toBeNull();
    }
  });

  it("重複、自己、範囲外、規格外の行、途中で変わる総数を拒否", () => {
    for (const change of [{rows:[node(2)]}, {rows:[node(1)]}, {rows:[node(65535)]}, {rows:[]},
      {rows:[[100]]}, {rows:[[101,"局","CLIENT",1,-5,null,null,120,true]]}, {total:42}, {pages:6}, {v:2}]) {
      const d = new NodeDirectory(), req = d.request(1,now)!;
      d.consume(page(req,41,0),1,true,now);
      expect(d.consume(page(req,41,1,change),1,true,now)).toBeNull();
      expect(d.consume(page(req,41,1),1,true,now)).toBeNull();
    }
  });

  it("要求番号の上限を越えると1に戻り、旧形式の不正な情報は新しい一覧にしない", () => {
    const d = new NodeDirectory(0xffff_ffff), r = d.request(1,now)!;
    expect(r.msgId).toBe(1);
    for (const list of [[{addr:9,direct_sec:-1}], [{addr:9,known:"true"}],
      [{addr:9},{addr:9}], [{addr:9,heard_sec:[]}]]) {
      const frame = {...r,kind:Kind.NODES,src:1,msgId:0,payload:utf8Encode(JSON.stringify(list))};
      expect(d.consume(frame,1,false,now)).toBeNull();
    }
    expect(d.consume(page(r,1,0),1,true,now)?.total).toBe(1);
  });

  it("旧形式は旧局からの完全な一覧のみ", () => {
    const d = new NodeDirectory(), r = d.request(1, now)!;
    const frame = {...r,kind:Kind.NODES,src:1,msgId:0,payload:utf8Encode('[{"addr":9,"name":"支所"}]')};
    expect(d.consume(frame,1,true,now)).toBeNull();
    expect(d.consume(frame,1,false,now)?.nodes).toEqual([{addr:9,name:"支所"}]);
    expect(d.consume(frame,1,false,now)).toBeNull();
  });
});

describe("本部の位置がわからない場合の確認先", () => {
  const r: Receiver = {connection:"connected", gateway:{addr:1,routing:"routed",contact_stations:[92,9,7]},
    sampledAt:now, scanEmptyAt:0, clients:1, nodes:[
      {addr:1,known:true}, {addr:91,name:"学校",known:true}, {addr:2,known:true,direct_sec:8},
      {addr:92,known:true,name:"本部",seen_sec:200}, {addr:9,known:true,name:"本部予備"},
      {addr:7,known:false,direct_sec:6}, {addr:73,name:"未登録",known:false}, {addr:91,known:true},
    ]};
  it("登録済み優先。受信しただけの未登録局には送信しない", () => {
    const targets = probeTargets(r, now);
    const find = (query: string) => findTargets(targets,query).map(n => n.addr);
    expect(find("")).toEqual([92,9,2]);
    expect(find(" 本部 ")).toEqual([92,9]);
    expect(find("#9")).toEqual([9,92,91]);
    expect(find("学校")).toEqual([91]);
    expect(find("未登録")).toEqual([]);
    expect(targets[0].active).toBe(false);
    expect(peerSummary(r,now).direct).toBe(2);
    expect(probeTargets(r,now+45001)).toEqual([]);
    expect(probeTargets({...r,connection:"disconnected"},now)).toEqual([]);
    expect(probeTargets({...r,gateway:{addr:1,routing:"flood"}},now)).toEqual([]);
  });
  it("指定局の登録だけでは受信、応答、現在の開通を示さない", () => {
    const quiet = {...r, nodes:r.nodes.filter(n => n.addr === 92)};
    expect(probeTargets(quiet,now)).toHaveLength(1);
    expect(peerSummary(quiet,now).active).toHaveLength(0);
    expect(stationIds([1,9,3,3,65535, -1, "a"],1)).toEqual([9,3]);
    expect(stationIds("9,3",1)).toEqual([]);
    expect(stationIds(Array(17).fill(9),1)).toEqual([]);
  });
});
