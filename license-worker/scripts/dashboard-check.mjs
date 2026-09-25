// Real-browser check of the admin dashboard against a LOCAL wrangler dev seeded with demo data.
//   npm run dashboard-check
// Asserts: no console errors / page errors on every page, then drives the license-delete UI.
// LIVE=<url> ADMIN_TOKEN=... : only loads the Licenses page on that server and checks for errors (never deletes).
import puppeteer from "puppeteer-core";
import { spawn, execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync } from "node:fs";

const LIVE = process.env.LIVE || "";
const PORT = 8798;
const BASE = LIVE || `http://127.0.0.1:${PORT}`;
const CHROME = [process.env.CHROME, "C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"].find((p) => p && existsSync(p));
const OUT = "docs/screens";
mkdirSync(OUT, { recursive: true });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const npx = process.platform === "win32" ? "npx.cmd" : "npx";
const STATUS = "select[aria-label='Filter by status']";
let dev = null;
let TOKEN = process.env.ADMIN_TOKEN;
if (!LIVE) {
  TOKEN = TOKEN || readFileSync(".dev.vars", "utf8").match(/^ADMIN_TOKEN=(.+)$/m)[1].trim();
  execFileSync(npx, ["wrangler", "d1", "migrations", "apply", "leadgen-license", "--local"], { stdio: "ignore", shell: true });
  execFileSync("node", ["scripts/seed-demo.mjs"], { stdio: "ignore" });
  dev = spawn(npx, ["wrangler", "dev", "--port", String(PORT)], { stdio: "ignore", shell: true });
  for (let i = 0; i < 60; i++) { try { if ((await fetch(BASE + "/admin/")).ok) break; } catch {} await wait(1000); }
}
const problems = [];
const check = (ok, msg) => { console.log((ok ? "ok   " : "FAIL ") + msg); if (!ok) problems.push(msg); };
const browser = await puppeteer.launch({ executablePath: CHROME, headless: true, args: ["--no-sandbox"] });
try {
  const page = await browser.newPage();
  await page.setViewport({ width: 1440, height: 900 });
  page.on("console", (m) => { if (["error", "warning"].includes(m.type()) && !m.text().includes("401")) problems.push(`[console.${m.type()}] ${m.text()}`); });
  page.on("pageerror", (e) => problems.push("[pageerror] " + e.message));
  await page.evaluateOnNewDocument((t) => sessionStorage.setItem("lg_admin_token", t), TOKEN);
  const go = async (hash, sel) => { await page.goto(`${BASE}/admin/#/${hash}`); await page.reload({ waitUntil: "networkidle0" }); await page.waitForSelector(sel, { timeout: 10000 }); await wait(300); };
  const shot = async (n) => { await wait(300); await page.screenshot({ path: `${OUT}/${n}.png` }); };
  const tick = async (i) => { await (await page.$$("tbody input[type=checkbox]"))[i].click(); await wait(150); };
  const rows = () => page.$$eval("tbody tr", (r) => r.length);
  const clickText = (scope, text) => page.$$eval(scope, (bs, t) => bs.find((b) => b.textContent === t).click(), text);
  const closeDlg = async () => { await clickText("dialog[open] button", "Cancel"); await wait(300); };
  const confirm = async () => { await page.click("dialog[open] [data-role=confirm-delete]"); await page.waitForFunction(() => !document.querySelector("dialog[open]")); await wait(700); };

  await go("licenses", "table");
  if (LIVE) {
    check(true, "live Licenses page loads");
  } else {
    for (const [h, s] of [["overview", ".cards"], ["devices", "table"], ["announcements", "table"], ["releases", ".panel input"], ["settings", ".panel"], ["audit", "table"]]) { await go(h, s); check(true, "page " + h + " renders"); }
    await go("licenses", "table");
    await page.$eval("tbody tr", (r) => r.click()); await page.waitForSelector(".kv"); check(true, "license detail renders");
    await go("licenses", "table");

    check((await page.$eval(".bulkbar", (b) => b.hidden)) === true, "bulk bar hidden with no selection");
    await tick(0); await tick(1);
    check((await page.$eval(".bulkbar", (b) => b.hidden)) === false, "bulk bar appears after ticking");
    check((await page.$eval(".bulkbar", (b) => b.textContent)).includes("Delete selected (2)"), "bar says Delete selected (2)");
    check((await page.evaluate(() => location.hash)) === "#/licenses", "ticking a row does not navigate");
    await shot("14-licenses-selected");

    await page.select(STATUS, "revoked"); await wait(600);
    const nRev = await rows();
    check(nRev >= 2, "seed has revoked keys");
    await tick(0); await tick(1);
    await clickText(".bulkbar button", `Delete selected (${(await page.$eval(".bulkbar strong", (s) => s.textContent)).split(" ")[0]})`);
    await page.waitForSelector("dialog[open]");
    const dtxt = await page.$eval("dialog[open]", (d) => d.textContent);
    check(/[0-9]+ license keys? will be permanently deleted/.test(dtxt), "dialog shows a key count: " + dtxt.slice(0, 60));
    check((await page.$("dialog[open] input")) === null, "no DELETE-typing for non-active keys");
    await shot("15-delete-dialog");
    await confirm();
    check((await page.$eval("body", (b) => b.textContent)).includes("Deleted"), "success toast with counts");
    await shot("16-after-delete");

    await page.select(STATUS, ""); await wait(500);
    await clickText("button", "Delete all revoked keys");
    await page.waitForSelector("dialog[open]");
    check(/[0-9]+ license keys? will be permanently/.test(await page.$eval("dialog[open]", (d) => d.textContent)), "Delete all revoked shows dry-run count");
    await shot("17-delete-revoked-dialog");
    await closeDlg();

    await page.select(STATUS, "unused"); await wait(600);
    const before = await rows();
    await clickText("tbody tr button", "Delete");
    await page.waitForSelector("dialog[open]");
    await confirm();
    check((await rows()) === before - 1, "per-row delete removes the row");

    await page.select(STATUS, "active"); await wait(600);
    await clickText("tbody tr button", "Delete");
    await page.waitForSelector("dialog[open] input");
    check(await page.$eval("[data-role=confirm-delete]", (b) => b.disabled), "active: confirm disabled until DELETE typed");
    check((await page.$eval("dialog[open]", (d) => d.textContent)).includes("stop working"), "active: warning shown");
    await shot("18-delete-active-dialog");
    await page.type("dialog[open] input", "DELETE");
    check(!(await page.$eval("[data-role=confirm-delete]", (b) => b.disabled)), "active: confirm enabled after typing DELETE");
    await closeDlg();

    await page.select(STATUS, ""); await page.type("input[type=search]", "zzzz-no-match"); await wait(800);
    check((await page.$eval(".empty", (e) => e.textContent)).includes("No licenses match"), "empty state shown");

    // devices: hide revoked/expired by default, checkbox reveals them, remove record + bulk remove
    await go("devices", "table");
    await page.select("select", "all").catch(() => {});
    await clickText(".seg button", "All"); await wait(500);
    const live = await rows();
    check((await page.$$eval("tbody tr", (r) => r.filter((x) => /revoked|expired/.test(x.textContent)).length)) === 0, "devices: revoked/expired hidden by default");
    await page.click("input[aria-label='Show revoked and expired']"); await wait(600);
    const all = await rows();
    check(all > live, `devices: checkbox reveals revoked/expired rows (${live} -> ${all})`);
    await shot("19-devices-with-inactive");
    await page.$$eval("tbody tr button", (bs) => bs.find((b) => b.textContent === "Remove record").click());
    await page.waitForSelector("dialog[open]");
    await shot("20-remove-device-dialog");
    await page.$$eval("dialog[open] button", (bs) => bs.find((b) => b.textContent === "Remove").click()); await wait(800);
    check((await rows()) === all - 1, "devices: per-row remove record");
    await clickText("button", "Remove all revoked devices");
    await page.waitForSelector("dialog[open]");
    check(/[0-9]+ device records? of revoked or expired/.test(await page.$eval("dialog[open]", (d) => d.textContent)), "devices: bulk remove shows dry-run count");
    await page.$$eval("dialog[open] button", (bs) => bs.find((b) => b.textContent.startsWith("Remove ")).click()); await wait(900);
    check((await rows()) === live, "devices: bulk remove leaves only live devices");
    await page.click("input[aria-label='Show revoked and expired']");
  }
} catch (e) { problems.push("script error: " + e.message); }
await browser.close();
if (dev) { try { execFileSync("taskkill", ["/pid", String(dev.pid), "/T", "/F"], { stdio: "ignore" }); } catch { dev.kill(); } }
if (problems.length) { console.error("PROBLEMS:\n" + problems.join("\n")); process.exit(1); }
console.log("DASHBOARD CHECK PASSED");
