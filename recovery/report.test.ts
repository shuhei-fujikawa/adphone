import { describe, expect, it } from "vitest";
import { BROADCAST, utf8Encode } from "../lib/bleProtocol";
import { TTL, currentAck, type Receipt } from "./contact";
import { INBOX_LIMIT, MESSAGES, addReport, decodeReport, encodeReport, filterReports } from "./report";

const now = 1797902400000;
const route = {src:77,dest:123};
const nonce = "1234abcd";
const body = "ADPR|1|1234abcd|1797902400|77|123|OK";
const row = { ...route, nonce, at:now, text:"無事です" };

describe("指定局への短文報告", () => {
  it("混雑時に局番号と定型文を組み合わせ、同じ局からの複数報告を残す", () => {
    const incoming = Array.from({length:1000}, (_,i)=>({...row,src:i+1,dest:1234,at:now-i}));
    const earlier = {...incoming[999], text:"到着しました", at:now-3000};
    const rows = [...incoming, earlier];
    expect(filterReports(rows, "1", "")).toEqual([incoming[0]]);
    expect(filterReports(rows, "＃１０００", "")).toEqual([incoming[999],earlier]);
    expect(filterReports(rows, "1000", "到着しました")).toEqual([earlier]);
    expect(filterReports(rows, "", "無事です")).toHaveLength(1000);
    for (const bad of ["#", "1e3", "-1", "0", "65535", "1000?"]) {
      expect(filterReports(rows, bad, "")).toEqual([]);
    }
    expect(filterReports(rows, "", "")).toEqual(rows);
  });

  it("全体チャットと別形式。宛先、送信局、時刻、定型文を照合する", () => {
    expect(encodeReport(77,123,nonce,now,"無事です")).toBe(body);
    for (const text of MESSAGES) {
      const frame = encodeReport(77,123,nonce,now,text)!;
      expect(utf8Encode(frame).length).toBeLessThanOrEqual(60);
      expect(decodeReport(frame,route,123,now+5)).toEqual({...row,text});
    }
  });
  it("宛先が欠けても全体に送らない。自由文や位置は入れない", () => {
    for (const to of [-1,77,BROADCAST,3.2,NaN])
      expect(encodeReport(77,to,nonce,now,"無事です")).toBeNull();
    for (const text of ["", "任意の文", "無事です|1", "26.5,127.9"])
      expect(encodeReport(77,123,nonce,now,text)).toBeNull();
    expect(encodeReport(77,123,"1234|abc",now,"無事です")).toBeNull();
  });
  it("他の局・全体宛て・期限切れ・別の送信元・不明な書式を表示しない", () => {
    for (const e of [{...route,dest:124}, {...route,dest:BROADCAST}, {...route,src:1}])
      expect(decodeReport(body,e,123,now)).toBeNull();
    expect(decodeReport(body,route,77,now)).toBeNull();
    expect(decodeReport(body,route,123,now+TTL)).toBeNull();
    expect(decodeReport(body,route,123,now-1)).toBeNull();
    for (const bad of [body+"|", body.replace("77","077"), body.replace("ADPR","ADCH"),
      body.replace("ADPR|1","ADPR|2"), body.replace("OK","SAFE"), body.replace("OK","constructor")])
      expect(decodeReport(bad,route,123,now)).toBeNull();
  });
  it("再送の重複だけを除外、同一局・別の発信者や遅着も時刻順で残す", () => {
    const first = addReport([],row,now);
    expect(addReport(first,row,now+2000)).toEqual(first);
    const other = {...row,at:now+1000,nonce:"abcdef12"};
    expect(addReport([other],row,now+2000)).toEqual([other,row]);
    expect(addReport(first,{...row,src:78},now)).toHaveLength(2);
    expect(addReport(first,{...row,dest:5},now)).toHaveLength(1);
    expect(addReport(first,{...row,at:now+TTL},now+TTL)).toHaveLength(1);
    const crowded = Array.from({length:INBOX_LIMIT},(_,i)=>({...row,at:now-1000,src:200+i}));
    const list = addReport(crowded,row,now);
    expect(list).toHaveLength(INBOX_LIMIT);
    expect(list[0]).toEqual(row);
  });
  it("報告への受領通知で現在地の応答確認を代用しない", () => {
    const receipt: Receipt = {action:"report",key:"a",session:1,gateway:77,to:123,at:now};
    expect(currentAck({connection:"connected",gateway:{addr:77},session:1,
      deliveries:{a:{state:"delivered",updatedAt:now}}},receipt,now)).toBe(0);
  });
});
