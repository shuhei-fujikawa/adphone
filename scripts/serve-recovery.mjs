import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
const directory = new URL(process.argv.includes("--study") ? "../dist/recovery-study/" : "../dist/recovery/", import.meta.url);
const mime = {
  "index.html": "text/html; charset=utf-8",
  "manifest.webmanifest": "application/manifest+json",
  "icon.svg": "image/svg+xml",
  "sw.js": "text/javascript; charset=utf-8",
  "reach.txt": "text/plain; charset=utf-8",
};
const host = "127.0.0.1";
const port = Number(process.env.PORT || 4188);
const server = createServer(async (req,res) => {
  const pathname = req.url.split("?")[0];
  const key = pathname === "/" ? "index.html" : pathname.slice(1);
  if (!["GET","HEAD"].includes(req.method) || !Object.hasOwn(mime,key)) {
    res.writeHead(404).end();
    return;
  }
  try {
    const data = await readFile(new URL(key,directory));
    res.writeHead(200, { "Content-Type":mime[key], "Cache-Control":"no-store", "X-Content-Type-Options":"nosniff" });
    res.end(req.method === "HEAD" ? undefined : data);
  } catch {
    res.writeHead(404).end("Run npm run recovery:build");
  }
});
server.listen(port,host,() => console.log("Local: http://" + host + ":" + server.address().port + "/"));
