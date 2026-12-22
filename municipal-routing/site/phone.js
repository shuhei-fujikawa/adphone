// Only paths from the generated catalogue can be fetched. A shared URL carries no station keys.
let shown = "city_local", requestNumber = 0, pending;
const columns = document.querySelector(".cols");
function loading(active, key) {
  columns.inert = active;
  columns.setAttribute("aria-busy", String(active));
  $("quickPlay").disabled = $("jumpTrace").disabled = active;
  $("loadBox").hidden = !active;
  $("retry").hidden = true;
  $("loadText").textContent = active ? catalog[key].title + " を読み込み中…" : "";
  $("desc").hidden = active;
}
async function scenarioChange(keepPost = false, shared = null) {
  const key = scenario.value;
  if (!catalog[key]) return;
  const token = ++requestNumber;
  pending?.abort();
  pending = null;
  stop();
  if (!DATA[key]) {
    loading(true, key);
    const controller = new AbortController();
    pending = controller;
    const timeout = setTimeout(() => controller.abort(), 30000);
    try {
      const response = await fetch(catalog[key].path, {signal: controller.signal});
      if (!response.ok) throw Error("load");
      const next = await response.json();
      if (token !== requestNumber) return;
      if (next.title !== catalog[key].title || !next.posts?.length || !next.values) throw Error("case");
      DATA[key] = next;
    } catch {
      if (token !== requestNumber) return;
      scenario.value = shown;
      loading(false, shown);
      $("loadBox").hidden = $("retry").hidden = false;
      $("loadText").textContent = catalog[key].title + " を読み込めませんでした。前の条件を表示しています。接続を確認してください。";
      $("retry").onclick = () => {
        scenario.value = key;
        scenarioChange(keepPost, shared);
      };
      $("loadBox").scrollIntoView({block: "nearest"});
      return;
    } finally {
      clearTimeout(timeout);
      if (token === requestNumber) pending = null;
    }
  }
  if (token !== requestNumber) return;
  const next = DATA[key];
  shown = key;
  loading(false, key);
  if (shared) {
    const wanted = shared.get("mode");
    method = Object.prototype.hasOwnProperty.call(next.values, wanted) ? wanted : "municipal";
    const pos = Number(shared.get("post"));
    index = Number.isSafeInteger(pos) && pos > 0 && pos <= next.posts.length ? pos - 1 : 0;
  }
  renderScenario(keepPost || !!shared);
  if (shared) {
    if (zoomed !== (shared.get("zoom") === "1")) $("zoom").click();
    const t = Number(shared.get("t"));
    if (shared.has("t") && Number.isFinite(t) && t >= 0 && t <= end) setTime(t);
    if (shared.has("post")) requestAnimationFrame(() => {
      if (token === requestNumber) $("mapTop").scrollIntoView({block: "start"});
    });
  }
}
function openShared() {
  const args = new URLSearchParams(location.hash.slice(1, 512));
  const key = args.get("case");
  if (!catalog[key]) return;
  scenario.value = key;
  scenarioChange(false, args);
}
$("quickPlay").onclick = () => {
  stop();
  setTime(0);
  $("mapTop").scrollIntoView({block: "start"});
  $("play").click();
};
$("choose").onclick = () => {
  document.querySelector("header").scrollIntoView({block: "start"});
  scenario.focus({preventScroll:true});
};
$("share").onclick = async () => {
  stop();
  const args = new URLSearchParams({case: shown, mode: method, post: String(index + 1), t: String(elapsed)});
  if (zoomed) args.set("zoom", "1");
  const link = location.origin + location.pathname + "#" + args;
  const field = $("linkField");
  field.value = link;
  field.hidden = true;
  $("shared").hidden = false;
  $("copyNote").textContent = "";
  try {
    await navigator.clipboard.writeText(link);
    $("copyNote").textContent = "URLをコピーしました。同じ投稿と時刻から開けます。";
  } catch {
    $("copyNote").textContent = "下のURLを長押ししてコピーできます。";
    field.hidden = false;
    field.focus();
    field.select();
  }
};
$("linkField").onclick = () => $("linkField").select();

