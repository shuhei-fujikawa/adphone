// Artificial street grid. One canvas unit is about one metre. The same
// production observation and routing functions run without device APIs.
import { ageMs, distance, METRES, onPath, type Point } from "../geo";
import { Streets } from "../roads";
import { plan, type Block, type Site } from "../route";
import { captureStation, decodeStation, encodeStation, recordStation, recentStations, STATION_CELL,
  type StationRecord } from "../station";
import { stationOnRoute, SLOW_METRES_SEC, WALK_METRES_SEC } from "../stationRoute";

export const epoch=1800000000000;
export const scenes={
  local:"共有あり", mobile:"局が移動", offline:"共有なし", closed:"通行止め",
  interrupted:"中継が途絶", old:"4分前の記録", poor:"GPSの誤差大", code:"QRで受け取り",
};
export type Scene=keyof typeof scenes;
export const xy=(x:number,y:number):Point=>({lng:STATION_CELL/2+(x-166)/METRES,lat:STATION_CELL/2+(208-y)/METRES});
export const coords=(p:Point)=>({x:166+(p.lng-STATION_CELL/2)*METRES,y:208-(p.lat-STATION_CELL/2)*METRES});
export const lines=[
  [[48,252],[91,252],[135,208],[166,208],[197,208],[249,156],[267,138],[307,138],[323,138],[364,97],[364,58]],
  [[91,252],[91,157],[134,114],[207,114],[248,73],[306,73],[321,58],[364,58]],
  [[166,208],[166,157],[166,114],[166,73],[166,39]],
];
// Alternate and primary escape paths share junctions. Mobile #17 can leave the
// chosen road. Intersecting strokes do not create any extra shortcuts.
function roads() {
  const paths=lines.map(r=>r.map(([x,y])=>xy(x,y)));
  return new Streets(paths.map(path=>({geometry:{type:"LineString",coordinates:path.map(p=>[p.lng,p.lat])},
    properties:{highway:"residential"}})));
}
const data=roads();
const start={...xy(48,252),accuracy:6,source:"drill" as const,at:epoch};
const goal:Site={...xy(364,58),address:"訓練用の街",name:"高台の広場",hazards:[4],note:""};
export const closure: Block={...xy(183,208),radius:23,label:"訓練用の通行止め"};
export function itinerary(scene:Scene) {
  const blocks=scene==="closed"?[closure]:[];
  const route=plan(start,4,blocks,epoch,false,[goal],data).routes[0];
  if(!route) throw Error("Training street graph is disconnected");
  return {blocks,route};
}
export function radiosAt(scene:Scene,t:number) {
  return [
    {station:17,place:xy(166,208-(scene==="mobile"?Math.min(158,t):0))},
    {station:21,place:xy(307,138)},
  ];
}
// A known synthetic input schedule. Each observation represents one independent,
// manually confirmed report, never an automatic sharing timer on a real phone.
export function samples(scene:Scene, t:number) {
  const now=epoch+1000*t;
  let rows:StationRecord[]=[];
  for (const [sec,station] of [[0,17],[120,17],[180,21],[300,21]]) {
    if(sec>t || ((scene==="old"||scene==="code") && sec>0)) continue;
    const at=epoch+1000*(sec-(scene==="old"?240:0));
    const p=radiosAt(scene,sec).find(r=>r.station===station)!.place;
    const phone={...p,source:"gps" as const,at,accuracy:scene==="poor"?62:9};
    const link={gateway:{addr:station},connection:"connected" as const,session:2,sampledAt:at};
    const draft=captureStation(link,phone,at-15000,at,scene==="interrupted"?0:at);
    if(!draft || scene==="offline")continue;
    const message=encodeStation(draft,(sec+1).toString(16).padStart(8,"0"),at);
    if(!message)continue;
    const r=decodeStation(message,now,scene==="code"?"code":"mesh",station);
    if(r)rows=recordStation(rows,r,now);
  }
  return recentStations(rows,now);
}
export function frame(scene:Scene, metres:number, slow=false) {
  const {route,blocks}=itinerary(scene);
  const step=Math.max(0,Math.min(metres,route.length));
  const speed=slow?SLOW_METRES_SEC:WALK_METRES_SEC;
  const seconds=Math.round(step/speed);
  const now=epoch+seconds*1000, pos=onPath(route.path,step);
  const rows=samples(scene,seconds);
  const remaining={...route,path:[pos],length:route.length-step};
  let length=0;
  for(let i=1;i<route.path.length;i++) {
    length+=distance(route.path[i-1],route.path[i]);
    if(length>step+.001) remaining.path.push(route.path[i]);
  }
  const hint=stationOnRoute(remaining,rows,[],blocks,now,undefined,slow);
  const stations=radiosAt(scene,seconds);
  const near=stations.find(r=>distance(r.place,pos)<=25);
  return {route,blocks,pos,step,remaining,hint,stations,near,rows,seconds,
    age:hint?Math.floor(ageMs(hint.station.at,now)/1000):null};
}
