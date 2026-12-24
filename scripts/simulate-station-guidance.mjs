// Synthetic station observations on saved roads. Never contact real phones or read GPS.
import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import { now, distance, onPath, shift, stationOnRoute, captureStation, encodeStation, decodeStation,
  recordStation, STATION_TTL, hintLifetime, sampleRoutes, random } from "./station-sample.mjs";

const seed = Number(process.argv[2] ?? 20261222);
const routes = sampleRoutes(seed);
const scenarios = [
  {name:"still",fresh:true},
  {name:"stillUpdate",updates:true},
  {name:"walking",moving:true,fresh:true},
  {name:"walkingOld",moving:true},
  {name:"walkingUpdate",moving:true,updates:true},
  {name:"slowUpdate",moving:true,updates:true,speed:.6},
  {name:"loss60",moving:true,updates:true,loss:.6},
  {name:"noReception",moving:true,updates:true,loss:1},
  {name:"expired",expired:true},
  {name:"poorFix",poor:true},
  {name:"blocked",blocked:true},
];
const table=[];
for (const scenario of scenarios) {
  const speed=scenario.speed??1;
  const totals=[15,30,50].map(radius=>({case:scenario.name,seed,routes:routes.length,radius,
    walks:0,records:0,hints:0,expiredAtCheck:0,randomNear:0,guidedNear:0,indicatedNear:0,anyInStretch:0}));
  for (let walk=0;walk<routes.length*40;walk++) {
    const route=routes[walk%routes.length], rng=random(seed+Math.imul(2654435761,walk+1));
    const end=Math.min(240,route.length);
    const baseline=rng()*end;
    // Identical latent stations, motions, sample offsets and loss draws in every pair.
    // Three potential observers report from near the first 240 m of this road.
    const stations=[], records=[];
    for (let i=0;i<3;i++) {
      const station=10+i;
      const origin=rng()*end, direction=rng()<.5?-1:1;
      const age=(scenario.fresh?2:122)+Math.floor(rng()*100), a=rng()*2*Math.PI, radius=rng()*70;
      const posAt=t=>{
        const along=origin+direction*(scenario.moving?t:0);
        const foot=onPath(route.path,Math.max(0,Math.min(along,route.length)));
        // Once a simulated walker reaches a route endpoint they keep moving off the test stretch.
        return shift(foot,radius*Math.cos(a)+Math.min(0,along)+Math.max(0,along-route.length),radius*Math.sin(a));
      };
      stations.push(posAt);
      for(const offset of [0,120]) {
        const bleAngle=rng()*2*Math.PI, gpsAngle=rng()*2*Math.PI, loss=rng();
        const size=5+rng()*20, ble=rng()*10;
        const at=now-(age-offset+(scenario.expired?240:0))*1000;
        const phone=shift(posAt(offset),ble*Math.cos(bleAngle),ble*Math.sin(bleAngle));
        const fix={...shift(phone,size*Math.cos(gpsAngle),size*Math.sin(gpsAngle)),accuracy:scenario.poor?65:size,source:"gps",at};
        const link={gateway:{addr:station},connection:"connected",session:1,sampledAt:at};
        const draft=captureStation(link,fix,at-1000,at+500);
        if (!draft || loss < (scenario.loss??0) || (offset && !scenario.updates)) continue;
        const text=encodeStation(draft,(station*1000+offset).toString(16).padStart(8,"0"),at+500);
        assert(text);
        const received=decodeStation(text,now,"mesh",station);
        if (received) records.push(received);
      }
      stations[i]={at:posAt,age};
    }
    let observations=[];
    for(const row of records.reverse()) observations=recordStation(observations,row,now);
    const blocks=scenario.blocked?observations.map(r=>({...r,radius:10,label:"仮の規制"})):[];
    const hint=stationOnRoute(route,observations,[],blocks,now,undefined,speed<1);
    if (scenario.expired || scenario.blocked || scenario.poor || scenario.loss===1) assert.equal(hint,null);
    // Compare one idealised check at a uniform point with one in the indicated stretch.
    // No hint uses the exact same baseline point. No changes to the route itself.
    let check=baseline, expired=false, stretch=Infinity;
    const proximity=(m,i)=>{
      const s=stations[i], t=(route.startGap+m)/speed;
      return distance(onPath(route.path,m),s.at(s.age+t));
    };
    if(hint) {
      const remaining=(hintLifetime(hint.station)-now+hint.station.at)/1000*speed-route.startGap;
      const last=Math.min(hint.end,remaining,end);
      assert(hint.offset<last && hint.offset>=0);
      check=(hint.offset+last)*.5;
      expired=(now-hint.station.at)/1000+(route.startGap+check)/speed>=STATION_TTL/1000;
      for(let m=hint.offset;m<=last;m+=2) {
        if((now-hint.station.at)/1000+(route.startGap+m)/speed>=STATION_TTL/1000) break;
        stretch=Math.min(stretch,proximity(m,hint.station.station-10));
      }
    }
    const baseGap=Math.min(...stations.map((_,i)=>proximity(baseline,i)));
    const guidedGap=expired ? Infinity : Math.min(...stations.map((_,i)=>proximity(check,i)));
    const matchGap=hint&&!expired ? proximity(check,hint.station.station-10) : Infinity;
    for(const row of totals) {
      row.walks++; row.records+=observations.length; row.hints+=Number(!!hint);
      row.expiredAtCheck+=Number(expired); row.randomNear+=Number(baseGap<=row.radius);
      row.guidedNear+=Number(guidedGap<=row.radius); row.indicatedNear+=Number(matchGap<=row.radius);
      row.anyInStretch+=Number(stretch<=row.radius);
    }
  }
  table.push(...totals);
}
const keys=Object.keys(table[0]);
const csv=[keys.join(","), ...table.map(r=>keys.map(k=>r[k]).join(","))].join("\n")+"\n";
await writeFile(process.argv[3] ?? "dist/station-walk.csv",csv);
console.log("Sampling",routes.length,"saved walking routes, 40 trials each. One virtual check per run.");
console.table(table.filter(r=>r.radius===30).map(({case:scenario,walks,hints,randomNear,guidedNear,indicatedNear,expiredAtCheck})=>
  ({scenario,walks,hints,randomNear,guidedNear,indicatedNear,expiredAtCheck})));
console.log("Distance model only. No BLE connection, delivery, actual radio range or road safety is certified.");
