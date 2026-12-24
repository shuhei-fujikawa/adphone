import {it,describe,expect} from "vitest";
import {readAtlas} from "./localAtlas";

const line=[[135,35],[135.001,35]];
function sample(coordinates:unknown,highway="primary",name="県道",type="LineString"){
  return JSON.stringify({type:"FeatureCollection",features:[
    {geometry:{type,coordinates},properties:{highway,name,secret:"unused"}},
  ]});
}
describe("手元のOSM道路の表示",()=>{
  it("追加ファイルの道路だけを独立した索引で読み込む",()=>{
    const region=readAtlas(sample(line));
    expect(region.count).toBe(1);
    expect(region.roads.near(region.center,100)[0].road).toEqual("県道");
    expect(region.roads.near({lat:26.59,lng:127.98},500)).toHaveLength(0);
    expect(JSON.stringify(region)).not.toContain("unused");
  });
  it("複数の道路を勝手に接続しない",()=>{
    const r=readAtlas(sample([line,[[135,35.1],[135,35.101]]],"primary","1","MultiLineString"));
    expect(r.count).toBe(2);
    expect(r.roads.near({lat:35.05,lng:135},200)).toHaveLength(0);
  });
  it("道路以外や異常な座標は表示しない",()=>{
    for(const bad of ["{}",sample([[0,0],[5,10]]),sample([[181,35],line[1]]),
       sample(line,"construction"),sample([[null,null],line[1]]),sample(line,"")])
      expect(()=>readAtlas(bad)).toThrow();
    const r=readAtlas(sample(line,"primary","<img src=x>"));
    expect(r.roads.near(r.center,100)[0].road).toBe("");
  });
});
