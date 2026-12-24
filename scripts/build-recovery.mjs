// The browser and the native app use the same React Native screen and routing code.
// No CDN, tile server, GPS upload, service dependency or runtime module fetch.
import { build } from "esbuild";
import { mkdir, writeFile, readFile } from "node:fs/promises";
import { createHash } from "node:crypto";
const input = process.argv.slice(2);
if (input.length && (input.length !== 2 || input[0] !== "--study"))
  throw new Error("Usage: node scripts/build-recovery.mjs [--study PATH_TO_MUNICIPAL_REPORT]");
const report = input.length ? (await readFile(input[1], "utf8")).replace(/\r\n?/g, "\n") : "";
if (input.length && (!report.includes("<title>アドフォン｜広域通信の比較</title>") ||
    !report.includes("const DATA={") || !report.includes('id="scenario"') ||
    report.includes("/*RESULTS*/"))) throw new Error("分析済みの広域通信レポートを指定してください");
const out = new URL(report ? "../dist/recovery-study/" : "../dist/recovery/", import.meta.url);
// Leave a normal field build small. The study build can be used from one offline file.
const study = report ? '<script type="application/json" id="adphone-study">' +
  JSON.stringify(report).replace(/</g, "\\u003c") + "</script>" : "";
const bundle = await build({
  entryPoints: ["recovery/browser.tsx"], bundle: true, write: false, minify: true,
  platform: "browser", target: ["es2020"], legalComments: "inline",
  alias: { "react-native": "react-native-web" },
  resolveExtensions: [".web.tsx", ".web.ts", ".web.js", ".tsx", ".ts", ".js", ".jsx", ".json"],
  define: { __DEV__: "false", "process.env.NODE_ENV": '"production"' },
});
const code = bundle.outputFiles[0].text.replace(/<\/script/gi, "<\\/script");
const qrLicenses = (await readFile("docs/qr-licenses.txt","utf8")).replace(/\r\n?/g,"\n").replaceAll("--","—");
const html = `<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<!-- ${qrLicenses} -->
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#00685c">
<link rel="icon" href="data:image/svg+xml;base64,__ICON__">
<meta name="adphone-offline" content="__REVISION__">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; font-src data:; worker-src 'self'; manifest-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none';${report ? " frame-src 'self';" : ""}">
<title>アドフォン｜通信・避難マップ</title>
<style>
html,body,#root { width:100%; height:100%; margin:0; background:#f2f6f6 }
body { height:100dvh; box-sizing:border-box; padding:env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left); overflow:hidden }
#root {display:flex; flex-direction:column}
#root, #root div, #root span, #root svg text {font-family:system-ui,-apple-system,"Hiragino Sans","Yu Gothic UI",Meiryo,sans-serif}
#root [data-testid="offline-map"]{touch-action:none;user-select:none}
#root [role="button"]:hover, #root [role="tab"]:hover{filter:brightness(.96)}
#root [role="button"]:focus-visible,#root [role="tab"]:focus-visible { outline:3px solid #3362e3;outline-offset:-3px }
* {scrollbar-width:thin;scrollbar-color:#bdccc9 transparent}
#study-dialog{padding:0;margin:0;width:100%;height:100%;max-width:none;max-height:none;border:0;overflow:hidden;background:#063c4f}
#study-dialog[open]{display:flex;flex-direction:column;padding:env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left);box-sizing:border-box}
#study-dialog button{background:#063c4f;color:white;border:0;min-height:46px;padding:10px 18px;font:600 15px system-ui;text-align:left;cursor:pointer}
#study-dialog iframe{flex:1;min-height:0;background:#eef3f5;border:0;width:100%}
</style></head>
<body><div id="root"><noscript>地図の操作にはJavaScriptが必要です。</noscript></div>
${study}<script>${code}</script></body></html>`;
await mkdir(out, { recursive: true });
// Git may check out these text files with CRLF on Windows. Keep the data URI,
// offline revision, and every distributed byte identical across checkouts.
const read = async name => (await readFile(new URL("../recovery/web/" + name, import.meta.url), "utf8"))
  .replace(/\r\n?/g, "\n");
const [icon, manifest, sw] = await Promise.all(["icon.svg", "manifest.webmanifest", "worker.js"].map(read));
const revision = createHash("sha256").update(html).update(icon).update(manifest).update(sw).digest("hex").slice(0, 16);
for (const [path, bytes] of Object.entries({
  "index.html": html.replace("__REVISION__", revision).replace("__ICON__", Buffer.from(icon).toString("base64")),
  "icon.svg": icon, "manifest.webmanifest": manifest,
  "sw.js": sw.replaceAll("__REVISION__", revision), "reach.txt": "adphone-web-reachable-v1",
})) await writeFile(new URL(path, out), bytes);
console.log(report ? "dist/recovery-study/index.html" : "dist/recovery/index.html", Buffer.byteLength(html), "bytes");
