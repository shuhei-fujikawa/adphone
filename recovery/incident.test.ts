import {describe,it,expect} from "vitest";
import {type Fix,shift} from "./geo";
import {addIncident,canSubmit,cardKey,challenge,draftIncident,gpsForIncident,isTxStopped,MAP_TTL,mapSession,
  newMapNonce,pairMap,pointText,readChoice,readDesk,readIncident,readMeter,readPage,readRoutes,readStatus} from "./incident";

const now=1797902400000;
const gps:Fix={source:"gps",lat:26.59052,lng:127.97948,accuracy:12,at:now};
const link={addr:1,desk:9,boot:"ab".repeat(12),session:34,listen:true};
const gateway={addr:1,map_desk:9,map_boot:link.boot,routing:"map",map_listen:true};
const nonce="1234abcd";
const point=draftIncident(gps,1,link,nonce,now)!;

it("only accepts the local station's exact TX stop notice",()=>{
  expect(isTxStopped("TXSTOP|1|1|ledger",link)).toBe(true);
  for(const v of ["TXSTOP|1|2|ledger","TXSTOP|2|1|ledger","TXSTOP|1|01|ledger",
    "TXSTOP|1|1|other","TXSTOP|1|1|ledger\n","TXSTOP|1|1|ledger|"]) {
    expect(isTxStopped(v,link)).toBe(false);
  }
});
const text="ADMP|1|1|9|1234abcd|1797902400|1|265905|1279795";
const key="ADPHONE-MAP/1/1/"+"2d".repeat(32);

describe("LPWA防災マップ",()=>{
  it("局の送信量と取得した記録の続きは時刻と範囲を確認する",()=>{
    const meter="MSUM|"+now/1000+"|1020|2048|7|2|54";
    expect(readMeter(meter,now)).toEqual({at:now,used:1020,budget:2048,peers:7,pending:2,records:54});
    expect(readMeter(meter,now+45000)).toBeNull();
    for(const corrupt of ["4097|2048|7|2|54","0|4096|65|0|0","0|2048|4|13|8","0|4096|7|2|129"])
      expect(readMeter("MSUM|"+now/1000+"|"+corrupt,now)).toBeNull();
    const token="bf".repeat(16);
    const cursor=now/1000+".1.1234abcd";
    const page="PAGE|"+token+"|"+now/1000+"|12|"+cursor;
    expect(readPage(page,token,now)).toEqual({count:12,cursor});
    expect(readPage(page,token,now+20000)).toBeNull();
    expect(readPage(page,"aa".repeat(16),now)).toBeNull();
    expect(readPage(page.replace("|12|","|21|"),token,now)).toBeNull();
  });
  it("番号で照会した受付局と今回の照会だけを受け付ける",()=>{
    const token="af".repeat(16);
    const row="DESK|31|2|"+now/1000+"|"+token+"|試験窓口";
    expect(readDesk(row,31,token,now)).toEqual({dest:31,token,links:2,at:now,name:"試験窓口"});
    expect(readDesk(row,31,token,now+12000)).toBeNull();
    expect(readDesk(row,31,"aa".repeat(16),now)).toBeNull();
    expect(readDesk(row,32,token,now)).toBeNull();
    expect(readDesk(row.replace("|2|","|12|"),31,token,now)).toBeNull();
    expect(readDesk(row+"|X",31,token,now)).toBeNull();
  });
  it("経路の比較は本人の局への照会値、担当、時刻、区間数の整合を検証する",()=>{
    const key="ab".repeat(16);
    const query="ROUTES|"+key+"|"+(now/1000)+"|9|";
    const msg=query+"-1|31|2";
    expect(readRoutes(msg,key,link,now)).toEqual({at:now,primaryLinks:-1,dest:31,links:2});
    expect(readRoutes(query+"-1|0|0",key,link,now)?.dest).toBe(0);
    expect(readRoutes(query+"2|9|2",key,link,now)?.links).toBe(2);
    expect(readRoutes(query+"0|9|0",key,{...link,addr:9},now)?.primaryLinks).toBe(0);
    for(const invalid of ["-1|9|1","2|9|1","1|31|2","2|1|1","2|0|0","0|9|0","1|65535|1",
      "2|31|0","-1|0|1","-1|31|12","-2|31|1"])expect(readRoutes(query+invalid,key,link,now)).toBeNull();
    expect(readRoutes(msg,"ef".repeat(16),link,now)).toBeNull();
    expect(readRoutes(msg,key,{...link,desk:8},now)).toBeNull();
    expect(readRoutes(msg,key,link,now+12_000)).toBeNull();
  });
  it("専用モードと登録局を確認する",()=>{
    expect(mapSession(gateway,34)).toEqual(link);
    for(const changes of [{routing:"routed"},{addr:0},{map_desk:65535},{map_boot:"old"}])
      expect(mapSession({...gateway,...changes},34)).toBeNull();
    expect(cardKey(key,1)).toBe("2d".repeat(32));
    expect(cardKey(key,2)).toBeNull();
    expect(cardKey("ADPHONE-MAP/1/1/"+"00".repeat(32),1)).toBeNull();
  });
  it("訓練・手動・古い測位や範囲外の位置を実送信に使わない",()=>{
    for(const f of [{...gps,source:"manual" as const},{...gps,source:"drill" as const},
        {...gps,accuracy:31},{...gps,accuracy:0},{...gps,at:now+1},{...gps,at:now-15_001},
        {...gps,lng:180},{...gps,lat:NaN},null]){
      expect(gpsForIncident(f,now,false)).toBe(false);
      expect(draftIncident(f,1,link,nonce,now)).toBeNull();
    }
    expect(draftIncident(gps,1,link,nonce,now,true)).toBeNull();
    expect(pointText(point)).toBe(text);
  });
  it("送信確認後の移動・宛先変更・再接続では同意を無効にする",()=>{
    expect(canSubmit(point,gps,link,link,now+500)).toBe(true);
    expect(canSubmit(point,{...gps,...shift(gps,30,0)},link,link,now)).toBe(false);
    for(const change of [{session:22},{desk:10},{boot:"b"},{addr:3}])
      expect(canSubmit(point,gps,{...link,...change},link,now)).toBe(false);
    expect(canSubmit(point,{...gps,at:now+16_000},link,link,now+16_000)).toBe(false);
  });
  it("型・範囲・有効期限を検証して不正な地点を表示しない",()=>{
    expect(readIncident(text,now)).toMatchObject({lat:26.5905,lng:127.9795,kind:1,src:1,dest:9});
    for(const s of [text+"\n",text.replace("265905","890000"),text.replace("|1|265","|6|265"),
        text.replace(nonce,"00000000"),text.replace(nonce,"1234ABCD"),text.replace("|9|","|65535|"),
        text.replace("|9|","|09|"),"ADST|1|bad",text.repeat(3)])
      expect(readIncident(s,now)).toBeNull();
    expect(readIncident(text,now+MAP_TTL)).toBeNull();
    expect(readIncident(text,now-5001)).toBeNull();
    expect(readIncident(text,now+MAP_TTL-1)).not.toBeNull();
  });
  it("重複・局ごとの件数・全体の件数を制限する",()=>{
    let rows=[point];
    expect(addIncident(rows,{...point,lat:35},now)).toEqual([point]);
    for(let i=1;i<=400;i++){
      rows=addIncident(rows,{...point,src:1+Math.floor(i/20),nonce:i.toString(16).padStart(8,"0")},now);
      expect(rows.filter(r=>r.src===1+Math.floor(i/20)).length).toBeLessThanOrEqual(8);
    }
    expect(rows).toHaveLength(128);
    expect(addIncident(rows,point,now+MAP_TTL)).toHaveLength(0);
  });
  it("中継と受領証を区別して候補の期限を守る",()=>{
    expect(readStatus("ADMS|1|1234abcd|sent|2|1797902400",now)?.state).toBe("sent");
    expect(readStatus("ADMS|1|1234abcd|received|2|1797902400",now)?.hops).toBe(2);
    expect(readStatus("ADMS|1|1234abcd|received|12|1797902400",now)).toBeNull();
    expect(readStatus("ADMS|1|1234abcd|delivered|1|1797902400",now)).toBeNull();
    expect(readChoice("CHOICE|9|1|1797902400",now)?.dest).toBe(9);
    expect(readChoice("CHOICE|9|1|1797902400",now+45_000)).toBeNull();
  });
  it("BLEの上り下りを分け、暗号化した同一投稿にも別のIVを使う",async()=>{
    const pair=await pairMap(key,link);
    const a=await pair.seal(text);
    expect(a).not.toContain("ADMP|");
    expect(a).not.toBe(await pair.seal(text));
    expect(challenge()).toMatch(/^[0-9a-f]{32}$/);
    expect(newMapNonce()).toMatch(/^[a-f0-9]{8}$/);
    await expect(pair.open(a)).rejects.toThrow();
    await expect(pairMap(key,{...link,addr:2})).rejects.toThrow();
  });
});
