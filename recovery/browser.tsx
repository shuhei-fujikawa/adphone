import React, { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { AppRegistry } from "react-native";
import { createBrowserRadio } from "./browserRadio";
import { Experience } from "./Experience";
import type { PlatformFeed } from "./field";

const central = createBrowserRadio();
const study = document.getElementById("adphone-study");
function openStudy() {
  if (!study || document.getElementById("study-dialog")) return;
  const dialog = document.createElement("dialog");
  dialog.id = "study-dialog";
  dialog.setAttribute("aria-label", "広域通信の比較");
  const close = document.createElement("button");
  close.type = "button";
  close.textContent = "← 訓練画面に戻る";
  close.onclick = () => dialog.close();
  const frame = document.createElement("iframe");
  // No same-origin access, radio, location, forms, popups, or top-level navigation.
  frame.setAttribute("sandbox", "allow-scripts");
  frame.setAttribute("allow", "geolocation 'none'; bluetooth 'none'");
  frame.title = "広域通信のシミュレーション";
  frame.srcdoc = JSON.parse(study.textContent || '""');
  dialog.append(close, frame);
  dialog.onclose = () => dialog.remove();
  document.body.append(dialog);
  dialog.showModal();
  close.focus();
}
const localFile = location.protocol === "file:";
const publicHost = location.protocol === "https:" &&
  !["localhost","127.0.0.1","[::1]"].includes(location.hostname);
async function saveOffline() {
  if (!window.isSecureContext || !("serviceWorker" in navigator)) return false;
  for (const [rel, href] of [["manifest", "./manifest.webmanifest"]]) {
    const link = document.createElement("link");
    link.rel = rel;
    link.href = href;
    document.head.appendChild(link);
  }
  await navigator.serviceWorker.register("./sw.js", { scope: "./" });
  const registration = await navigator.serviceWorker.ready;
  const id = document.querySelector('meta[name="adphone-offline"]')?.getAttribute("content");
  const key = "adphone-" + registration.scope + "-" + id;
  const entry = new URL("index.html", registration.scope).href;
  for (let n = 0; n < 30; n++) {
    if (await caches.match(entry, { cacheName:key })) return true;
    await new Promise(r => setTimeout(r, 400));
  }
  return false;
}
const watch: PlatformFeed["watch"] = async (receive, fail) => {
  if (!navigator.geolocation || !window.isSecureContext) {
    fail("この環境では測位できません。地図で指定するか、HTTPSで開いてください。");
    return () => {};
  }
  const id = navigator.geolocation.watchPosition(
    ({ coords, timestamp }) => receive({ source: "gps", lat: coords.latitude, lng: coords.longitude,
      accuracy: coords.accuracy, at: timestamp }),
    error => fail(error.code === 1 ? "位置情報の許可がありません。地図で出発点を指定できます。" :
      "GPSで測位できません。設定を確認するか地図で指定してください。"),
    { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 });
  return () => navigator.geolocation.clearWatch(id);
};
function Browser() {
  const radio = useSyncExternalStore(central.subscribe, central.get);
  const [foreground, active] = useState(!document.hidden);
  const [down, offline] = useState(navigator.onLine === false);
  const [cache, setCache] = useState<PlatformFeed["cache"]>(localFile ? "file" : "saving");
  const [checked, update] = useState(0);
  const checking = useRef<AbortController | null>(null);
  const invalidate = () => {
    checking.current?.abort();
    checking.current = null;
    update(0);
  };
  const checkWeb = async () => {
    invalidate();
    const abort = new AbortController();
    checking.current = abort;
    const timer = setTimeout(() => abort.abort(), 7000);
    try {
      const res = await fetch("./reach.txt?t=" + Date.now(), {
        cache:"no-store", redirect:"error", signal:abort.signal, referrerPolicy:"no-referrer",
      });
      const ok = res.ok && (await res.text()) === "adphone-web-reachable-v1";
      if (checking.current !== abort || document.hidden || !navigator.onLine) return false;
      update(ok ? Date.now() : 0);
      return ok;
    } catch { return false; }
    finally { clearTimeout(timer); }
  };
  useEffect(() => {
    if (!checked) return;
    const timer = setTimeout(() => update(0), 20_000);
    return () => clearTimeout(timer);
  }, [checked]);
  useEffect(() => {
    if (!localFile) {
      const timeout = new Promise<boolean>(r => setTimeout(() => r(false), 25_000));
      Promise.race([saveOffline(), timeout]).then(ok => setCache(ok ? "ready":"unavailable"))
        .catch(() => setCache("unavailable"));
    }
    const network = () => { offline(navigator.onLine === false); invalidate(); };
    const visible = () => { active(!document.hidden); if (document.hidden) invalidate(); };
    const stop = () => { invalidate(); void central.get().disconnect(); };
    window.addEventListener("offline", network);
    window.addEventListener("online", network);
    window.addEventListener("pagehide", stop);
    document.addEventListener("visibilitychange", visible);
    return () => {
      window.removeEventListener("offline", network);
      window.removeEventListener("online", network);
      window.removeEventListener("pagehide", stop);
      document.removeEventListener("visibilitychange", visible);
    };
  }, []);
  // An active network interface alone cannot verify external internet connectivity.
  return <Experience startInTraining={location.hash !== "#live"} onModeChange={training => {
    invalidate();
    if (training) void central.get().disconnect();
    // Keep only the mode through an offline reload. Never persist a route or coordinates.
    const hash = training ? "#drill" : "#live";
    try { history.replaceState(history.state, "", hash); }
    catch { location.hash = hash; }
  }}
    feed={{ radio, internet:down ? "down" : checked ? "up" : "unknown", foreground, blocks: [],
      watch, cache, checkedAt:checked, checkWeb:publicHost ? checkWeb : undefined,
      openStudy:study && typeof HTMLDialogElement !== "undefined" &&
        typeof HTMLDialogElement.prototype.showModal === "function" ? openStudy : undefined }} />;
}

AppRegistry.registerComponent("Recovery", () => Browser);
AppRegistry.runApplication("Recovery", { rootTag: document.getElementById("root") });
