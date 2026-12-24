// Optional cross-repository test. Each phone runs the actual self-contained
// Web build. Only GPS + Web Bluetooth hardware are substituted in the pages.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

if (!process.argv[2]) throw Error("Pass a path to the Pi repository's lpwa directory");
const mapMode = process.argv.includes("--map");
const helper = fileURLToPath(new URL(mapMode?"./lpwa-map.py":"./recovery-mesh.py", import.meta.url));
const returning = process.argv.includes("--return");
const desks = process.argv.includes("--desks");
const city = returning || desks || process.argv.includes("--municipal");
const directory = city || process.argv.includes("--directory");
const extra = [directory && "--directory", city && "--municipal", returning && "--return", desks && "--desks"].filter(Boolean);
const policies = process.argv.slice(3).filter(arg => arg.startsWith("--fetch="));
const services = process.argv.slice(3).filter(arg => arg.startsWith("--service="));
if (services.length) {
  if (!mapMode || services.length !== 1 || policies.length || process.argv.includes("--rejoin") ||
      !/^--service=(dispatch|dispatch_compact|community|contact|notice)$/.test(services[0])) {
    throw Error("Use --map and one SF9 service without --fetch or --rejoin");
  }
  extra.push(services[0]);
}
if (policies.length) {
  if (!mapMode || policies.length!==1 || !/^--fetch=(off|invited|priority)$/.test(policies[0])) {
    throw Error("Use --map with one of --fetch=off, --fetch=invited or --fetch=priority");
  }
  extra.push(policies[0]);
}
if(process.argv.includes("--rejoin")){
  if(!mapMode || policies[0]!=="--fetch=invited")throw Error("Use --rejoin with --map --fetch=invited");
  extra.push("--rejoin");
}
const pi = spawn(process.env.PYTHON || "python", ["-B", helper, process.argv[2], ...extra], {
  windowsHide: true, stdio: ["pipe", "pipe", "inherit"],
});
const rows = createInterface({input:pi.stdout})[Symbol.asyncIterator]();
const screens = new Map();
let steps = Promise.resolve();
const errors = [];
const events = [];
const exchange = command => {
  steps = steps.then(async () => {
    pi.stdin.write(JSON.stringify(command) + "\n");
    const {value, done} = await rows.next();
    if (done) throw Error("Pi simulation stopped");
    const packets = JSON.parse(value);
    if (packets.events) events.push(...packets.events);
    for (const [addr, page] of screens) {
      await page.evaluate(({chunks,seconds}) => window.meshNotify(chunks,seconds),
        {chunks:packets[addr], seconds:command.seconds || 0});
    }
  });
  return steps;
};
let browser;
try {
  await exchange({});
  browser = await chromium.launch({ channel: process.env.RECOVERY_BROWSER || "chrome", headless: true });
  async function phone(addr, walk = null) {
    const page = await browser.newPage({ viewport: {width:390,height:844}, hasTouch: true, locale: "ja-JP" });
    page.setDefaultTimeout(6000);
    page.on("pageerror", err => errors.push(err.message));
    page.on("request", req => {
      if (!/^(file|data):/.test(req.url())) errors.push("Unexpected network request");
    });
    await page.exposeFunction("piWrite", write => exchange({addr,write}));
    await page.addInitScript(({ n, walk }) => {
      let now = walk?.time ?? 1797902400000, nextWatch = 0;
      const watches = new Map();
      let latitude=walk?.start[0] ?? 26.5905, longitude=walk?.start[1] ?? (n===1 ? 127.9795 : 127.9815), accuracy=6;
      function refresh() {
        for (const cb of watches.values()) cb({ timestamp:now, coords:{ latitude, longitude, accuracy } });
      }
      window.meshGps=(lat,lng,error=6)=>{latitude=lat;longitude=lng;accuracy=error;refresh()};
      Date.now = () => now;
      Object.defineProperty(navigator, "geolocation", {value:{
        watchPosition(cb) {
          const id=++nextWatch;
          watches.set(id, cb);
          refresh();
          return id;
        },
        clearWatch(id) { watches.delete(id); },
      }});
      const tx = {writeValueWithResponse: bytes => window.piWrite(Array.from(bytes))};
      const rx = new EventTarget(), meta = new EventTarget(), device = new EventTarget();
      meta.startNotifications = rx.startNotifications = async () => {};
      meta.readValue = async () => new DataView(Uint8Array.of(1).buffer);
      const service = { getCharacteristic:async id => ({2:tx,3:rx,4:meta})[id.at(-1)] };
      device.gatt = { connect:async () => ({getPrimaryService:async () => service}), disconnect() {} };
      // The phone never receives the actual location. Only the fake chooser
      // can test whether the radio is within the assumed 25 m BLE range.
      Object.defineProperty(navigator, "bluetooth", {value:{requestDevice:async () => {
        if (walk) {
          const north=(walk.radio[0]-latitude)*111195 + (walk.moved ? (now-walk.observed)/1000 : 0);
          const east=(walk.radio[1]-longitude)*111195*Math.cos(latitude*Math.PI/180);
          if (Math.hypot(north,east)>25) throw new DOMException("No nearby device","NotFoundError");
        }
        return device;
      }}});
      window.meshNotify = (chunks, seconds) => {
        if (seconds) { now += seconds*1000; refresh(); }
        for (const bytes of chunks) {
          rx.value = new DataView(Uint8Array.from(bytes).buffer);
          rx.dispatchEvent(new Event("characteristicvaluechanged"));
        }
      };
    }, { n:addr, walk });
    await page.goto(new URL("../dist/recovery/index.html#live", import.meta.url).href);
    screens.set(addr,page);
    const click = (name, role = "button") => page.getByRole(role, {name,exact:true}).tap();
    const see = text => page.getByText(text).first().waitFor();
    const text = () => page.locator("body").innerText();
    if(!mapMode) await click("GPSを使う");
    if (walk) return {click,see,text,page};
    await click("通信", "tab");
    await click("近くのアドフォンを探す");
    await see(mapMode?"LPWA 防災マップ専用局":"ほかの局を受信");
    return {click,see,text,page};
  }
  const left = await phone(1);
  const right = await phone(3);
  if(mapMode) {
    const {checkIncidentMap}=await import("./check-lpwa-map.mjs");
    await checkIncidentMap({left,right,exchange,events});
  } else {
  if (directory) {
    if (city) await left.see("市街地試験　個別中継の設定上限 7 回");
    if (returning) await left.see(/復路の再探索を試験中/);
    const last = city ? 1000 : 225;
    const desk = `#${last - 1} 本部 に確認`;
    await left.see(desk);
    await left.see("最近の受信は未確認");
    await left.see(new RegExp(`指定局 #${last + 25} は未確認`));
    const search = left.page.getByLabel("局名または局番号で検索");
    if (desks) {
      await left.see("指定局 #3 の通知を受信");
      await left.click("指定局 #3 を探す");
      assert.equal(await search.inputValue(), "#3");
      await left.see("#3 Pi3 に確認");
      assert(!(await left.text()).includes("送信する"));
      assert(!(await left.text()).includes("相手局の応答あり"));
      await search.fill("");
    }
    await search.fill(`Pi${last}`);
    await left.see(`#${last} Pi${last} に確認`);
    assert(!(await left.text()).includes(desk));
    await search.fill(`#${last - 1}`);
    await left.click(desk);
    await left.see(`局 #${last - 1} に確認を送りますか？`);
    await left.click("やめる");
    assert(!(await left.text()).includes("相手局の応答あり"));
    await left.page.getByLabel("局名または局番号で検索").fill("");
    assert(await left.page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    console.log(`${last - 1} peers, designated station without recent signal, search, missing station, cancel OK`);
  }
  await left.click("#3 Pi3 に確認");
  await left.click("送信する");
  await left.see("局が送信");
  assert(!(await left.text()).includes("相手局の応答あり"));
  await exchange({seconds:18});
  await left.see("相手局の応答あり");
  console.log("Pi 1 → 2 → 3 unicast and return ACK OK");
  await left.click("周囲","tab");
  await left.click("いるエリアを共有");
  await left.click("1回送る");
  await left.see("局が送信");
  await exchange({seconds:18});
  await left.see("中継あり");
  await right.click("周囲","tab");
  await right.see("近くで1区画");
  await right.see("ほかの端末の共有");
  assert(!(await left.text()).includes("近くで1区画"));
  assert(!(await right.text()).includes("相手局の応答あり"));
  console.log("One check-in reached the other page, no local echo or remote ACK promotion");
  await right.click("通信","tab");
  await right.click("無事です");
  await right.click("送信する");
  await right.see("局が送信");
  await exchange({seconds:18});
  await left.click("通信","tab");
  await left.see("全体連絡の受信");
  await left.see(/1分以内　無事です/);
  await exchange({seconds:12});
  // The virtual clock has advanced 66 seconds without a real 20 s poll.
  await left.see("手元の局に接続");
  await left.click("再確認");
  await left.see("ほかの局を受信");
  await left.see("#3 Pi3 に確認");
  await exchange({relay:false});
  await left.click("#3 Pi3 に確認");
  await left.click("送信する");
  await left.see("局が送信");
  await exchange({seconds:100});
  await left.see("手元の局に接続");
  assert(!(await left.text()).includes("相手局の応答あり"));
  await exchange({relay:true,seconds:1100});
  await left.see("相手局が受領");
  assert(!(await left.text()).includes("相手局の応答あり"));
  await left.click("周囲","tab"); await left.see("近くの共有は未確認");
  await right.click("周囲","tab"); await right.see("近くの共有は未確認");
  console.log("Broadcast chat OK. Old probe receipt after relay loss/restoration did not certify a current connection.");
  if (directory) {
    await left.click("通信","tab");
    await left.click("再確認");
    await left.click("局へ報告");
    await left.click("#3 Pi3 に報告");
    await left.click("到着しました");
    await left.see("「到着しました」を局 #3 に送りますか？");
    await left.click("送信する");
    await left.see("個別報告　#3");
    await exchange({seconds:35});
    await left.see("相手局が受領");
    assert(!(await left.text()).includes("相手局の応答あり"));
    await right.click("通信", "tab");
    await right.see("この局への個別報告　1件");
    await right.see("#1　到着しました");
    await right.click("報告を絞り込む");
    const sender = right.page.getByLabel("報告の送信元局番号");
    await sender.fill("10");
    await right.see("条件に合う報告はありません。");
    assert(!(await right.text()).includes("#1　到着しました"));
    await sender.fill("1");
    await right.see("該当する報告　1件");
    await right.click("「避難中です」");
    await right.see("条件に合う報告はありません。");
    await right.click("絞り込みを解除");
    await right.see("#1　到着しました");
    assert(await right.page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert(!(await right.text()).includes("全体連絡の受信"));
    assert(!(await left.text()).includes("この局への個別報告"));
    await right.click("切断");
    assert(!(await right.text()).includes("この局への個別報告"));
    await right.click("近くのアドフォンを探す");
    await right.see("この局への個別報告　1件");
    await exchange({seconds:600});
    await right.page.getByText(/この局への個別報告/).waitFor({state:"hidden"});
    console.log("Directed report and ACK, no echo, separate history, replay and expiry OK");
  }
  if (process.argv.includes("--stations")) {
    // Approximately 100 m along a bundled road. This is an artificial
    // observation shared in a 0.001-degree cell, never a real station.
    const site=[26.591086,127.979183];
    await left.click("通信","tab");
    await left.click("再確認");
    if (directory) await left.click("応答を確認");
    if (!directory) {
      // With no designated desk the 20-minute-old observation cannot be
      // treated as recent. Find the registered station by number instead.
      await left.page.getByLabel("局名または局番号で検索").fill("#3");
    }
    await left.see("#3 Pi3 に確認");
    await left.page.evaluate(p=>window.meshGps(...p),site);
    await right.page.evaluate(()=>window.meshGps(26.5905,127.9795));
    await left.click("#3 Pi3 に確認"); await left.click("送信する");
    await exchange({seconds:18});
    await left.see("相手局の応答あり");
    await left.click("周囲","tab");
    await left.see(/接続中の局 #1.*他局の応答/);
    await left.click("局の区画を共有");
    await left.see("中継は最大1回");
    await left.click("共有をやめる");
    await left.click("局の区画を共有");
    await left.page.evaluate(()=>window.meshGps(26.594,127.978));
    await left.see(/接続中の局 #1.*Bluetooth接続のみ/);
    await left.see("確認した位置が変わった");
    assert.equal(await left.page.getByRole("button",{name:"局の区画を1回送る"}).count(),0);
    await left.page.evaluate(p=>window.meshGps(...p,150),site);
    assert(await left.page.getByRole("button",{name:"局の区画を共有",exact:true}).isDisabled());
    await right.click("周囲","tab");
    await right.see(/4分未満　0局/);
    await left.page.evaluate(p=>window.meshGps(...p),site);
    await left.click("手渡し用の局コードを作る");
    await left.click("局コードを表示する");
    const code=await left.page.getByText(/^ADST\|/).innerText();
    assert.match(code,/^ADST\|1\|[a-f0-9]{8}\|\d{10}\|1\|127979,26591\|A$/);
    const image=await left.page.getByTestId("station-qr").screenshot();
    const offline=await browser.newPage({viewport:{width:360,height:800}, isMobile:true,hasTouch:true,locale:"ja-JP"});
    offline.setDefaultTimeout(7500);
    offline.on("pageerror",e=>errors.push(e.message));
    offline.on("request",r=>{ if(!/^(file|data):/.test(r.url())) errors.push("QR test made an external request"); });
    await offline.addInitScript(({time,png})=>{
      Date.now=()=>time;
      window.countCamera=0;
      Object.defineProperty(navigator,"bluetooth",{value:undefined});
      Object.defineProperty(navigator,"geolocation",{value:{
        watchPosition(cb) { cb({timestamp:time,coords:{latitude:26.5905,longitude:127.9795,accuracy:8}});return 1; },
        clearWatch() {},
      }});
      Object.defineProperty(navigator,"mediaDevices",{value:{async getUserMedia(opts){
        if(opts.audio!==false) throw Error("audio requested");
        window.countCamera++;
        const photo=new Image();
        photo.src="data:image/png;base64,"+png;
        await photo.decode();
        const canvas=document.createElement("canvas");
        canvas.width=canvas.height=480;
        const ctx=canvas.getContext("2d");
        const stream=canvas.captureStream(6);
        window.videoTrack=stream.getVideoTracks()[0];
        const draw=()=>{
          ctx.fillStyle="white";ctx.fillRect(0,0,480,480);
          ctx.drawImage(photo,30,30,420,420);
          if(window.videoTrack.readyState==="live")requestAnimationFrame(draw);
        };
        draw();
        return stream;
      }}});
    },{time:await left.page.evaluate(()=>Date.now()),png:image.toString("base64")});
    const tap=(name,role="button")=>offline.getByRole(role,{name,exact:true}).tap();
    await offline.goto(new URL("../dist/recovery/index.html#live",import.meta.url).href);
    await tap("GPSを使う");await tap("周囲","tab");await tap("受け取った局コードを使う");
    assert.equal(await offline.evaluate(()=>window.countCamera),0);
    await tap("カメラで局のQRを読む");
    await offline.getByText("QRを読み取りました。",{exact:false}).waitFor();
    const decoded = await offline.getByLabel("受け取った局コード").inputValue();
    assert.equal(decoded,code);
    assert.equal(await offline.evaluate(()=>window.videoTrack.readyState),"ended");
    await offline.getByText(/4分未満　0局/).waitFor();
    await tap("局の記録を読み込む");
    await offline.getByText(/4分未満　1局/).waitFor();
    await tap("避難経路で確認する");await tap("地震");
    const hint=await offline.getByTestId("station-hint");
    await hint.waitFor();
    assert.match(await hint.innerText(),/手渡し・未確認/);
    await tap("ゆっくり歩く"); await hint.waitFor({state:"hidden"});
    await tap("通常の歩行"); await hint.waitFor();
    await offline.close();
    console.log("Rendered QR → local camera decoder → unconnected phone, manual acceptance, pace and stopped camera OK");
    await left.click("局コードを隠す");
    await left.click("局の区画を共有");
    await left.click("局の区画を1回送る");
    await left.see(/局の区画共有.*局が送信/);
    await exchange({seconds:20});
    await right.see(/4分未満　1局/);
    await right.see(/局 #1.*他局の応答/);
    assert(!(await right.text()).includes("相手局の応答あり"));
    assert((await left.text()).includes("4分未満　0局"));
    await right.click("避難経路で確認する"); await right.click("地震");
    await right.see(/道沿い約90 m先に局/);
    await right.click("通信","tab"); await right.click("切断");
    await right.click("避難先","tab");
    await right.see(/道沿い約90 m先に局/);
    if (city) {
      // A second visitor has no paired gateway. After a 50-second handoff
      // she accepts the exact text read from the QR above. Her simulated
      // GPS follows the same saved street in 10 m / 10 second increments.
      // Pi 1 is now free for the next user. No connection before proximity.
      await left.click("通信","tab"); await left.click("切断");
      await exchange({seconds:30});
      const path=[[26.590794,127.979393],[26.590846,127.979311],[26.590898,127.979229],
        [26.590951,127.979147],[26.591012,127.979125]];
      const observed = Number(code.split("|")[3])*1000;
      const time = await right.page.evaluate(()=>Date.now());
      assert.equal(time-observed,50_000);
      const walker=await phone(1,{time,observed,radio:site,start:path[0],moved:desks});
      await walker.click("周囲","tab"); await walker.click("受け取った局コードを使う");
      await walker.page.getByLabel("受け取った局コード").fill(decoded);
      await walker.click("局の記録を読み込む");
      await walker.click("避難経路で確認する"); await walker.click("地震");
      await walker.see(/道沿い約40 m先に局/);
      await walker.click("今いる場所の通信状況を確認");
      await walker.click("近くのアドフォンを探す");
      await walker.see(/接続先が選ばれませんでした/);
      await walker.click("避難先","tab");
      await walker.see(/道沿い約40 m先に局/);
      const expected=[/道沿い約30 m先に局/,/道沿い約20 m先に局/,/この付近に局の観測区画/,/この付近に局の観測区画/];
      for(const [i,p] of path.slice(1).entries()) {
        await exchange({seconds:10});
        await walker.page.evaluate(point=>window.meshGps(...point),p);
        await walker.see(expected[i]);
      }
      await walker.see("この付近に局の観測区画");
      await walker.click("付近の通信状況を確認");
      assert(!(await walker.text()).includes("相手局の応答あり"));
      await walker.click("近くのアドフォンを探す");
      if (desks) {
        await walker.see(/接続先が選ばれませんでした/);
        assert(!(await walker.text()).includes("相手局の応答あり"));
        console.log("QR handoff → 40 m walk → radio moved outside assumed BLE range, no false receipt OK");
      } else {
        await walker.see("#3 Pi3 に確認");
        assert(!(await walker.text()).includes("相手局の応答あり"));
        if (returning) await exchange({relay:false});
        await walker.click("#3 Pi3 に確認"); await walker.click("送信する");
        await walker.see("局が送信");
        await exchange({seconds:returning?60:18});
        if (returning) {
          assert(!(await walker.text()).includes("相手局の応答あり"));
          assert(!(await walker.text()).includes("相手局が受領"));
          console.log("QR handoff → 40 m walk → BLE only, intermediate radio down, no ACK OK");
        } else {
          await walker.see("相手局の応答あり");
          console.log("QR handoff → 40 m walk → BLE pairing → new Pi 1 → 2 → 3 probe and ACK OK");
        }
      }
    }
    await exchange({seconds:245});
    await right.page.getByTestId("station-hint").waitFor({state:"hidden"});
    await right.click("周囲","tab"); await right.see(/4分未満　0局/);
    await right.click("受け取った局コードを使う");
    await right.page.getByLabel("受け取った局コード").fill(code);
    await right.click("局の記録を読み込む"); await right.see("自分の局、送信済み、期限切れ");
    console.log("GPS area Pi 1 → 2 → 3, consent, movement, ACK bound to location, offline guidance and expiry OK");
  }
  }
  assert.deepEqual(errors, []);
} catch (e) {
  for (const [addr,p] of screens) console.error(addr, (await p.locator("body").innerText()).slice(-540));
  console.error(errors);
  throw e;
} finally {
  await browser?.close();
  pi.stdin.end();
  pi.kill();
}
