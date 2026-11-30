// 시각·접근성 점검: dist를 띄우고 주요 화면을 모바일/데스크톱/다크로 찍고 axe-core로 검사한다.
//   node scripts/shoot.mjs [outdir]
import { chromium } from "playwright";
import { createServer } from "node:http";
import fs from "node:fs";
import path from "node:path";

const DIST = path.resolve(import.meta.dirname, "..", "dist");
const OUT = process.argv[2] || path.resolve(import.meta.dirname, "..", ".shots");
fs.mkdirSync(OUT, { recursive: true });
const types = { ".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".woff": "font/woff", ".json": "application/json", ".wasm": "application/wasm", ".pf_meta": "application/octet-stream" };
const server = createServer((req, res) => {
  let p = decodeURIComponent(new URL(req.url, "http://x").pathname);
  let f = path.join(DIST, p);
  if (fs.existsSync(f) && fs.statSync(f).isDirectory()) f = path.join(f, "index.html");
  if (!fs.existsSync(f)) { res.writeHead(404); res.end("nf"); return; }
  res.writeHead(200, { "content-type": types[path.extname(f)] || "application/octet-stream" });
  fs.createReadStream(f).pipe(res);
}).listen(4329);

const pages = (process.env.PAGES || "/,/events/20261101-fixture-bus-fare/,/outlets/chosun/,/methodology/,/training/,/request/,/diet/,/events/").split(",");
const browser = await chromium.launch();
const axeSrc = fs.readFileSync(path.resolve(import.meta.dirname, "..", "node_modules", "axe-core", "axe.min.js"), "utf8");
const report = [];
for (const [name, opts] of [["mobile", { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true }], ["desktop", { viewport: { width: 1280, height: 900 } }], ["dark", { viewport: { width: 390, height: 844 }, colorScheme: "dark", deviceScaleFactor: 2 }]]) {
  const ctx = await browser.newContext({ ...opts, colorScheme: opts.colorScheme || "light" });
  for (const p of pages) {
    const page = await ctx.newPage();
    await page.goto(`http://localhost:4329${p}`, { waitUntil: "networkidle" });
    if (process.env.DEPTH && p.includes("/events/2")) await page.click(`label[for=depth-${process.env.DEPTH}]`);
    const slug = (p.replace(/\//g, "_") || "home").replace(/^_|_$/g, "") || "home";
    await page.screenshot({ path: path.join(OUT, `${name}-${slug}.png`), fullPage: !!process.env.FULL });
    if (name !== "desktop") {
      await page.addScriptTag({ content: axeSrc });
      const r = await page.evaluate(async () => (await window.axe.run(document, { runOnly: ["wcag2a", "wcag2aa"] })).violations.map((v) => ({ id: v.id, impact: v.impact, n: v.nodes.length, ex: v.nodes.slice(0, 2).map((x) => x.target.join(" ") + " :: " + (x.failureSummary || "").split("\n")[1]) })));
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      report.push({ ctx: name, page: p, overflowX: overflow, violations: r });
    }
    await page.close();
  }
  await ctx.close();
}
await browser.close();
server.close();
fs.writeFileSync(path.join(OUT, "a11y.json"), JSON.stringify(report, null, 1));
for (const r of report) console.log(`${r.ctx.padEnd(7)} ${r.page.padEnd(40)} 가로넘침 ${r.overflowX}px  위반 ${r.violations.map((v) => `${v.id}(${v.impact},${v.n})`).join(" ") || "없음"}`);
