// Exercise both the standalone study and the same bundled page after an offline reload.
import { strict as assert } from "node:assert";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const server = spawn(process.execPath, [fileURLToPath(new URL("./serve-recovery.mjs", import.meta.url)), "--study"], {
  windowsHide: true, env: { ...process.env, PORT:"0" }, stdio:["ignore","pipe","inherit"],
});
let browser;
const issues = [];
try {
  const [line] = await once(server.stdout, "data");
  const root = String(line).match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0];
  assert(root);
  browser = await chromium.launch({channel: process.env.RECOVERY_BROWSER || "chrome", headless:true});
  for (const [width, height, offline] of [[320,568,false],[390,844,true],[1024,768,false]]) {
    const context = await browser.newContext({viewport:{width,height},locale:"ja-JP",isMobile:width<800,hasTouch:true});
    const page = await context.newPage();
    page.setDefaultTimeout(20_000);
    page.on("pageerror", error => issues.push(String(error)));
    page.on("request", r => {
      if (!r.url().startsWith(root) && !/^(file:|data:|about:)/.test(r.url())) issues.push("unexpected " + r.url().slice(0,80));
    });
    page.on("console", msg => { if (msg.type() === "error") issues.push(msg.text().slice(0,120)); });
    const click = (name,role="button") => page.getByRole(role,{name,exact:true}).tap();
    const file = new URL("../dist/recovery-study/index.html",import.meta.url).href;
    await page.goto(offline ? root : file);
    if (offline) {
      await page.evaluate(async () => { await navigator.serviceWorker.ready; });
      await page.waitForFunction(() => navigator.serviceWorker.controller !== null);
      await context.setOffline(true);
      await page.reload();
    }
    await click("通信","tab");
    await click("通信経路を再生する");
    const iframe = page.frameLocator("#study-dialog iframe");
    await iframe.locator("#post").waitFor();
    assert.equal(await page.locator("#study-dialog iframe").getAttribute("sandbox"), "allow-scripts");
    const options = await iframe.locator("#scenario option").evaluateAll(items=>items.map(n=>n.value));
    assert(options.length);
    const choice = options.includes("city_local") ? "city_local" : options.includes("area100") ? "area100" : options[0];
    await iframe.locator("#scenario").selectOption(choice);
    await iframe.locator(".mode").last().tap();
    if (await iframe.locator("#zoom").count()) {
      await iframe.locator("#zoom").tap();
      assert.match(await iframe.locator("#extent").innerText(), /選択経路/);
      await iframe.locator("#zoom").tap();
      assert.match(await iframe.locator("#extent").innerText(), /全域/);
    }
    if (await iframe.locator("#outcomes").count()) {
      await iframe.locator("#outcomeTitle").tap();
      assert.match(await iframe.locator("#outcomeCounts").innerText(), /未到達/);
      const windows = await iframe.locator("#outcomeRows tr").evaluateAll(rows =>
        rows.map(row=>Array.from(row.querySelectorAll("td"), c=>Number(c.textContent))));
      assert(windows.length && windows.every(([n,d,s])=>n>=d && d>=s && s>=0));
      await iframe.locator("#outcomeTitle").tap();
    }
    if (choice === "city_local" && await iframe.locator("#switchDesk").isVisible()) {
      await iframe.locator("#roaming").tap();
      const currentPost = () => iframe.locator("#post").evaluate(p=>p.selectedOptions[0].textContent.split("→")[0]);
      const sender = await currentPost();
      assert.equal(Number(sender.split("#")[1]) % 5, 0);
      await iframe.locator("#switchDesk").tap();
      assert.equal(await iframe.locator("#scenario").inputValue(), "city_one");
      assert.equal(await currentPost(), sender);
      await iframe.locator("#switchDesk").tap();
      assert.equal(await currentPost(), sender);
      if (await iframe.locator("#missingAck").isVisible()) {
        await iframe.locator("#missingAck").tap();
        assert.match(await iframe.locator("#result").innerText(), /で到達.*通知なし/);
        assert.equal(await iframe.locator("#time").getAttribute("max"), "600");
      }
      if (options.includes("city_all")) {
        await iframe.locator('[data-scenario="city_all"]').tap();
        assert.equal(await iframe.locator("#post option").count(), 984);
        if (await iframe.locator("#deskBreakdown").count()) {
          await iframe.locator("#deskBreakdown summary").tap();
          assert.equal(await iframe.locator("#deskGrid button").count(), 16);
          await iframe.locator('#deskGrid button[data-station="1000"]').tap();
          assert.match(await iframe.locator("#stationNote").innerText(), /#1000 宛て.*受領通知/);
          await iframe.locator("#deskExample").tap();
          assert.match(await iframe.locator("#post").evaluate(p=>p.selectedOptions[0].textContent), /→ #1000\s/);
          assert(await iframe.locator("#deskGrid").evaluate(b=>b.scrollWidth<=b.clientWidth+2));
        }
        await iframe.locator("#post").selectOption({index:983});
        assert.match(await currentPost(), /^984通目/);
        if (options.includes("city_all_choice") && options.includes("city_all_notice")) {
          const last = await currentPost();
          for (const [button, target] of [["compareNotice","city_all_notice"], ["compareChoice","city_all_choice"],
                                          ["compareChoice","city_all_notice"], ["compareNotice","city_all"]]) {
            await iframe.locator("#"+button).tap();
            assert.equal(await iframe.locator("#scenario").inputValue(), target);
            assert.equal(await currentPost(), last);
          }
        }
        await iframe.locator('[data-scenario="city_local"]').tap();
      }
      if (options.includes("city_choice") && options.includes("city_notice")) {
        await iframe.locator('[data-scenario="city_choice"]').tap();
        assert.match(await iframe.locator("#candidates").innerText(), /受付を変更/);
        const different = iframe.locator("#switched");
        if (await different.isVisible()) {
          await different.tap();
          const fixed = await currentPost();
          const before = await iframe.locator("#post").evaluate(p=>p.selectedOptions[0].textContent);
          await iframe.locator("#compareChoice").tap();
          assert.equal(await iframe.locator("#scenario").inputValue(), "city_notice");
          assert.equal(await currentPost(), fixed);
          assert.notEqual(await iframe.locator("#post").evaluate(p=>p.selectedOptions[0].textContent),before);
          assert.match(await iframe.locator("#advice").innerText(), /担当 #/);
        }
        await iframe.locator('[data-scenario="city_local"]').tap();
      }
    }
    await iframe.locator("#start").tap();
    await iframe.locator("#play").tap();
    await iframe.getByRole("button", {name:"停止",exact:true}).waitFor();
    await iframe.locator("#time").evaluate(async input => {
      for (let i=0; i<60 && Number(input.value)===0; i++) await new Promise(requestAnimationFrame);
      if (!(Number(input.value) > 0)) throw Error("Playback clock did not advance");
    });
    await iframe.locator("#start").tap();
    assert.equal(Number(await iframe.locator("#time").inputValue()),0);
    if (choice === "city_local") assert((await iframe.locator("#travelled").innerText()).includes("地区内"));
    assert(await iframe.locator("body").evaluate(b=>b.scrollWidth<=b.ownerDocument.documentElement.clientWidth+2));
    await click("← 訓練画面に戻る");
    await page.locator("#study-dialog").waitFor({state:"detached"});
    await click("通信経路を再生する");
    await page.keyboard.press("Escape");
    await page.locator("#study-dialog").waitFor({state:"detached"});
    await click("実際に使う");
    await click("通信","tab");
    assert.equal(await page.getByText("通信経路を再生する").count(),0);
    console.log(width,height,offline ? "offline reload" : "file",options.length,"scenarios, replay and return OK");
    await context.close();
  }
  assert.deepEqual(issues,[]);
} finally {
  await browser?.close();
  server.kill();
}
