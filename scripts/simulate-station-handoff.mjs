// The route planner only sees a coarse, unverified handoff. The evaluator
// separately projects a hypothetical phone-to-radio link along that route.
// Emit no coordinates, station codes or phone identifiers.
import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import { now, random, sampleRoutes, distance, onPath, shift, stationOnRoute, hintLifetime,
  captureStation, encodeStation, decodeStation, recordStation } from "./station-sample.mjs";

const radius = 25, setup = 8, windowSec = 60, perRoad = 8;
const seeds = process.argv.slice(3).map(Number);
if (!seeds.length) seeds.push(7321, 19007);
assert(new Set(seeds).size === seeds.length && seeds.every(n=>Number.isSafeInteger(n) && n>0 && n<100000));
const fields = ["sample","trial","speed","mode","hint","age","dx","dy","check","contact"];
const rows = [];
for (const seed of seeds) {
  const routes = sampleRoutes(seed);
  assert.equal(routes.length,80);
  for (const [ri,route] of routes.entries()) {
    const runs = Array.from({length:perRoad}, (_,j)=>{
      const id=ri*perRoad+j, rng=random(Math.imul(seed,2654435761)+Math.imul(id+1,2246822519));
      // An observer came back from the station and handed over a code.
      // Model 30-94 m of road at 1.2 m/s, plus 4-11 s for the handoff.
      const along=30+rng()*64, age=Math.ceil((along+route.startGap)/1.2)+4+Math.floor(rng()*8);
      const observed=onPath(route.path,along);
      const bleAngle=rng()*Math.PI*2, gpsAngle=rng()*Math.PI*2;
      const ble=rng()*10, error=5+rng()*20, theta=rng()*Math.PI*2;
      const phone=shift(observed,ble*Math.cos(bleAngle),ble*Math.sin(bleAngle));
      const at=now-1000*age;
      const fix={...shift(phone,error*Math.cos(gpsAngle),error*Math.sin(gpsAngle)),
        at,source:"gps",accuracy:error};
      const link={gateway:{addr:1},connection:"connected",session:1,sampledAt:at};
      const draft=captureStation(link,fix,at-1000,at+500);
      assert(draft);
      const code=encodeStation(draft,id.toString(16).padStart(8,"0"),at+500);
      assert(code);
      const decoded=decodeStation(code,now,"code");
      assert(decoded);
      const hint=stationOnRoute(route,recordStation([],decoded,now),[],[],now);
      const uniform=Math.floor(rng()*121);
      const latest=hintLifetime(decoded)/1000-age-route.startGap;
      const guided=hint ? Math.round((hint.offset+Math.min(hint.end,latest,120))*.5) : uniform;
      if (hint) assert(guided<latest && guided>=0);
      return {id,age,theta,observed,uniform,guided,hint:Number(Boolean(hint))};
    });
    // Rotate each check distance to a different trial on exactly this road.
    // This preserves the time distribution but removes the matching location.
    for (const [j,r] of runs.entries()) {
      const checks={guided:r.guided,matched:runs[(j+1)%perRoad].guided,uniform:r.uniform,entry:0};
      for (const speed of [0,.5,1]) {
        const dx=Number((Math.cos(r.theta)*speed).toFixed(6));
        const dy=Number((Math.sin(r.theta)*speed).toFixed(6));
        for(const [mode,offset] of Object.entries(checks)) {
          const check=Number((route.startGap+offset).toFixed(6));
          let contact=-1;
          // Both parties keep moving. Once the BLE link breaks, never treat a
          // later receipt retained on the radio as visible to this phone.
          for(let sec=0;sec<=setup+windowSec;++sec) {
            const elapsed=r.age+check+sec;
            const radio=shift(r.observed,dx*elapsed,dy*elapsed);
            const user=onPath(route.path,offset+sec);
            if (distance(user,radio)>radius) break;
            contact=sec;
          }
          rows.push([seed,r.id,speed,mode,r.hint,r.age,dx,dy,check,contact]);
        }
      }
    }
  }
  console.log("Handoff sample",seed,routes.length,"roads ×",perRoad,"trials per condition");
}
await writeFile(process.argv[2] || "dist/station-handoff.csv",
  [fields,...rows].map(row=>row.join(",")).join("\n")+"\n");
console.log(rows.length,"rows. Synthetic 25 m BLE range and 8 s setup. No physical radios.");
