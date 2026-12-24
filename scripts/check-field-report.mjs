// Exercise only our local, offline experiment report. No web service is started.
import assert from "node:assert/strict";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "playwright-core";

const input=resolve(process.argv[2] || "../adphone-pi/docs/field-study/results/index.html");
const prefix=process.argv[3];
const browser=await chromium.launch({ channel:process.env.RECOVERY_BROWSER || "chrome", headless:true });
try {
  for (const width of [390,1280,320]) {
    const p=await browser.newPage({ viewport:{width,height:844}, offline:true });
    const errors=[];
    p.setDefaultTimeout(10000);
    p.on("pageerror",e=>errors.push(e.message));
    p.on("console",e=>{ if(e.type()==="error") errors.push(e.text()) });
    p.on("request",r=>{ if(!r.url().startsWith("file:")) errors.push("unexpected network request") });
    await p.goto(pathToFileURL(input).href);
    assert.equal(await p.locator("#tabs button").count(),7);
    assert.ok(await p.locator("#tabs button").evaluateAll(btns=>btns.every(b=>{
      const r=b.getBoundingClientRect();
      return r.left>=0 && r.right<=window.innerWidth+1 && b.scrollWidth<=b.clientWidth+1;
    })));
    const check=async()=>{
      assert.deepEqual(errors,[]);
      assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth <= window.innerWidth+1),true);
      assert.doesNotMatch(await p.locator("main").innerText(),/NaN|undefined|Infinity|__ADREN|\[object/);
    };
    const snap=async name=>{
      await check();
      if(prefix)await p.screenshot({path:prefix+"-"+width+"-"+name+".png"});
    };
    await snap("city");
    const vals=async id=>p.locator("#"+id+" option").evaluateAll(opts=>opts.map(x=>x.value));
    assert.equal(await p.locator("#case").inputValue(),"wards10000");
    assert.match(await p.locator(".card").first().innerText(),/3,000/);
    assert.equal((await vals("trial")).length,3);
    await p.selectOption("#filter","relay");
    assert.ok(await p.locator(".chain li").count()>=3);
    await p.locator("#facts summary").click();
    assert.equal(await p.locator("#facts tbody tr").count(),3);
    await check();
    await p.locator("#nextPost").click();
    const before=await p.locator("#facts h3").innerText();
    await p.locator("#prevPost").click();
    assert.notEqual(before,await p.locator("#facts h3").innerText());
    await p.selectOption("#filter","missing");
    assert.match(await p.locator("#facts").innerText(),/未受信/);
    assert.equal(await p.locator(".chain li").count(),0);
    await p.selectOption("#trial",{index:2});
    await check();
    await p.selectOption("#profile","9-200-4096-107");
    assert.equal((await vals("trial")).length,1);
    assert.match(await p.locator(".card").first().innerText(),/754.*1,000/);
    await p.selectOption("#mode","dispatch_choice");
    assert.match(await p.locator(".call").innerText(),/187/);
    assert.match(await p.locator(".card").first().innerText(),/921.*1,000/);
    await p.selectOption("#filter","changed");
    assert.match(await p.locator("#facts").innerText(),/別の受付を承認/);
    await p.locator("#inspection").scrollIntoViewIfNeeded();
    await snap("post");
    await p.evaluate(()=>window.scrollTo(0,0));
    let options=0;
    for(const name of await vals("case")) {
      await p.selectOption("#case",name);
      for(const profile of await vals("profile")) {
        await p.selectOption("#profile",profile);
        for(const mode of await vals("mode")){
          await p.selectOption("#mode",mode);
          const runCount=(await vals("trial")).length;
          assert.equal(runCount,profile.endsWith("-107")?1:3);
          const hasDistrict=name.endsWith("10000")&&runCount===3;
          assert.equal(await p.locator("#districtCoverage").count(),Number(hasDistrict));
          if(hasDistrict && name==="wards10000" && mode==="dispatch"){
            const district=await p.locator("#districtCoverage").innerText();
            assert.match(district,/171.*1,531/);
            assert.match(district,/241.*1,531/);
          }
          await p.selectOption("#trial",{index:runCount-1});
          await p.selectOption("#filter","all");
          await p.selectOption("#pick",{index:(await vals("pick")).length-1});
          assert.match(await p.locator("#facts h3").innerText(),/投稿/);
          await check();
          options++;
        }
      }
    }
    await p.selectOption("#case","city1000");
    await p.selectOption("#profile","9-200-512");
    await p.selectOption("#mode","community");
    assert.match(await p.locator(".card").nth(2).innerText(),/562.*3,000/);
    await p.locator('[data-mode="dispatch"]').click();
    assert.equal(await p.locator("#mode").inputValue(),"dispatch");
    const tab=async id=>p.locator('[data-tab="'+id+'"]').click();
    await tab("fixed");
    for(const name of await vals("fixedCase")){
      await p.selectOption("#fixedCase",name);
      const handoffs=await p.locator("#searchComparison tbody tr").evaluateAll(lines=>
        lines.map(tr=>Array.from(tr.cells,td=>td.textContent.trim())));
      assert.equal(handoffs.length,2);
      assert.equal(handoffs[0][1],"0");
      assert.ok(Number(handoffs[1][1])>0);
      assert.equal(Number(handoffs[1][2])-Number(handoffs[0][2]),
                   Number(handoffs[1][4])-Number(handoffs[1][5]));
      for(const method of await vals("fixedMode")){
        await p.selectOption("#fixedMode",method);
        for(const interval of await vals("fixedInterval")){
          await p.selectOption("#fixedInterval",interval);
          assert.equal(await p.locator("#targetCards .barrow").count(),4);
          assert.equal(await p.locator("#targetAll tbody tr").count(),9);
          assert.equal(await p.locator("#targetTrials tbody tr").count(),3);
          const row=await p.locator("#targetAll .picked td").allTextContents();
          assert.equal(row[1],interval);
          if (method==="dispatch_distances" && interval==="240"){
            assert.equal(row[2],handoffs[0][2]);
            assert.equal(row[3],handoffs[0][3]);
          }
          const delivery=await p.locator("#targetTrials tbody tr td:nth-child(2)").allTextContents();
          assert.equal(Number(row[2]),delivery.reduce((n,d)=>n+Number(d),0));
          await check();
        }
      }
    }
    await snap("fixed");
    await tab("notice");
    for(const radius of await vals("noticeRadius")){
      await p.selectOption("#noticeRadius",radius);
      for(const method of await vals("noticeMode")){
        await p.selectOption("#noticeMode",method);
        assert.equal(await p.locator("#noticeBars .barrow").count(),5);
        assert.equal(await p.locator("#noticeAll tbody tr").count(),5);
        assert.equal(await p.locator("#noticeTrials tbody tr").count(),5);
        assert.ok((await p.locator("#noticeDesc").innerText()).length>15);
        await check();
      }
    }
    await snap("notice");
    await tab("fault");
    for(const seed of await vals("daySeed")){
      await p.selectOption("#daySeed",seed);
      for (const stamp of await vals("dayStamp")){
        await p.selectOption("#dayStamp",stamp);
        const lines=p.locator("#dayChart polyline");
        assert.equal(await lines.count(),2);
        assert.equal((await lines.first().getAttribute("points")).split(" ").length,24);
        assert(!/NaN/.test(await lines.last().getAttribute("points")));
      }
    }
    for(const phase of await vals("dayPhase")){
      await p.selectOption("#dayPhase",phase);
      assert.equal(await p.locator("#dayOut tbody tr").count(),4);
    }
    for(const [size,count] of [["4",10],["20",15]]){
      await p.selectOption("#processCount",size);
      assert.equal(await p.locator("#processOut tbody tr").count(),count);
      await check();
    }
    assert.match(await p.locator("main").innerText(),/通知後だけ要求/);
    await snap("fault");
    let interruptions=0,traces=0;
    for(const ev of await vals("event")){
      interruptions+=2;
      await p.selectOption("#event",ev);
      await p.selectOption("#int","60");
      await check();
      await p.selectOption("#int","240");
      await check();
    }
    await tab("trace");
    for(const srv of await vals("srv")){
      await p.selectOption("#srv",srv);
      for(const scene of await vals("scene")){
        traces++;
        await p.selectOption("#scene",scene);
        await p.locator("#last").click();
        assert.equal(await p.locator("#diagram circle").count(),4);
        await check();
        if(scene==="offline") assert.doesNotMatch(await p.locator("#events").innerText(),/受領証を確認/);
      }
    }
    await p.selectOption("#srv","community");
    await p.selectOption("#scene","change");
    await p.locator("#play").click();
    await p.waitForFunction(()=>+document.querySelector("#scrub").value>0);
    await p.locator("#play").click();
    await p.locator("#next").click();
    await p.locator("#prev").click();
    await p.locator("#last").click();
    assert.match(await p.locator("#tracekv").innerText(),/82\.19/);
    await p.locator("#viewAll").click();
    await snap("trace");
    await tab("base");
    assert.match(await p.locator("main").innerText(),/600秒/);
    assert.match(await p.locator("main").innerText(),/E3cap/);
    let conditions=0;
    for(const t of await vals("topology")){
      await p.selectOption("#topology",t);
      for(const mode of await vals("experiment")){
        await p.selectOption("#experiment",mode);
        const num=await p.locator("#matrixOut tbody tr").count();
        assert.ok(num>0);
        conditions+=num;
        await check();
      }
    }
    assert.equal(conditions,102);
    const tests=await vals("restorePanel");
    assert.equal(tests.length,10);
    for(const name of tests){
      await p.selectOption("#restorePanel",name);
      assert.equal(await p.locator("#restoreOut tbody tr").count(),2);
      assert.match(await p.locator("#restoreOut").innerText(),/有効（R1）/);
      await check();
    }
    await check();
    await tab("source");
    assert.match(await p.locator("main").innerText(),/合成名簿/);
    await check();
    await tab("area");
    await check();
    assert.equal(interruptions,22);
    assert.equal(traces,25);
    console.log(width,"px",options,"profiles,",interruptions,"interruptions,",traces,"traces,",conditions,"stock conditions, no network or page errors");
    await p.close();
  }
} finally { await browser.close() }
