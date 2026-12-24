// Local file or deployed synthetic page. Never request location or radio access.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";
const target=process.argv[2] || new URL("../dist/station-drill/index.html",import.meta.url).href;
const web=/^https?:/.test(target);
const errors=[];
const browser=await chromium.launch({channel:process.env.RECOVERY_BROWSER||"chrome",headless:true});
try {
  for (const [width,height] of [[320,568],[390,844],[430,932],[667,375],[820,1040],[1366,900]]) {
    const page=await browser.newPage({viewport:{width,height},hasTouch:true,isMobile:width<=667,locale:"ja-JP"});
    page.setDefaultTimeout(6500);
    page.on("pageerror",e=>errors.push(e.message));
    page.on("request",req=>{
      if(["fetch","xhr","websocket","media"].includes(req.resourceType()) && /\/gps\//.test(page.url()))
        errors.push("Unexpected request on the drill: "+req.resourceType());
    });
    await page.addInitScript(()=>{
      window.permissionsUsed=[];
      for(const k of ["bluetooth","geolocation","mediaDevices"])
        Object.defineProperty(navigator,k,{configurable:true,get(){window.permissionsUsed.push(k);return undefined;}});
      Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async text=>window.copied=text}});
    });
    const tap=key=>page.locator("#"+key).tap();
    const field=id=>page.locator("#"+id).innerText();
    const select=name=>page.locator("#scene").selectOption(name);
    const walk=async n=>{ for(let i=0;i<n;i++) await tap("step"); };
    const fits=async()=>assert.deepEqual(await page.evaluate(()=>{
      const offenders=[...document.querySelectorAll("button:not([hidden]),header,main,.map-top,.target,.legend,#map,.cue")].filter(el=>{
        const b=el.getBoundingClientRect();
        return b.left<-.5||b.right>innerWidth+.5;
      }).map(el=>el.id||el.className);
      return [document.documentElement.scrollWidth<=innerWidth,offenders];
    }),[true,[]]);
    await page.goto(target,{waitUntil:"domcontentloaded"});
    await page.waitForFunction(()=>document.querySelector("#headline")?.textContent?.includes("70 m"));
    await fits();
    const bottom=await page.locator("#probe").evaluate(b=>b.getBoundingClientRect().bottom);
    assert(bottom<=height+1,width+" first actions below fold: "+bottom);
    assert.equal(await field("rest"),"419 m");
    assert.equal(await page.locator("#scene option").count(),8);
    await tap("probe"); assert.match(await field("headline"),/発見できません/);
    await walk(3);await tap("probe");assert.match(await field("headline"),/相手局から応答/);
    await select("mobile");await walk(3);await tap("probe");assert.match(await field("headline"),/発見できません/);
    await tap("truth");assert.equal(await page.locator("#reveal>g").count(),2);await fits();
    await walk(3);await tap("probe");assert.match(await field("headline"),/相手局から応答/);
    await select("closed");assert.equal(await field("rest"),"452 m");await fits();
    await select("interrupted");await walk(3);await tap("probe");assert.match(await field("headline"),/応答なし/);
    for(const item of ["poor","old","offline"]){
      await select(item);assert.match(await field("count"),/^0局/);assert.equal(await page.locator("#cells rect").count(),0);
    }
    await tap("sendDemo"); await tap("measure"); await tap("cancel");assert.match(await field("count"),/^0局/);
    await tap("sendDemo"); await tap("measure"); await tap("qr");assert.match(await field("explain"),/手渡し/);
    await tap("slow");assert.match(await field("headline"),/手がかりなし/);
    await tap("normal");await tap("sendDemo");await tap("measure");await tap("group");
    await tap("play");await page.waitForFunction(()=>Number(document.querySelector("#timeline").value)>0);await tap("play");
    await tap("restart");assert.equal(await field("walked"),"0 m");
    if(web){
      await select("mobile");await tap("step");await tap("slow");await tap("copyLink");
      const copy=await page.evaluate(()=>window.copied);assert.match(copy,/\/gps\/?#mobile\/50\/1\/0$/);
      await page.goto(copy);await page.waitForFunction(()=>document.querySelector("#timeline").value==="50");
      assert.equal(await page.locator("#slow").getAttribute("aria-pressed"),"true");
    }
    await page.locator("#timeline").press("End");
    assert.equal(await field("rest"),"到着");assert(await page.locator("#step").isDisabled());
    assert.deepEqual(await page.evaluate(()=>window.permissionsUsed),[]);
    console.log(width,height,"OK",Math.ceil(bottom));
    await page.close();
  }
  if(web){
    const root=new URL("/",target);
    const page=await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
    await page.goto(root.href,{waitUntil:"domcontentloaded"});
    await page.waitForFunction(()=>document.querySelector("#scenario")?.options.length===40);
    await page.locator("#gpsTrial").tap();
    await page.waitForFunction(()=>document.querySelector("#headline")?.textContent?.includes("70 m"));
    await page.locator("#parent").tap();
    await page.waitForFunction(()=>document.querySelector("#scenario")?.options.length===40);
    console.log("Existing 40-case simulation and navigation OK");
  }
  assert.deepEqual(errors,[]);
} finally { await browser.close(); }
