// Static training build. Uses only synthetic radio traces and the bundled map.
import {build} from "esbuild";
import {mkdir, readFile, writeFile} from "node:fs/promises";
import path from "node:path";
import {fileURLToPath} from "node:url";
const root=fileURLToPath(new URL("..",import.meta.url));
const out=path.join(root,"dist/lpwa");
const source=path.join(root,"recovery/lpwa");
// A small extract for the local-file exercise. Preserve complete road
// geometries and the source tags, and never query online map services.
const network=JSON.parse(await readFile(path.join(root,"assets/roads_all.json"),"utf8"));
const offset=([x,y])=>Math.hypot((x-139.703)*90200,(y-35.661)*111195);
const place=f=>{
  const [[x,y],[a,b]]=f.geometry.coordinates;
  return offset([(x+a)/2,(y+b)/2]);
};
const example=network.features.filter(f=>f.properties?.highway && f.geometry?.type==="LineString" &&
    f.geometry.coordinates.length>1 && f.geometry.coordinates.every(p=>offset(p)<270))
    .sort((a,b)=>place(a)-place(b));
if(example.length<10)throw Error("missing training roads");
const geojson=JSON.stringify({type:"FeatureCollection",name:"渋谷周辺・防災地図の表示訓練用",
  attribution:"© OpenStreetMap contributors https://www.openstreetmap.org/copyright",
  license:"ODbL 1.0 https://opendatacommons.org/licenses/odbl/1-0/",features:example})+"\n";
const csv=await readFile(process.argv[2] || path.join(root,"assets/recovery/lpwa-results.csv"),"utf8");
const cap=await readFile(process.argv[3] || path.join(root,"assets/recovery/lpwa-capacity.csv"),"utf8");
const routes=await readFile(process.argv[4] || path.join(root,"assets/recovery/lpwa-distance.csv"),"utf8");
function parse(source,limits) {
const [header,...rows]=source.trim().split(/\r?\n/);
const columns=header.split(",");
if(!columns.includes("shortest")||!columns.includes("peak60_s")) throw Error("use sim.map_trial output");
if(!rows.length || columns.includes("budget60")!==limits)throw Error("incomplete study");
return rows.map(row=>{
  const cells=row.split(",");
  if(cells.length!==columns.length || !cells.every((v,i)=>i<2?/^[a-z0-9]+$/.test(v):/^\d+(\.\d+)?$/.test(v)))
    throw Error("expected a numeric or scenario field");
  const r=Object.fromEntries(columns.map((c,i)=>[c,i<2?cells[i]:Number(cells[i])]));
  if ((r.mode!=="group" && r.all_addr!==0) || r.max_raw>193 || r.ack180>r.directed180 ||
      r.directed180>r.desk180 || r.desk180>r.posts || r.receivers60>r.receivers180 || r.receivers180>r.receivers ||
      r.receivers>r.nodes-(r.posts===1?1:0) || r.switched>r.posts || r.all_pairs>r.receivers ||
      (limits && r.peak_bytes60>r.budget60)) throw Error("invalid audit");
  return r;
});
}
const data=parse(csv,false),budgets=parse(cap,true);
// Every time below uses the same single signed report and the same listening
// population. Never silently discard the radios that missed that report.
const timed=data.filter(r=>r.posts===1 && r.sf===7 && r.radius===200 && ["lean","invited"].includes(r.mode));
let reach="";
if(timed.some(r=>r.mode==="invited")){
  reach=await readFile(process.argv[6] || path.join(root,"assets/recovery/lpwa-reach.csv"),"utf8");
  const [head,...lines]=reach.trim().split(/\r?\n/);
  if(head!=="case,mode,seed,sf,radius,interval,listeners,n60,n180,n300,n600,n899,t50_s,t90_s,t99_s,t100_s")
    throw Error("first reception columns");
  const fields=head.split(",");
  for(const line of lines){
    const cells=line.split(",");
    if(cells.length!==fields.length || !cells.every((v,i)=>i<2?/^[a-z0-9]+$/.test(v):
      (i>=12&&v==="")||/^\d+$/.test(v)))throw Error("bad timing data");
    const item=Object.fromEntries(fields.map((k,i)=>[k,i<2?cells[i]:cells[i]===""?null:Number(cells[i])]));
    const trial=timed.find(r=>fields.slice(0,6).every(k=>item[k]===r[k]));
    if(!trial||trial.timing||item.listeners!==trial.nodes-1||item.n60!==trial.receivers60||
       item.n180!==trial.receivers180||item.n899!==trial.receivers||
       !(item.n180<=item.n300&&item.n300<=item.n600&&item.n600<=item.n899))throw Error("inconsistent timing counts");
    let prev=0;
    for(const pct of [50,90,99,100]){
      const sec=item["t"+pct+"_s"], needed=Math.ceil(item.listeners*pct/100);
      if((sec===null)!==(item.n899<needed) || (sec!==null && (sec<prev || sec>899)) ||
          [60,180,300,600,899].some(t=>(sec!==null&&sec<=t)!==(item["n"+t]>=needed)))
        throw Error("inconsistent reception times");
      prev=sec??Infinity;
    }
    trial.timing=item;
  }
  if(timed.some(t=>!t.timing))throw Error("missing reception times");
}
const wards=data.filter(r=>r.case==="wards4096");
let splits="";
if(wards.length){
  splits=await readFile(process.argv[5] || path.join(root,"assets/recovery/lpwa-wards.csv"),"utf8");
  const [head,...lines]=splits.trim().split(/\r?\n/);
  if(head!=="case,mode,seed,sf,radius,interval,walkers,posts,switched,desk180,directed180,ack180")
    throw Error("cohort columns");
  const fields=head.split(",");
  for(const line of lines){
    const cells=line.split(",");
    if(cells.length!==fields.length || !cells.every((v,i)=>i<2||i===6?/^[a-z0-9]+$/.test(v):/^\d+$/.test(v)))
      throw Error("bad cohort record");
    const item=Object.fromEntries(fields.map((k,i)=>[k,i<2||i===6?cells[i]:Number(cells[i])]));
    const r=wards.find(row=>fields.slice(0,6).every(k=>row[k]===item[k]));
    if(!r || !["local","city"].includes(item.walkers) || r.walkers?.[item.walkers] || !item.posts ||
      item.switched>item.posts || item.desk180>item.posts || item.directed180>item.desk180 || item.ack180>item.directed180)
      throw Error("bad ward totals");
    r.walkers={...r.walkers,[item.walkers]:item};
  }
  for(const row of wards){
    const {local,city}=row.walkers||{};
    if(!local || !city || fields.slice(7).some(k=>local[k]+city[k]!==row[k]))
      throw Error("ward breakdown disagrees with overall trial");
  }
}
const [labels,...records]=routes.trim().split(/\r?\n/);
const fields=labels.split(",");
const audited=new Map();
const routeKey=r=>[r.case,r.mode,r.seed,r.sf,r.radius].join("-");
for(const line of records) {
  const cells=line.split(",");
  if(cells.length!==fields.length)throw Error("route audit columns");
  const r=Object.fromEntries(fields.map((c,i)=>[c,cells[i]]));
  const k=routeKey(r);
  if(!audited.has(k))audited.set(k,{total:0,compared:0,links:0,meters:0,added:0,length:0});
  const a=audited.get(k);
  if(!/^\d+(-\d+)+$/.test(r.path) || Number(r.links)!==r.path.split("-").length-1 || !Number.isFinite(+r.moving_m))
    throw Error("invalid distance record");
  a.total++;
  a.length+=Number(r.moving_m);
  if(r.optimal_links!=="") {
    a.compared++;
    a.links+=Number(+r.optimal_links===+r.links);
    a.meters+=Number(+r.excess_m===0);
    a.added+=Number(r.excess_m);
  }
}
for(const [k,a] of audited){
  const row=data.find(r=>routeKey(r)===k);
  if(!row||row.directed180!==a.total||!Number.isFinite(a.added))throw Error("unmatched route audit "+k);
  row.distance=a;
}
const result=await build({
  entryPoints:[path.join(source,"Demo.jsx")],bundle:true,write:false,metafile:true,minify:true,
  legalComments:"inline",platform:"browser",target:["es2020"],alias:{"react-native":"react-native-web"},
  resolveExtensions:[".web.tsx",".web.ts",".web.js",".tsx",".ts",".js",".jsx",".json"],
  define:{__DEV__:"false","process.env.NODE_ENV":'"production"',__TRIALS__:JSON.stringify(data),
    __BUDGETS__:JSON.stringify(budgets),__TRAINING_ROADS__:JSON.stringify(geojson)}
});
if(Object.keys(result.metafile.inputs).some(name=>/browserRadio|browser\.tsx|StationScanner|useIncidentMap|ble2\.ts|bleProtocol\.ts/.test(name)))
  throw Error("hardware code in public bundle");
const code=result.outputFiles[0].text.replace(/<\/script/gi,"<\\/script");
const css=(await readFile(path.join(source,"style.css"),"utf8")).replace(/\r\n/g,"\n");
const html=`<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#00685c">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';script-src 'unsafe-inline';style-src 'unsafe-inline';img-src data:;connect-src 'none';media-src 'none';base-uri 'none';form-action 'none';object-src 'none'">
<title>アドフォン｜LPWA防災マップ訓練</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='9' fill='%2300685c'/%3E%3Ccircle cx='16' cy='16' r='8' fill='none' stroke='white' stroke-width='2'/%3E%3Ccircle cx='16' cy='16' r='3' fill='white'/%3E%3C/svg%3E">
<style>${css}</style>
</head><body><div id="demo"><noscript>操作するにはJavaScriptが必要です。</noscript></div><script>${code}</script></body></html>`;
await mkdir(out,{recursive:true});
await writeFile(path.join(out,"index.html"),html);
await writeFile(path.join(out,"shibuya.geojson"),geojson);
await writeFile(path.join(out,"results.csv"),csv.trim().replace(/\r\n/g,"\n")+"\n");
await writeFile(path.join(out,"capacity.csv"),cap.trim().replace(/\r\n/g,"\n")+"\n");
await writeFile(path.join(out,"distance.csv"),routes.trim().replace(/\r\n/g,"\n")+"\n");
if(splits)await writeFile(path.join(out,"wards.csv"),splits.trim().replace(/\r\n/g,"\n")+"\n");
if(reach)await writeFile(path.join(out,"reach.csv"),reach.trim().replace(/\r\n/g,"\n")+"\n");
console.log("dist/lpwa/index.html",Buffer.byteLength(html),"bytes, trials",data.length,"capacity",budgets.length);
