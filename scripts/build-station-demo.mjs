// A synthetic, public drill. Strip the real data imports at bundle time.
// Never include the live Bluetooth, camera or geolocation adapters in this HTML.
import { build } from "esbuild";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { resolve, join } from "node:path";
import { strict as assert } from "node:assert";
const source=resolve("recovery/sim");
const read=async f=>(await readFile(join(source,f),"utf8")).replace(/\r\n?/g,"\n");
const output=resolve("dist/station-drill");
const bundle=await build({
  entryPoints:[join(source,"page.ts")],bundle:true,minify:true,write:false,platform:"browser",target:"es2020",
  metafile:true,plugins:[{name:"no-real-map",setup(b){
    b.onLoad({filter:/[\\/]assets[\\/](recovery[\\/]nago|roads_all)\.json$/},()=>({
      contents:'{"sites":[],"features":[],"accessed":""}',loader:"json"
    }));
  }}],
});
const script=bundle.outputFiles[0].text;
const [styles,map]=await Promise.all([read("page.css"),read("streets.svg")]);
// Keep the published line breaks independent of editors trimming trailing blank lines.
const html=(await read("index.html")).trimEnd().replace("/*CSS*/",()=>styles.trimEnd()+"\n\n")
  .replace("<!--STREETS-->",()=>map).replace("/*SCRIPT*/",()=>script.replace(/<\/script/gi,"<\\/script"))+"\n\n";
assert(!/geolocation|watchPosition|mediaDevices|localStorage|sessionStorage|navigator\.bluetooth|fetch\(|XMLHttpRequest|WebSocket|document\.cookie|<script [^>]*src=/i.test(html));
assert(!script.includes("名護市役所"));
assert(Buffer.byteLength(html)<125000);
await mkdir(output,{recursive:true});
await writeFile(join(output,"index.html"),html);
console.log("dist/station-drill/index.html",Buffer.byteLength(html),"bytes, synthetic only");

// Optional integration with the existing static public 40-scenario replay.
// No live-mode page, real map or result logs go into its public directory.
if (process.argv.length > 2) {
  assert(process.argv.length===4 && process.argv[2]==="--site","--site PATH_TO_REPLAY_DIST");
  const root=resolve(process.argv[3]), page=join(root,"index.html");
  const replay=await readFile(page,"utf8");
  assert(replay.includes("<h1>広域通信シミュレーション</h1>") && replay.includes('id="quickPlay"'));
  const link='<a id="gpsTrial" href="./gps/" style="display:flex;align-items:center;justify-content:center;gap:8px;min-height:44px;padding:8px 12px;border:1px solid #98c7c2;background:#e0f5ef;color:#065c56;border-radius:12px;font-weight:700;font-size:1rem;text-decoration:underline;text-underline-offset:4px">GPS共有と避難の訓練を開く</a>';
  const target='<section class="lead">';
  assert(replay.includes(target));
  const combined=replay.includes('id="gpsTrial"') ? replay.replace(/<a id="gpsTrial" [^>]*>[^<]*<\/a>/,link)
    :replay.replace(target,link+(replay.includes("\r\n")?"\r\n":"\n")+target);
  assert(combined.includes(link));
  await mkdir(join(root,"gps"),{recursive:true});
  await writeFile(join(root,"gps","index.html"),html);
  if(combined!==replay) await writeFile(page,combined);
  console.log("Updated replay navigation and gps/index.html");
}
