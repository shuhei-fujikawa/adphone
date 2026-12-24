// Run with node scripts/check-recovery-mesh.mjs ../adphone-pi/lpwa --map
import assert from "node:assert/strict";

export async function checkIncidentMap({left,right,exchange,events}) {
  for (const [side,addr] of [[left,1],[right,3]]) {
    assert(!(await side.text()).includes("全体に短く連絡"));
    await side.click("防災マップを開く");
    const input=side.page.getByLabel("防災マップの専用コード");
    const card="ADPHONE-MAP/1/"+addr+"/";
    if(addr===1) {
      await input.fill(card+"00".repeat(32));
      await side.click("専用コードで確認");
      await side.see("確認できません。手元の局の専用カード");
      assert.equal(await input.inputValue(),"");
      assert(!(await side.text()).includes("現在地から報告"));
    }
    await input.fill(card+("0"+addr).repeat(32));
    await side.click("専用コードで確認");
    await side.see("手元の局 #"+addr+" を確認しました");
    await side.see("手元の局の通信量");
    assert.equal(await side.page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  }
  console.log("Two independent phone sessions verified with a local key and nonce, no external requests");
  await left.click("手元の局で経路を確認");
  await left.see("中継1回の候補");
  await right.click("手元の局で経路を確認");
  await right.see("手元の局で受付");
  assert(!events.some(e=>e.size));
  console.log("Authenticated local route comparisons from both handsets without GPS or LPWA traffic");
  await right.click("受付局を番号で指定");
  await right.page.getByLabel("受付局の番号").fill("2");
  await right.click("番号を照会して選ぶ");
  await right.see("この番号は受付局の名簿にありません");
  await right.click("指定をやめる");
  await left.click("受付局を番号で指定");
  const number=left.page.getByLabel("受付局の番号");
  await number.fill("65535");
  assert(await left.page.getByRole("button",{name:"番号を照会して選ぶ"}).isDisabled());
  await number.fill("3");
  await left.click("番号を照会して選ぶ");
  await left.see("照会時の経路は中継1回");
  assert(!events.some(e=>e.size));
  console.log("Paired roster lookup, unknown/invalid IDs blocked, no on-air lookup traffic");
  const choose=left.page.getByRole("button",{name:"冠水",exact:true});
  assert(await choose.isDisabled());
  await left.click("GPSで位置を取得");
  await left.see("GPSの精度");
  await left.page.evaluate(()=>window.meshGps(26.5905,127.9795,60));
  await left.see("直近15秒");
  assert(await choose.isDisabled());
  await left.page.evaluate(()=>window.meshGps(26.5905,127.9795,7));
  await left.click("冠水");
  await left.see("この位置をLPWAで送信");
  await left.page.evaluate(()=>window.meshGps(26.5915,127.9795,7));
  await left.see("現在地や経路が変わりました");
  assert(!(await left.text()).includes("この位置をLPWAで送信"));
  await left.page.evaluate(()=>window.meshGps(26.59052,127.97948,6));
  await left.click("冠水");
  await left.see("緯度 26.5905");
  await left.click("送信をやめる");
  assert(!events.some(e=>e.event==="map_send"));
  await left.click("冠水");
  await left.click("この位置をLPWAで送信");
  await left.see("手元の局で保管");
  await exchange({seconds:5});
  await left.see("LPWAで送信・受領待ち");
  assert(!(await left.text()).includes("受付局が受領"));
  assert(!(await right.text()).includes("地図で見る"));
  const service = process.argv.find(arg => arg.startsWith("--service="));
  if (service) {
    // At SF9 a requested copy reaches the map first. No signed receipt
    // may be shown until the directed path also succeeds.
    await exchange({seconds:65});
    await right.see("26.5905　127.9795");
    assert(!(await left.text()).includes("受付局が受領"));
    const copies = events.filter(e => e.event === "point" && e.addr === 3);
    assert.equal(copies.length, 1);
    assert.equal(copies[0].via, null);
    if (!["--service=community","--service=notice"].includes(service)) {
      // Here the desk transmits its own vector during the last relay.
      await exchange({seconds:115});
      assert(events.some(e => e.event === "map_forward" && e.addr === 4 && e.dest === 3));
      assert(events.some(e => e.event === "map_failed" && e.t >= 180));
      assert(!events.some(e => ["map_desk","map_ack","map_delivered"].includes(e.event)));
      assert(events.filter(e => e.size).every(e => e.dest > 0 && e.dest < 65535 && e.size <= 200));
      await left.see("受付局の受領を確認できません");
      assert(!(await left.text()).includes("受付局が受領"));
      await right.click("地図で見る");
      await right.page.locator("svg text").filter({hasText:/^水$/}).waitFor();
      console.log("SF9 copy visible but no false confirmation after the last relay overlaps a desk TX");
      return;
    }
  }
  if(process.argv.includes("--rejoin")){
    // A delta reaches phone 3 through radio 4 after the 85 s partition.
    // There is no completed directed delivery. Never infer it from the pin.
    await exchange({seconds:80});
    assert(events.some(e=>e.event==="restore"));
    assert(!(await right.text()).includes("地図で見る"));
    await exchange({seconds:25});
    await right.see("26.5905　127.9795");
    await right.see("冠水　#1");
    assert(!(await left.text()).includes("受付局が受領"));
    await right.click("地図で見る");
    const marker=right.page.locator("svg text").filter({hasText:/^水$/});
    await marker.waitFor();
    await exchange({seconds:75});
    await left.see("受付局の受領を確認できません");
    assert(!(await left.text()).includes("受付局が受領"));
    assert.equal(await marker.count(),1);
    const copies=events.filter(e=>e.event==="point"&&e.addr===3);
    assert.equal(copies.length,1);
    assert.equal(copies[0].via,null);
    assert(events.some(e=>e.event==="map_delta"&&e.addr===4&&e.dest===3));
    assert(events.some(e=>e.event==="map_failed"&&e.t>=180));
    assert(!events.some(e=>["map_desk","map_ack","map_delivered"].includes(e.event)));
    assert(events.filter(e=>e.size).every(e=>e.dest>0&&e.dest<65535&&e.size<=200));
    console.log("85 s partition, delta-only map pin, no receipt at sender after 180 s OK");
    return;
  }
  if(process.argv.includes("--fetch=invited") || process.argv.includes("--fetch=priority")) {
    await exchange({seconds:6});
    await right.see("26.5905　127.9795");
    assert(!(await left.text()).includes("受付局が受領"));
  }
  await exchange({seconds:service==="--service=notice" ? 51 : 21});
  await left.see("受付局が受領");
  await right.see("26.5905　127.9795");
  await right.see("冠水　#1");
  await right.see("受付局 #3 宛ての地図情報");
  const beforeCache=events.length;
  await exchange({trip:3});
  await right.see("LPWA送信を停止しています");
  assert(!(await right.text()).includes("現在地から報告"));
  assert((await left.text()).includes("現在地から報告"));
  await right.click("この局の記録を読み直す");
  await right.see("手元の局から1件分の応答");
  assert.equal(events.length,beforeCache);
  assert.equal(await right.page.getByRole("button",{name:"地図で見る",exact:true}).count(),1);
  console.log("Receipt-side byte meter and local cached history without GPS or an LPWA transmission OK");
  assert(events.some(e=>e.event==="map_send" && e.dest===2));
  assert(events.some(e=>e.event==="map_retry" && e.dest===4));
  assert(events.some(e=>e.event==="map_forward" && e.addr===4 && e.dest===3));
  assert(events.some(e=>e.event==="map_ack_return" && e.addr===4 && e.dest===1));
  assert.equal(events.filter(e=>e.event==="point" && e.addr===3).length,1);
  assert(events.filter(e=>e.size).every(e=>e.dest>0 && e.dest<65535 && e.size<=200));
  await right.click("地図で見る");
  await right.page.getByRole("button",{name:"地図を戻す",exact:true}).waitFor();
  const marker=right.page.locator("svg text").filter({hasText:/^水$/});
  assert.equal(await marker.count(),1);
  if(process.env.MAP_CHECK_IMAGE) await right.page.screenshot({path:process.env.MAP_CHECK_IMAGE});
  await right.click("地図を戻す");
  const file=right.page.locator('input[type="file"]');
  const osm='<osm version="0.6"><node id="1" lat="26.5905" lon="127.9790"/><node id="2" lat="26.5905" lon="127.9800"/><way id="3"><nd ref="1"/><nd ref="2"/><tag k="highway" v="primary"/><tag k="name" v="試験通り"/></way></osm>';
  await file.setInputFiles({name:"roads.osm",mimeType:"application/xml",buffer:Buffer.from(osm)});
  await right.see("道路 1 区間を読み込みました");
  await right.click("地図で見る");
  await right.see("試験通り");
  assert.equal(await marker.count(),1);
  await right.click("地図を戻す");
  await file.setInputFiles({name:"empty.osm",mimeType:"application/xml",buffer:Buffer.from("<osm/>")});
  await right.see("道路を読み込めません");
  await right.click("同梱の道路地図に戻す");
  console.log("Offline OSM XML import, rendering of the LPWA point and recovery after a bad file OK");
  await right.click("周囲40 mを避ける");
  await right.click("防災","tab");
  console.log("GPS precision/consent/position change, relay 2 lost → 4 → 3, signed ACK and OSM point OK");
  await exchange({disconnect:true,seconds:2});
  await left.click("指定の受付局 #3");
  await left.click("火災");
  await left.click("この位置をLPWAで送信");
  await left.see("手元の局で保管");
  await exchange({seconds:185});
  await left.see("受付局の受領を確認できません");
  assert(!(await right.text()).includes("火災　#1"));
  await exchange({seconds:750});
  await right.see("表示できる投稿がありません");
  assert.equal(await marker.count(),0);
  await left.click("火災");
  await left.see("この位置をLPWAで送信");
  const beforeStop=events.length;
  await exchange({trip:1});
  await left.see("LPWA送信を停止しています");
  await left.see("手元の局は送信停止中");
  await left.click("GPSを止める");
  assert(!(await left.text()).includes("GPSを止める"));
  assert(!(await left.text()).includes("この位置をLPWAで送信"));
  assert(!(await left.text()).includes("現在地から報告"));
  await left.click("この局の記録を読み直す");
  await left.see("手元の局にこの範囲の記録はありません");
  assert.equal(events.length,beforeStop);
  console.log("Ledger fault stops drafts, preserves local reads and pins, no new LPWA transmissions OK");
  await left.click("この接続の鍵を忘れる");
  await left.see("専用カードのQRを読む");
  assert(!await left.page.evaluate(()=>Object.values(localStorage).some(x=>/ADMP\||ADMX1\||ADPHONE-MAP|26\.5905/.test(x))));
  console.log("Partition, no false delivery, 15-minute expiry and memory-only map OK");
}
