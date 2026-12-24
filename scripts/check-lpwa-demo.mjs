import {chromium} from "playwright-core";
import assert from "node:assert/strict";
const site=process.argv.slice(2).find(arg=>!arg.startsWith("--"))||new URL("../dist/lpwa/index.html",import.meta.url).href;
const atlasOnly=process.argv.includes("--atlas-only");
// Keep the offline and local tests strict. On the hosted build, report the
// CDN's own script requests separately. Never exempt an app request or POST.
const hosted=process.argv.includes("--hosted");
if(hosted)assert.equal(site,"https://adphone-routing.fujikawashuhei.chatgpt.site/lpwa/");
let platformScripts=0;
const browser=await chromium.launch({channel:process.env.RECOVERY_BROWSER||"chrome",headless:true});
const errors=[];
try{
  for(const [width,height] of [[390,844],[1280,860],[320,568],[360,740],[667,375],[768,1024],[430,932]]){
    const page=await browser.newPage({viewport:{width,height},isMobile:width<760,hasTouch:true,locale:"ja-JP"});
    page.setDefaultTimeout(10_000);
    page.on("pageerror",err=>errors.push(err.message));
    page.on("request",req=>{
      if(req.url().startsWith("data:")||req.url()===site)return;
      const url=new URL(req.url());
      if(hosted && req.method()==="GET" && req.resourceType()==="script" &&
         url.origin===new URL(site).origin && url.pathname==="/cdn-cgi/challenge-platform/scripts/jsd/main.js" &&
         /^\?ray=[a-f0-9]+$/i.test(url.search)){
        platformScripts++;
        return;
      }
      errors.push("network "+req.method()+" "+req.resourceType()+" "+url.origin+url.pathname);
    });
    await page.addInitScript(()=>{
      const fail=()=>{throw new Error("hardware API accessed");};
      Object.defineProperty(navigator,"geolocation",{get:fail});
      Object.defineProperty(navigator,"bluetooth",{get:fail});
      Object.defineProperty(navigator,"clipboard",{value:{writeText:async value=>{
        if(window.rejectCopy)throw new Error("clipboard disabled");
        window.copiedLink=value;
      }}});
    });
    await page.goto(site,{waitUntil:"load"});
    const btn=name=>page.getByRole("button",{name,exact:true});
    const see=name=>page.getByText(name).first().waitFor();
    const screen=async label=>{if(process.env.LP_SCREEN_DIR)await page.screenshot({path:process.env.LP_SCREEN_DIR+"/lp-"+width+"-"+label+".png",fullPage:true});};
    async function fit(){
      const dim=await page.evaluate(()=>[document.documentElement.scrollWidth,innerWidth,document.body.scrollWidth]);
      assert(dim[0]<=dim[1]+1 && dim[2]<=dim[1]+1, width+" horizontal overflow "+dim);
    }
    await see("模擬送信の準備ができました");
    await fit();
    await page.waitForFunction(()=>document.querySelectorAll(".mapbox svg path").length>6);
    await screen("ready");
    if(width===390 || width===1280){
      await btn("訓練で送信").tap();
      await btn("一時停止").tap();
      await see("局2へ送信");
      for(const k of ["change","direct","relay","return","noack","offline"]){
        await page.locator("select").first().selectOption(k);
        await btn("最初に戻す").tap();
        await page.locator("select").nth(1).selectOption(k==="relay"?"2":"0");
        assert.equal(await page.getByTestId("received-marker").count(),0);
        let count=0;
        while(await btn("次へ").isEnabled()){
          await btn("次へ").tap();
          if(++count>15)throw Error("runaway scenario");
        }
        if(k!=="offline"){
          if(k==="noack"){
            await see("局3は差分で受信しました");
            assert.equal(await page.getByText("受付局からの返事を確認").count(),0);
            assert.deepEqual(await page.locator(".steps span").evaluateAll(list=>list.map(el=>el.dataset.on)),["true","true","false"]);
            await screen("noack");
          }else await see("受付局からの返事を確認");
          assert.equal(await page.getByTestId("received-marker").count(),1);
          if(k==="change")await screen("map");
          await btn("徒歩の候補").tap();
          await see("報告地点の周囲40 m");
          await btn("報告地点の周囲40 mを避けて再計算").tap();
          await see("手動の回避を解除");
          await fit();
          if(k==="change")await screen("walk");
        }else{
          await see("受領を確認できません");
          await btn("受付局の地図").tap();
          assert.equal(await page.getByTestId("received-marker").count(),0);
          assert(await btn("徒歩の候補").isDisabled());
        }
      }
    }
    if([320,390,1280].includes(width)){
      await page.locator("select").first().selectOption("change");
      await btn("最初に戻す").tap();
      await page.locator("details.saved summary").tap();
      const file=page.getByLabel("訓練用の道路ファイル");
      const load=(name,text)=>file.setInputFiles({name,mimeType:"application/octet-stream",buffer:Buffer.from(text)});
      const [practice]=await Promise.all([page.waitForEvent("download"),
        page.getByRole("link",{name:"渋谷の練習用地図を保存"}).tap()]);
      assert.equal(practice.suggestedFilename(),"shibuya.geojson");
      const chunks=[];
      for await(const chunk of await practice.createReadStream())chunks.push(chunk);
      const roads=Buffer.concat(chunks);
      const data=JSON.parse(roads.toString("utf8"));
      assert(data.attribution.includes("OpenStreetMap") && data.features.length>10);
      await load("shibuya.geojson",roads);
      await page.getByText(/道路 [0-9,]+ 区間を読み込みました/).waitFor();
      assert.match(await page.getByTestId("virtual-gps").textContent(),/^35\.66\d{2}, 139\.70\d{2}$/);
      await fit();
      await screen("shibuya");
      await load("bad.osm",'<!DOCTYPE osm [<!ENTITY a "bad">]><osm/>');
      await see("道路が読み込めません");
      await load("example.osm",'<osm version="0.6"><node id="1" lat="35.0000" lon="138.9995"/><node id="2" lat="35.0000" lon="139.0005"/><way id="3"><nd ref="1"/><nd ref="2"/><tag k="highway" v="residential"/></way></osm>');
      await see("道路 1 区間");
      const coord=page.getByTestId("virtual-gps");
      assert.equal(await coord.textContent(),"35.0000, 139.0000");
      assert.equal(await page.getByTestId("received-marker").count(),0);
      await btn("仮の報告地点を選び直す").tap();
      const target=btn("タップした位置を報告地点にする");
      const box=await target.boundingBox();
      await target.tap({position:{x:box.width*.63,y:box.height*.42}});
      await target.waitFor({state:"hidden"});
      const selected=await coord.textContent();
      assert.notEqual(selected,"35.0000, 139.0000");
      assert.match(selected,/^35\.\d{4}, 139\.\d{4}$/);
      await btn("受付局の地図").tap();
      assert.equal(await page.getByTestId("received-marker").count(),0);
      for(let i=0;i<12 && await btn("次へ").isEnabled();i++)await btn("次へ").tap();
      assert.equal(await page.getByTestId("received-marker").count(),1);
      assert((await page.locator(".readout strong").textContent()).includes(selected));
      assert(await btn("徒歩の候補").isDisabled());
      await fit();
      await screen("atlas");
      await load("roads.geojson",JSON.stringify({type:"FeatureCollection",features:[
        {type:"Feature",properties:{highway:"footway"},geometry:{type:"LineString",
          coordinates:[[130,34.9995],[130,35.0005],[130.0005,35.0005]]}}]}));
      await see("道路 2 区間");
      assert.equal(await coord.textContent(),"35.0000, 130.0000");
      assert.equal(await page.getByTestId("received-marker").count(),0);
      await btn("名護の訓練地図に戻す").tap();
      assert.equal(await coord.textContent(),"26.5905, 127.9795");
    }
    if(atlasOnly){console.log(width,height,"map OK");await page.close();continue;}
    await page.getByRole("link",{name:"大規模試験"}).tap();
    await see("局が移動・");
    await fit();
    await screen("scale");
    if(width===390){
      const list=page.locator("select").first();
      const names=await list.evaluate(el=>[...el.options].map(o=>o.value));
      assert(names.includes("wards4096") && names.includes("notice4096"));
      for(const value of names){
        await list.selectOption(value);
        await fit();
        assert(await page.locator(".report").count()>0);
        const mode=page.locator("select").last();
        const groups=await mode.evaluate(el=>[...el.options].map(o=>o.value));
        for(const g of groups) {
          await mode.selectOption(g);
          await fit();
          assert(await page.locator(".report").count()>=2);
          assert(!/(NaN|undefined|Infinity)/.test(await page.locator("body").innerText()));
        }
        const profile=page.locator("select").nth(1);
        const radios=await profile.evaluate(el=>[...el.options].map(o=>o.value));
        for(const kind of radios) {
          await profile.selectOption(kind);
          await fit();
          assert(await page.locator(".report").count()>=2);
        }
        await profile.selectOption("7-200");
        assert(!/(NaN|undefined|Infinity)/.test(await page.locator("body").innerText()));
      }
      await btn("1局の通信量").tap();
      await list.selectOption("one1000");
      await page.locator("select").last().selectOption("1024");
      await see("366 / 999");
      await see("781 / 999");
      await see("1局の最大送信量／60秒");
      await fit();
      await screen("limit");
      for(const area of ["one1000","all1000","free1000"]) {
        await list.selectOption(area);
        for(const size of ["1024","2048","4096"]) {
          await page.locator("select").last().selectOption(size);
          await fit();
          assert.equal(await page.locator(".report").count(),2);
          assert(!/(NaN|undefined|Infinity)/.test(await page.locator("body").innerText()));
        }
      }
      await btn("到達と中継").tap();
      await list.selectOption("town4096");
      await page.locator("select").last().selectOption("desk");
      await see("307 / 400");
      const common=page.locator(".report[data-mode=auto] .aggregate");
      await common.locator("summary").tap();
      await common.getByText("938 / 1,200",{exact:true}).waitFor();
      await common.getByText("776 / 1,200",{exact:true}).waitFor();
      await common.getByText("宛先の変更は 1,132 件です。",{exact:true}).waitFor();
      await fit();
      await screen("combined");
      const audit=page.locator(".report[data-mode=auto] .measure:not(.aggregate)");
      await audit.locator("summary").tap();
      await audit.getByText("最短の合計距離",{exact:true}).waitFor();
      await audit.getByText("262 / 286",{exact:true}).waitFor();
      await fit();
      await screen("distance");
      await list.selectOption("wards4096");
      await page.locator("select").last().selectOption("desk");
      assert.equal(await page.locator(".report").count(),3);
      await see("担当への経路を優先");
      await see("302 / 400");
      const desk=page.locator(".report[data-mode=quiet]");
      await desk.locator(".breakdown summary").tap();
      const parts=desk.locator(".breakdown .bar strong");
      assert.equal(await parts.count(),2);
      const split=(await parts.allTextContents()).map(t=>t.replaceAll(",","").split("/").map(Number));
      assert.deepEqual(split[0].map((value,i)=>value+split[1][i]),[302,400]);
      await desk.locator(".aggregate summary").tap();
      assert.equal(await desk.locator(".aggregate .walkers .bar").count(),2);
      await desk.getByText("900 / 944",{exact:true}).waitFor();
      await desk.getByText("1 / 256",{exact:true}).waitFor();
      const preferred=page.locator(".report[data-mode=retain] .aggregate");
      await preferred.locator("summary").tap();
      for(const value of ["1,120 / 1,200","1,011 / 1,200","897 / 944","223 / 256","宛先の変更は 270 件です。","11,280 / 12,288","0 / 12,288","946 / 1,062","864 / 1,062"]){
        await preferred.getByText(value,{exact:true}).waitFor();
      }
      await fit();
      await screen("wards");
      await btn("3配置をまとめる").tap();
      const brief=page.locator(".overview [data-trial=retain]");
      await brief.getByText("93.3%",{exact:true}).waitFor();
      assert.match(await brief.innerText(),/宛先変更 270 件/);
      await fit();
      await screen("summary");
      if(site.startsWith("http")){
        await btn("この条件のURLをコピー").tap();
        await see("コピーしました");
        const copied=await page.evaluate(()=>window.copiedLink);
        assert.equal(copied,new URL(site).origin+new URL(site).pathname+"#scale?case=wards4096&radio=7-200&seed=41&compare=desk&total=1");
        await page.evaluate(()=>{window.rejectCopy=true;});
        await btn("この条件のURLをコピー").tap();
        const manual=page.getByLabel("試験条件のURL");
        await manual.waitFor();
        assert.equal(await manual.inputValue(),copied);
        await fit();
      }
      await btn("選択中の配置で見る").tap();
      await list.selectOption("notice4096");
      await see("317 / 4,095");
      await see("4,070 / 4,095");
      await see("約15分後も未受信");
      const notice=page.locator(".report[data-mode=lean] .aggregate");
      await notice.locator("summary").tap();
      await notice.getByText("2,944 / 12,285",{exact:true}).waitFor();
      await notice.getByText("12,280 / 12,285",{exact:true}).waitFor();
      await fit();
      await screen("notice");
      const jump=hash=>page.evaluate(hash=>{location.hash=hash;},hash);
      await jump("#scale?case=wards4096&total=1");
      await brief.getByText("93.3%",{exact:true}).waitFor();
      await jump("#scale?case=notice4096&seed=41&total=1");
      const noticeCard=page.locator(".report[data-mode=invited]");
      await page.locator(".overview [data-trial=invited]").getByText("35%",{exact:true}).waitFor();
      await noticeCard.locator(".timing summary").tap();
      for(const time of ["3分29秒","5分31秒","6分58秒","13分39秒"]){
        await noticeCard.locator(".timing").getByText(time,{exact:true}).waitFor();
      }
      await fit();
      await screen("elapsed");
      await page.locator("select").nth(2).selectOption("47");
      await noticeCard.locator(".timing").getByText("未達",{exact:true}).waitFor();
      await jump("#scale?case=free1000&compare=fixed&radio=7-500&total=1");
      const target=page.locator(".overview [data-trial=priority]");
      await target.getByText("31%",{exact:true}).waitFor();
      assert.match(await target.innerText(),/宛先変更 0 件/);
      assert.match(await target.innerText(),/2,967 \/ 3,000 局/);
      assert.match(await target.innerText(),/延べ 5,627 件/);
      const aggregated=page.locator(".report[data-mode=priority] .aggregate");
      await aggregated.locator("summary").tap();
      await aggregated.getByText("20 / 84",{exact:true}).waitFor();
      await aggregated.getByText(/最短との差は平均77.2 m/).waitFor();
      await fit();
      await screen("target");
      await jump("#scale?case=town4096&compare=fixed&radio=7-500");
      await page.locator(".overview [data-trial=priority]").waitFor();
      assert.equal(await page.locator("select").nth(1).inputValue(),"7-500");
      assert.equal(await page.locator(".overview button[aria-pressed]").count(),0);
      await jump("#scale?case=all1000&budget=1024");
      await see("1局の最大送信量／60秒");
      assert.equal(await page.locator("select").last().inputValue(),"1024");
      await jump("#scale?case=missing&radio=invalid&compare=bogus&seed=NaN&budget=no");
      await see("比較する方式");
      await fit();
      assert(!/(NaN|undefined|Infinity|bogus)/.test(await page.locator("body").innerText()));
      await jump("#radio?scene=noack");
      await see("局3は差分の共有");
      assert.equal(await page.locator("select").first().inputValue(),"noack");
      await jump("#radio?scene=invalid");
      await see("最初の経路が切れます");
      assert.equal(await page.locator("select").first().inputValue(),"change");
    }
    await page.getByRole("link",{name:"送受信"}).tap();
    await see("訓練で送信");
    console.log(width,height,"OK");
    await page.close();
  }
  if(hosted)console.log("Hosted browser-check script GETs",platformScripts);
  assert.deepEqual(errors,[]);
}finally{await browser.close();}
