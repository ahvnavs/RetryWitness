import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..", "..");
const webRoot = path.join(repoRoot, "web");

let playwrightMod;
if (process.env.PLAYWRIGHT_MODULE_PATH) {
  playwrightMod = await import(pathToFileURL(process.env.PLAYWRIGHT_MODULE_PATH).href);
} else {
  try {
    playwrightMod = await import("playwright");
  } catch {
    const fallback = path.join(process.env.HOME || "", ".local/share/retrywitness-tools/playwright/node_modules/playwright/index.mjs");
    playwrightMod = await import(pathToFileURL(fallback).href);
  }
}
const { chromium } = playwrightMod;

const mimeTypes = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
};

function startServer() {
  const server = http.createServer((req, res) => {
    const reqUrl = new URL(req.url || "/", "http://127.0.0.1");
    let relPath = reqUrl.pathname;
    if (relPath.startsWith("/RetryWitness/")) {
      relPath = relPath.slice("/RetryWitness".length);
    } else if (relPath === "/RetryWitness") {
      relPath = "/";
    }
    if (relPath === "/") {
      relPath = "/index.html";
    }
    const filePath = path.resolve(webRoot, `.${relPath}`);
    if (!filePath.startsWith(webRoot) || !fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
      res.writeHead(404);
      res.end("Not found");
      return;
    }
    const ext = path.extname(filePath);
    res.writeHead(200, { "Content-Type": mimeTypes[ext] || "application/octet-stream" });
    fs.createReadStream(filePath).pipe(res);
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolve({ server, baseUrl: `http://127.0.0.1:${addr.port}/RetryWitness/` });
    });
  });
}

const { server, baseUrl } = await startServer();
const browser = await chromium.launch({ headless: true });

try {
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, acceptDownloads: true });
  const page = await context.newPage();

  const errors = [];
  page.on("pageerror", (err) => { console.error("PAGEERROR:", err.message); errors.push(err.message); });
  page.on("console", (msg) => { if (msg.type() === "error") console.error("CONSOLE ERROR:", msg.text()); });

  await page.goto(baseUrl, { waitUntil: "networkidle" });
  await page.screenshot({ path: "/tmp/rw_desktop_home.png", fullPage: false });

  // Theme toggle (light default -> dark -> light)
  await page.click("#theme-toggle");
  assert.equal(await page.getAttribute("html", "data-theme"), "dark");
  await page.click("#theme-toggle");
  assert.equal(await page.getAttribute("html", "data-theme"), "light");

  // Run S1 lost-ack
  await page.selectOption("#strategy-select", "S1");
  await page.click("#run-btn");
  await page.waitForFunction(() => {
    const t = document.getElementById("status-banner")?.textContent || "";
    return t.includes("complete") || t.includes("error");
  }, {}, { timeout: 5000 });
  assert.match(await page.textContent("#status-banner"), /complete/);
  assert.match(await page.textContent("#invariants-list"), /violated/i);

  // Trace navigation
  await page.click("#trace-next");
  assert.match(await page.textContent("#trace-counter"), /^2 \//);

  // Witness download + Python CLI inspect & replay
  const [download] = await Promise.all([
    page.waitForEvent("download", { timeout: 5000 }),
    page.click("#download-witness-btn"),
  ]);
  const witnessPath = "/tmp/rw_browser_s1_witness.json";
  await download.saveAs(witnessPath);
  const inspectOut = execFileSync("python3", ["-m", "retrywitness", "inspect", witnessPath], {
    cwd: repoRoot,
    encoding: "utf-8",
  });
  assert.match(inspectOut, /Witness/i);
  const replayOut = execFileSync("python3", ["-m", "retrywitness", "replay", witnessPath], {
    cwd: repoRoot,
    encoding: "utf-8",
  });
  assert.match(replayOut, /MATCH|reproduced|verified/i);

  // Governance validation_only execution check
  await page.selectOption("#scenario-select", "gov-single-use-lost-ack");
  await page.selectOption("#policy-select", "P2");
  await page.selectOption("#fault-select", "validation_only");
  await page.click("#run-btn");
  await page.waitForFunction(() => {
    const t = document.getElementById("status-banner")?.textContent || "";
    return t.includes("complete") || t.includes("error");
  }, {}, { timeout: 5000 });
  assert.match(await page.textContent("#status-banner"), /complete/);

  // Invalid scenario import
  await page.setInputFiles("#import-input", {
    name: "bad.json",
    mimeType: "application/json",
    buffer: Buffer.from("{bad json"),
  });
  await page.locator("#status-banner", { hasText: "Invalid scenario JSON" }).waitFor({ timeout: 5000 });
  assert.match(await page.textContent("#status-banner"), /Invalid scenario JSON/);

  // XSS-safe payload rendering
  await page.setInputFiles("#import-input", {
    name: "xss.json",
    mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify({
      scenario_id: "xss-test-<img src=x onerror=alert(1)>",
      title: "<script>window.__xss=1</script>",
      operation: { operation_id: "op-1", tool_name: "pay", payload: { note: "<script>1</script>" } },
      failure_rules: [],
    })),
  });
  assert.equal(await page.evaluate(() => window.__xss || 0), 0);

  // Compare S1-S4
  await page.selectOption("#scenario-select", "lost-ack");
  await page.selectOption("#policy-select", "P0");
  await page.selectOption("#fault-select", "none");
  await page.click("#compare-btn");
  await page.locator("#comparison-wrap").waitFor({ state: "visible" });
  const rowCount = await page.locator("#comparison-body tr").count();
  assert.equal(rowCount, 4);

  // Mobile viewport overflow check + screenshot
  await page.setViewportSize({ width: 375, height: 812 });
  const hasOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  assert.equal(hasOverflow, false);
  await page.screenshot({ path: "/tmp/rw_mobile_home.png", fullPage: false });

  assert.deepEqual(errors, []);
  console.log("Playwright browser suite passed.");
} finally {
  await browser.close();
  server.close();
}
