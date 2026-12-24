// Render the offline study, test intra-document navigation and local files.
// No device interfaces, external fetches or local web service.
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { chromium } from "playwright-core";

const file = resolve(process.argv[2] || "../adphone-pi/docs/field-study/guide.html");
const prefix = process.argv[3];
const opts = new Set(process.argv.slice(4));
const preview = opts.has("--preview");
const browser = await chromium.launch({channel:process.env.RECOVERY_BROWSER || "chrome", headless:true});
try {
  for (const width of [320,390,768,1366]) {
    const page = await browser.newPage({viewport:{width,height:844},offline:true});
    page.setDefaultTimeout(6000);
    const errors = [];
    page.on("pageerror", err=>errors.push(err.message));
    page.on("console", msg=>{if(msg.type()==="error") errors.push(msg.text());});
    page.on("request", r=>{if(!r.url().startsWith("file:")) errors.push("unexpected request");});
    const check = async (name, allowNetworkLinks=false)=>{
      const detail = await page.evaluate(()=>({
        width:document.documentElement.scrollWidth,
        anchors:Array.from(document.links, a=>[a.getAttribute("href"), a.href]),
        ids:Array.from(document.querySelectorAll("[id]"), n=>n.id),
        align:Array.from(document.querySelectorAll("table")).every(t=>
          Array.from(t.rows).every(r=>r.cells.length===t.rows[0].cells.length)),
        text:document.body.innerText
      }));
      assert.ok(detail.width<=width+1,"page is wider than viewport");
      assert.ok(detail.align,"table column mismatch");
      const ids=new Set(detail.ids);
      assert.equal(ids.size,detail.ids.length,"duplicate id");
      assert.doesNotMatch(detail.text, /__CHAPTERS__|__NAV__|\*\*|\]\(|�/);
      if(!preview)assert.doesNotMatch(detail.text,/集計中|入力待ち|置換予定/);
      for(const [raw, href] of detail.anchors) {
        if(raw.startsWith("#"))assert.ok(ids.has(decodeURIComponent(raw.slice(1))),raw);
        else if(raw.startsWith("https://"))assert.ok(allowNetworkLinks);
        else if(!(preview && raw.startsWith("results/"))) {
          assert.ok(href.startsWith("file:"),raw);
          assert.ok(existsSync(fileURLToPath(href)),raw);
        }
      }
      if(prefix && prefix!=="-")await page.screenshot({path:prefix+"-"+width+"-"+name+".png"});
      assert.deepEqual(errors,[]);
      console.log(width,name,detail.anchors.length,"links");
    };
    await page.goto(pathToFileURL(file).href);
    assert.equal(await page.locator("article").count(),7);
    assert.ok(await page.locator(".overflow table").count()>=18);
    assert.equal(await page.locator("td:not([data-label])").count(),0);
    if(width<=820) {
      const hidden = await page.locator(".overflow").evaluateAll(list=>list.filter(n=>n.scrollWidth>n.clientWidth+2).length);
      assert.equal(hidden,0);
    }
    await check("guide",true);
    for (const chapter of ["README","system","prior","protocol","methods","evaluation","reproduce"]) {
      await page.locator('nav a[href="#'+chapter+'"]').click();
      assert.equal(new URL(page.url()).hash,"#"+chapter);
      const y = await page.locator("#"+chapter).evaluate(n=>n.getBoundingClientRect().top);
      assert.ok(y>=-1 && y<100,chapter+" navigation");
      if(chapter==="system" && prefix && prefix!=="-")
        await page.screenshot({path:prefix+"-"+width+"-system.png"});
      if(chapter==="README" && prefix && prefix!=="-"){
        await page.locator("table").first().evaluate(t=>t.scrollIntoView({block:"start"}));
        await page.screenshot({path:prefix+"-"+width+"-table.png"});
      }
      await page.locator("#"+chapter+' footer a[href="#top"]').click();
    }
    if(opts.has("--home")) {
      await page.goto(new URL("../../../START.html",pathToFileURL(file)).href);
      await check("start");
      await page.locator('a[href$="#drill"]').click();
      await page.getByText("訓練",{exact:false}).first().waitFor({state:"visible"});
      assert.equal(new URL(page.url()).hash,"#drill");
    }
    assert.deepEqual(errors,[]);
    await page.close();
  }
} finally {
  await browser.close();
}
