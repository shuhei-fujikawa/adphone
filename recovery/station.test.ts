import { describe, it, expect } from "vitest";
import { cellFor, type Zone } from "./contact";
import { distance, onPath, shift, type Fix } from "./geo";
import { plan, type Route } from "./route";
import { START, drill, drillStations } from "./drill";
import { captureStation, decodeStation, encodeStation, recordStation, recentStations, stationCell, sameObservation,
  STATION_LIMIT, STATION_TTL, type StationRecord } from "./station";
import { firstCrossing, stationOnRoute } from "./stationRoute";

const now = 1797902400000;
const link = { session:5, connection:"connected" as const, gateway:{ addr:12 }, sampledAt:now-100 };
const fix: Fix = { lat:26.591472, lng:127.979562, source:"gps", accuracy:7, at:now-1500 };
const since = now-5000;
const draft = captureStation(link, fix, since, now)!;
const body = encodeStation(draft,"deadbeef",now)!;
const record = decodeStation(body, now, "mesh", 12)!;
const alt = { ...record, ...stationCell(shift(record, 200, 0)) };
describe("one-time connected-station report",()=>{
  it("quantizes coordinates and takes the timestamp from the fix",()=>{
    expect(body).toBe("ADST|1|deadbeef|1797902398|12|127979,26591|L");
    expect(body).not.toContain(String(fix.lat)); expect(body).not.toContain(String(fix.lng));
    expect(record).toMatchObject({station:12,at:now-2000,ack:false,via:"mesh",cell:"127979,26591"});
    expect(body.length).toBeLessThanOrEqual(56);
    expect(JSON.stringify(record)).not.toContain("deadbeef");
  });
  it.each([{accuracy:31},{accuracy:0},{accuracy:Infinity},{at:now+1},{at:now-16000},
    {at:since-1},{source:"drill" as const},{source:"manual" as const},{lat:Infinity}])("rejects weak or unrelated fix %j",change=>{
    expect(captureStation(link,{...fix,...change},since,now)).toBeNull();
  });
  it("requires both a live BLE association and a recent Pi reply",()=>{
    for(const l of [{...link,connection:"disconnected" as const},{...link,gateway:null},
       {...link,gateway:{addr:65535}},{...link,sampledAt:now-45001},{...link,sampledAt:now+1}])
      expect(captureStation(l,fix,since,now)).toBeNull();
    expect(captureStation(link,null,since,now)).toBeNull();
    expect(captureStation(link,fix,0,now)).toBeNull();
  });
  it("retains only a temporally matched ACK",()=>{
    expect(captureStation(link,fix,since,now,now)?.ack).toBe(true);
    expect(captureStation(link,fix,since,now,now-3000)?.ack).toBe(false);
    expect(captureStation(link,{...fix,at:now},since,now,now-1)?.ack).toBe(false);
    expect(captureStation(link,fix,since,now,now+1)?.ack).toBe(false);
    expect(captureStation(link,{...fix,at:now-8000},now-10000,now,now)?.ack).toBe(false);
  });
  it("invalidates a consent after handover, movement or timeout",()=>{
    expect(sameObservation(draft,{...draft,at:now},now)).toBe(true);
    expect(sameObservation({...draft,ack:true},draft,now)).toBe(false);
    for(const r of [{...draft,station:13},{...draft,session:6},{...draft,cell:"1,2"},null])
      expect(sameObservation(draft,r,now)).toBe(false);
    expect(sameObservation(draft,draft,now+15000)).toBe(false);
    expect(encodeStation(draft,"deadbeef",now+15000)).toBeNull();
  });
  it("binds a radio message to its frame and treats hand-carried text as unverified",()=>{
    expect(decodeStation(body,now,"mesh")).toBeNull();
    expect(decodeStation(body,now,"mesh",11)).toBeNull();
    expect(decodeStation(body,now,"code")?.via).toBe("code");
    expect(decodeStation(body,record.at-1,"mesh",12)).toBeNull();
    expect(decodeStation(body,record.at+STATION_TTL,"mesh",12)).toBeNull();
    expect(decodeStation(body,record.at+STATION_TTL-1,"mesh",12)).toBeTruthy();
  });
  it("rejects malformed or overprecise input",()=>{
    for(const bad of [body+"|x",body+" ",body.replace("ADST","ADZN"),body.replace("|1|","|2|"),
      body.replace("|12|","|65535|"),body.replace("|12|","|012|"),body.replace("|L","|U"),
      body.replace("127979","127.979"),body.replace("127979","180000"),body.replace("26591","89000"),
      body.replace("26591","-0"),body.repeat(2),body.replace("deadbeef","__proto__")])
      expect(decodeStation(bad,now,"code")).toBeNull();
  });
  it("supports the southern and western hemispheres",()=>{
    const s=captureStation(link,{...fix,lat:-31.1234,lng:-135.6666},since,now)!;
    expect(decodeStation(encodeStation(s,"0123abef",now)!,now,"mesh",12)?.cell).toBe("-135667,-31124");
  });
});
describe("latest per station",()=>{
  it("accepts a move and ignores a delayed duplicate",()=>{
    const moved = {...alt,at:now};
    const r = recordStation([record],moved,now);
    expect(recordStation(r,record,now)).toEqual([{...moved,pattern:"changed"}]);
    expect(recordStation(r,moved,now)).toEqual([{...moved,pattern:"changed"}]);
    expect(recentStations(r,now+STATION_TTL)).toEqual([]);
  });
  it("suppresses conflicts until there is a newer reading",()=>{
    const r=recordStation([record],alt,now);
    expect(r[0].conflict).toBe(true);
    expect(recordStation(r,record,now)[0].conflict).toBe(true);
    expect(recordStation(r,{...record,at:now},now)).toEqual([{...record,at:now}]);
  });
  it("prevents pasted text replacing a frame",()=>{
    expect(recordStation([record],{...alt,at:now,via:"code"},now)).toEqual([record]);
  });
  it("uses only repeated radio evidence at least a minute apart",()=>{
    const earlier={...record,at:now-70000};
    expect(recordStation([earlier],record,now)[0].pattern).toBe("repeated");
    expect(recordStation([{...earlier,at:now-50000}],record,now)[0].pattern).toBeUndefined();
    expect(recordStation([{...earlier,via:"code"}],{...record,via:"code"},now)[0].pattern).toBeUndefined();
  });
  it("bounds the retained records even with more than a thousand stations",()=>{
    const list=Array.from({length:STATION_LIMIT},(_,i)=>({...record,station:i,at:now-100-i}));
    const next=recordStation(list,{...record,station:2000,at:now},now);
    expect(next.length).toBe(STATION_LIMIT);expect(next[0].station).toBe(2000);
    expect(next.some(r=>r.station===STATION_LIMIT-1)).toBe(false);
  });
});
const p=(east:number,north=0)=>shift(record,east,north);
const route:Route={path:[p(-150),p(150)],length:300,steps:false,startGap:3,endGap:4,
  site:{...p(154),name:"test",hazards:[4],address:"",note:""}};
const hint=(s:StationRecord=record)=>stationOnRoute(route,[s],[],[],now);
describe("station evidence on a selected evacuation path",()=>{
  it("uses actual road entry and exit, accounting for the starting gap",()=>{
    const r=hint()!;
    expect(r.offset).toBeCloseTo(100,0);expect(r.end).toBeCloseTo(200,0);
    expect(r.distance).toBeCloseTo(103,0);
    expect(distance(r.points[0],r.points[1])).toBeCloseTo(99.4,0);
  });
  it("does not jump between separated visits to a cell",()=>{
    const c=firstCrossing([p(-100),p(0),p(100),p(0)],record)!;
    expect(c.end).toBeLessThan(151);
    expect(firstCrossing([p(0),p(0),p(7),p(14)],record)?.end).toBeCloseTo(14,0);
    expect(firstCrossing([p(0),p(0),p(7)],record)).toBeNull();
  });
  it("does not discard a usable radio observation in a busy cell",()=>{
    const newer={...record,station:33,at:now};
    for(const other of [{...newer,pattern:"changed" as const},{...newer,via:"code" as const}]) {
      for(const observations of [[record,other],[other,record]]) {
        expect(stationOnRoute(route,observations,[],[],now)?.station.station).toBe(12);
      }
    }
  });
  it("drops expired and about-to-expire observations before the walker gets there",()=>{
    expect(hint({...record,at:now-140000})).toBeNull();
    expect(hint({...record,at:now-130000})).toBeNull();
    expect(hint({...record,at:now-120000,pattern:"repeated"})).toBeTruthy();
    expect(hint({...record,at:now-130000,pattern:"repeated"})).toBeNull();
    expect(hint({...record,pattern:"changed"})).toBeNull();
    expect(stationOnRoute(route,[record],[],[],now,undefined,true)).toBeNull();
    expect(hint({...record,at:now+1})).toBeNull();
    expect(hint({...record,conflict:true})).toBeNull();
  });
  it("off-route stations, own gateway, hazard areas and failed check-ins provide no guidance",()=>{
    expect(stationOnRoute(null,[record],[],[],now)).toBeNull();
    expect(hint({...record,...stationCell(p(0,150))})).toBeNull();
    expect(stationOnRoute(route,[record],[],[],now,12)).toBeNull();
    expect(stationOnRoute(route,[record],[],[{...p(0,68),radius:15,label:"通行止め"}],now)).toBeNull();
    const failed:Zone={...cellFor(record),source:"manual",kind:"tried",at:now};
    expect(stationOnRoute(route,[record],[failed],[],now)).toBeNull();
    expect(stationOnRoute(route,[record],[{...failed,kind:"netDown"}],[],now)).toBeTruthy();
  });
  it("leaves the route and destination unchanged for all training cases",()=>{
    const gps:Fix={...START,source:"gps",at:now,accuracy:6};
    const original=plan(gps,4,[],now).routes[0], saved=JSON.stringify(original);
    const show=(scene:"normal"|"moved"|"stale")=>stationOnRoute(original,drillStations(scene,now),drill(START,now).zones,[],now);
    expect(show("normal")?.station.station).toBe(17);
    expect(show("moved")).toBeNull();
    expect(show("stale")).toBeNull();
    expect(JSON.stringify(original)).toBe(saved);
    const after=plan({...gps,...onPath(original.path,100)},4,[],now).routes.find(r=>r.site===original.site)!;
    expect(stationOnRoute(after,drillStations("moved",now),[],[],now)?.station.station).toBe(21);
  });
});
