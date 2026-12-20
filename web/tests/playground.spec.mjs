/**
 * Playwright browser automation tests for the RetryWitness live playground.
 */

import assert from "node:assert/strict";
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WEB_ROOT = path.resolve(__dirname, "..");

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
};

function startServer(subpath = "/") {
  const server = http.createServer((req, res) => {
    let urlPath = (req.url || "/").split("?")[0];
    if (subpath !== "/" && urlPath.startsWith(subpath)) {
      urlPath = urlPath.slice(subpath.length - 1) || "/";
    }
    if (urlPath === "/") urlPath = "/index.html";
    const filePath = path.join(WEB_ROOT, urlPath);
    if (!filePath.startsWith(WEB_ROOT) || !fs.existsSync(filePath)) {
      res.writeHead(404);
      res.end("Not found");
      return;
    }
    const ext = path.extname(filePath);
    res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
    fs.createReadStream(filePath).pipe(res);
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server)));
}

const pwPath = process.env.PLAYWRIGHT_MODULE_PATH || "playwright";
const { chromium } = await import(pwPath);

const server = await startServer("/RetryWitness/");
const { port } = server.address();
const baseUrl = `http://127.0.0.1:${port}/RetryWitness/`;

const browser = await chromium.launch();
try {
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, acceptDownloads: true });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));

  await page.goto(baseUrl, { waitUntil: "networkidle" });

  // 1. Run S1 lost-ack -> 2 effects, witness available
  await page.click("#run-btn");
  await page.waitForFunction(() => document.getElementById("status-banner")?.textContent?.includes("Completed"));
  const cards = await page.$$eval(".card-value", (els) => els.map((e) => e.textContent));
  assert.equal(cards[0], "S1");
  assert.equal(cards[2], "2");

  // Trace navigation
  const c1 = await page.textContent("#trace-counter");
  await page.click("#trace-next");
  const c2 = await page.textContent("#trace-counter");
  assert.notEqual(c1, c2);

  // Witness download
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.click("#download-witness-btn"),
  ]);
  const dlPath = "/tmp/rw_browser_witness_s1.json";
  await download.saveAs(dlPath);
  const wJson = JSON.parse(fs.readFileSync(dlPath, "utf8"));
  assert.equal(wJson.strategy, "S1");

  // 2. Compare S1-S4 -> ["2", "2", "1", "1"]
  await page.click("#compare-btn");
  await page.waitForSelector("#comparison-body tr", { state: "visible" });
  const rows = await page.$$eval("#comparison-body tr", (trs) => trs.map((tr) => tr.children[2].textContent));
  assert.deepEqual(rows, ["2", "2", "1", "1"]);
  await page.screenshot({ path: "/tmp/rw_desktop.png", fullPage: true });

  // 3. Narrow mobile viewport (375x812)
  await page.setViewportSize({ width: 375, height: 812 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  assert.equal(overflow, false);
  await page.screenshot({ path: "/tmp/rw_mobile.png", fullPage: true });

  assert.equal(errors.length, 0);
  console.log("Playwright browser verification passed.");
} finally {
  await browser.close();
  server.close();
}
