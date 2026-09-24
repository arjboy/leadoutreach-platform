// Drives the dashboard in headless Chrome against a LOCAL `wrangler dev` (seeded with scripts/seed-demo.mjs),
// fails on console errors / CSP violations, and saves screenshots to docs/screens/.
//   BASE=http://127.0.0.1:8799 node scripts/screenshots.mjs
import puppeteer from "puppeteer-core";
import { existsSync, mkdirSync, readFileSync } from "node:fs";

const BASE = process.env.BASE || "http://127.0.0.1:8799";
const CHROME = [process.env.CHROME, "C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"].find((p) => p && existsSync(p));
const TOKEN = process.env.ADMIN_TOKEN || readFileSync(".dev.vars", "utf8").match(/^ADMIN_TOKEN=(.+)$/m)[1].trim();
const OUT = "docs/screens";
mkdirSync(OUT, { recursive: true });

const browser = await puppeteer.launch({ executablePath: CHROME, headless: true, args: ["--no-sandbox"] });
const errors = [];
async function newPage(w, h, scheme) {
  const page = await browser.newPage();
  await page.setViewport({ width: w, height: h, deviceScaleFactor: 1 });
  await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: scheme }]);
  page.on("console", (m) => { if (["error", "warning"].includes(m.type()) && !m.text().includes("401")) errors.push(`[${m.type()}] ${m.text()}`); });
  page.on("pageerror", (e) => errors.push("[pageerror] " + e.message));
  return page;
}
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function shot(page, name, full = false) { await wait(350); await page.screenshot({ path: `${OUT}/${name}.png`, fullPage: full }); console.log("saved", name); }

const page = await newPage(1440, 900, "light");
await page.goto(BASE + "/admin", { waitUntil: "networkidle0" });
await shot(page, "01-login");
await page.type("input[type=password]", "wrong-token");
await page.keyboard.press("Enter"); await wait(500);
await page.evaluate(() => (document.querySelector("input[type=password]").value = ""));
await page.type("input[type=password]", TOKEN);
await page.keyboard.press("Enter");
await page.waitForSelector(".cards"); await wait(400);
await shot(page, "02-overview", true);

await page.goto(BASE + "/admin/#/licenses"); await page.waitForSelector("table"); await shot(page, "03-licenses", true);
await page.click("button.btn.primary");
await page.waitForSelector("dialog[open]"); await shot(page, "04-generate-dialog");
// generate 3 keys with template e-mails
await page.$eval("dialog textarea", (el) => { el.value = "priya@example.com\nmarco@example.com"; el.dispatchEvent(new Event("input")); });
await page.$eval("dialog input[type=checkbox]", (el) => el.click());
const buttons = await page.$$("dialog .dlg-foot button");
await buttons[1].click();
await page.waitForFunction(() => document.querySelectorAll("dialog[open]").length === 1 && document.querySelector("dialog[open] .keybox"));
await page.$eval("dialog details summary", (el) => el.click());
await shot(page, "05-keys-generated");
await page.$$eval("dialog .dlg-foot button", (bs) => bs[bs.length - 1].click());
await wait(300);

// license detail: first active license
const href = await page.$$eval("tbody tr", (rows) => { const r = rows.find((x) => x.textContent.includes("active")); return r ? r.textContent : null; });
await page.evaluate(() => { const rows = [...document.querySelectorAll("tbody tr")]; (rows.find((x) => x.querySelector(".badge.active")) || rows[0]).click(); });
await page.waitForSelector(".kv"); await shot(page, "06-license-detail", true);

await page.goto(BASE + "/admin/#/devices"); await page.waitForSelector("table"); await shot(page, "07-devices");
await page.goto(BASE + "/admin/#/announcements"); await page.waitForSelector("table");
await page.type(".panel input.input", "Summer promo is live");
await page.$eval(".panel textarea", (el) => { el.value = "Get 20% off upgrades this week."; el.dispatchEvent(new Event("input")); });
await shot(page, "08-announcements", true);
await page.goto(BASE + "/admin/#/releases"); await page.waitForSelector(".panel input"); await shot(page, "09-releases", true);
await page.goto(BASE + "/admin/#/audit"); await page.waitForSelector("table"); await shot(page, "10-audit");

// dark + mobile
const dark = await newPage(1440, 900, "dark");
await dark.evaluateOnNewDocument((t) => sessionStorage.setItem("lg_admin_token", t), TOKEN);
await dark.goto(BASE + "/admin/#/overview"); await dark.waitForSelector(".cards"); await shot(dark, "11-overview-dark", true);
const mobile = await newPage(390, 844, "light");
await mobile.evaluateOnNewDocument((t) => sessionStorage.setItem("lg_admin_token", t), TOKEN);
await mobile.goto(BASE + "/admin/#/overview"); await mobile.waitForSelector(".cards"); await shot(mobile, "12-overview-mobile", true);
await mobile.goto(BASE + "/admin/#/licenses"); await mobile.waitForSelector("table"); await shot(mobile, "13-licenses-mobile");

await browser.close();
if (errors.length) { console.error("Console problems:\n" + errors.join("\n")); process.exit(1); }
console.log("No console errors or CSP violations.");
