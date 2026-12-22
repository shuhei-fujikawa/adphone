"""Build the phone viewer from the offline simulation report. Python standard library only."""
import argparse
import hashlib
import json
from pathlib import Path
import re


def build(report: Path, output: Path):
    here = Path(__file__).resolve().parent
    text = report.read_text(encoding="utf-8")
    prefix, raw = text.split("const DATA=", 1)
    raw, rest = raw.split(";\nconst $=", 1)
    results = json.loads(raw)
    if len(results) != 40 or sum(len(d["values"]) for d in results.values()) != 151:
        raise ValueError("Expected the 40-case, 151-series municipal report")
    catalog = {}
    batch = {}
    for key, d in results.items():
        if not re.fullmatch("[a-z0-9_]+", key):
            raise ValueError(key)
        payload = json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        name = f"cases/{key}-{hashlib.sha256(payload).hexdigest()[:12]}.json"
        catalog[key] = dict(title=d["title"], path=name)
        if key != "city_local":
            batch[name] = payload
    # Include the landing scenario so that the first view needs one request.
    del catalog["city_local"]["path"]
    def inline(obj):
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    init = inline({"city_local": results["city_local"]})
    text = (prefix + "const DATA=Object.assign(Object.create(null)," + init +
            ");\nconst catalog=Object.assign(Object.create(null)," + inline(catalog) +
            ");\nconst $=" + rest)

    def sub(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError(f"Report template changed near {old[:80]!r}")
        text = text.replace(old, new)
    sub("img-src data:", "img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'")
    sub("<title>アドフォン｜広域通信の比較</title>", """<title>アドフォン｜広域通信シミュレーション</title>
<meta name="description" content="仮想の市域を移動する1,000局の通信実験。受付の数、混雑や分断で、1通の連絡がどう届くかを試せます。">
<meta name="referrer" content="no-referrer">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 48 48'%3E%3Crect width='48' height='48' rx='12' fill='%23006767'/%3E%3Cpath d='M10 33 23 12 38 32Z' stroke='%23cbf5eb' stroke-width='3' fill='none'/%3E%3Cg fill='%23fff'%3E%3Ccircle cx='10' cy='33' r='5'/%3E%3Ccircle cx='23' cy='12' r='5'/%3E%3Ccircle cx='38' cy='32' r='5'/%3E%3C/g%3E%3C/svg%3E">""")
    sub("</style>", (here / "phone.css").read_text(encoding="utf-8") + "</style>")
    sub("ADPHONE　/　通信実験", "ADPHONE　/　仮想データ")
    sub("<h1>広域通信の比較</h1>", "<h1>広域通信シミュレーション</h1>")
    sub("<main>", """<main>
<noscript>シミュレーションの操作にはJavaScriptが必要です。</noscript>""")
    sub("""<label for="scenario">試験条件</label><select id="scenario"></select>""",
        """<label for="scenario">試験条件を選ぶ<span>全40条件</span></label><div class="select-wrap"><select id="scenario"></select></div>""")
    sub('<select id="post"></select>', '<div class="select-wrap"><select id="post"></select></div>')
    sub('<button id="jumpTrace" type="button" class="back">選んだ通信の経路を見る ↓</button>', """
<div class="actions">
<button type="button" id="quickPlay" class="primary">通信経路を再生</button>
<button type="button" id="jumpTrace" class="back">投稿を選ぶ</button>
</div>
<div id="loadBox" hidden role="status"><span id="loadText"></span><button type="button" id="retry" hidden>もう一度読み込む</button></div>""")
    sub("↑ 通信方式を選び直す", "通信方式を選び直す")
    sub('<div class="map-tools">', '<div id="mapTop"><p id="mapCase" class="small"></p><p id="mapMode"></p></div><div class="map-tools">')
    sub('<p id="moment" class="small"></p>', """<p id="moment" class="small"></p>
<div id="routeTools"><button type="button" id="share">この経路のURLをコピー</button><button type="button" id="choose">条件に戻る</button></div>
<div id="shared" hidden><p id="copyNote" class="small" role="status"></p><input aria-label="共有用URL" type="text" readonly id="linkField" hidden></div>""")
    sub("AdPhone　/　開発用シミュレーション　・　全データはこのファイル内にあります。",
        "アドフォンの仮想実験です。実際の電波状況や避難経路は示しません。位置情報やBluetoothは使用しません。")
    sub("function scenarioChange(keepPost=false){", (here / "phone.js").read_text(encoding="utf-8") +
        "\nfunction renderScenario(keepPost=false){")
    sub("const selected=keepPost===true?index:0;", "const selected=keepPost===true&&index<DATA[scenario.value].posts.length?index:0;")
    sub("stop();index=Number(post.value);", '''stop();$("shared").hidden=true;index=Number(post.value);
 $("mapCase").textContent=data.title;
 $("mapMode").textContent=names[method]+"　#"+data.posts[index].src+" から #"+data.posts[index].dest+" へ";''')
    sub("Object.entries(DATA)", "Object.entries(catalog)")
    sub("if(!DATA[key])continue;", "if(!catalog[key])continue;")
    sub("const paired=!!data.values[method].assignment&&!!DATA[key].values[method]?.assignment;",
        'const paired=!!data.values[method].assignment&&["city_local","city_one"].includes(key);')
    sub("""if(DATA.city_local)scenario.value="city_local";
else if(DATA.area100)scenario.value="area100";
scenarioChange();""", """scenario.value="city_local";
renderScenario();
if(location.hash)openShared();
window.addEventListener("hashchange",openShared);""")
    batch["index.html"] = text.encode("utf-8")
    output.mkdir(parents=True, exist_ok=True)
    for path in output.rglob("*"):
        if path.is_file() and path.relative_to(output).as_posix() not in batch:
            raise ValueError(f"Use a clean output folder. Unexpected file {path.name}")
    for name, payload in batch.items():
        dest = output / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
    print(f"{len(results)} scenarios, {len(batch)} files. Landing page {len(batch['index.html']):,} bytes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.report, args.output)

