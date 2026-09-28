import { parseStored } from "./entitlements";
import type { Env } from "./types";

const esc = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

/** Replaces {{SUPPORT_EMAIL}} (the SUPPORT_EMAIL var, HTML-escaped) or a neutral fallback when it is unset. */
function fill(html: string, env: Env): string {
  const mail = (env.SUPPORT_EMAIL ?? "").trim();
  const value = mail ? `<a href="mailto:${esc(mail)}">${esc(mail)}</a>` : "the support contact given with your purchase";
  return html.replaceAll("{{SUPPORT_EMAIL}}", value);
}

function page(title: string, body: string): string {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${title} - LeadOutreach</title>
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="stylesheet" href="/site.css">
</head>
<body>
<header><a class="brand" href="/">LeadOutreach</a>
<nav><a href="/download">Download</a><a href="/pricing">Pricing</a><a href="/privacy">Privacy Policy</a><a href="/terms">Terms of Service</a></nav></header>
<main>
${body}
</main>
<footer>LeadOutreach is published by Arth. Questions: {{SUPPORT_EMAIL}}</footer>
</body>
</html>
`;
}

const HOME = page(
  "Home",
  `<section>
<span class="pill">Windows desktop app</span>
<h1>LeadOutreach</h1>
<p>LeadOutreach helps small businesses find local leads and contact them. Search for businesses, keep your leads and
messages organized on your own computer, and send outreach through your own WhatsApp and email accounts.</p>
<h2>Sign in with Google</h2>
<p>LeadOutreach can connect your Gmail account so that messages you write in the app are sent from your own address. It
asks Google only for permission to send email on your behalf and to read your email address. It never reads your
inbox. Details are in the <a href="/privacy">Privacy Policy</a>.</p>
<h2>Your data stays with you</h2>
<p>Leads, messages and settings are stored on your computer. Email sign-in tokens are kept in Windows Credential
Manager. There is no LeadOutreach user account and no advertising.</p>
<p><a href="/download">Download LeadOutreach</a> &middot; <a href="/pricing">See pricing</a></p>
<p class="muted">Published by Arth. <a href="/pricing">Pricing</a> &middot; <a href="/privacy">Privacy Policy</a> &middot; <a href="/terms">Terms of Service</a></p>
</section>`,
);

const RELEASE_VERSION = "0.1.0";
const RELEASE_BASE = "https://pub-6c727706ad0141048d113d7a462c4715.r2.dev";

const DOWNLOAD = page(
  "Download",
  `<section>
<span class="pill">Windows 10 / 11, 64-bit</span>
<h1>Download LeadOutreach</h1>
<p>Version ${esc(RELEASE_VERSION)}. Unsigned build: Windows SmartScreen may show a warning the first time you run it
&mdash; choose "More info" then "Run anyway". A license key is required to activate a release build; see
<a href="/pricing">Pricing</a>.</p>
<div class="plan-grid">
<div class="plan-card">
<h2>Installer</h2>
<p class="muted">Adds a Start Menu shortcut and an uninstaller. Recommended for most people.</p>
<p><a href="${RELEASE_BASE}/LeadOutreach-Setup-${esc(RELEASE_VERSION)}.exe">LeadOutreach-Setup-${esc(RELEASE_VERSION)}.exe</a> (90 MB)</p>
</div>
<div class="plan-card">
<h2>Portable</h2>
<p class="muted">No install. Unzip anywhere &mdash; a USB stick, a shared folder &mdash; and run LeadOutreach.exe.</p>
<p><a href="${RELEASE_BASE}/LeadOutreach-portable-${esc(RELEASE_VERSION)}.zip">LeadOutreach-portable-${esc(RELEASE_VERSION)}.zip</a> (127 MB)</p>
</div>
</div>
<p class="muted">Every new install starts with an empty database &mdash; nothing is shared between installs. See what the
app sends over the network in the <a href="/privacy">Privacy Policy</a>.</p>
</section>`,
);

const PRIVACY = page(
  "Privacy Policy",
  `<article>
<h1>Privacy Policy</h1>
<p class="muted">Publisher: Arth. Application: LeadOutreach (Windows desktop software).</p>
<p>LeadOutreach runs on your own computer. This policy explains what it does with your information, including data
from Google accounts you choose to connect.</p>

<h2>Google account data</h2>
<p>If you choose "Sign in with Google", LeadOutreach requests these permissions: send email on your behalf
(<code>gmail.send</code>), your email address (<code>userinfo.email</code>) and basic sign-in identity
(<code>openid</code>). LeadOutreach uses Gmail access only to send the messages you compose and choose to send from
your own account. It does not read, list, search, download or delete any message in your mailbox.</p>
<ul>
<li>Your Google sign-in token is stored only on your computer, in Windows Credential Manager. It is never
written to LeadOutreach files, logs or a database.</li>
<li>Email content, recipients and your Google token are never sent to any LeadOutreach or Arth server. Messages go
directly from your computer to Google (or to the SMTP server you configure).</li>
<li>We do not sell, share or transfer Google user data, do not use it for advertising, and no humans read it.</li>
</ul>

<h2>Google API Services User Data Policy</h2>
<p>LeadOutreach's use and transfer of information received from Google APIs adheres to the
<a href="https://developers.google.com/terms/api-services-user-data-policy">Google
API Services User Data Policy</a>, including the Limited Use requirements.</p>

<h2>What is stored on your computer</h2>
<p>Leads, messages, projects, settings and account names are stored in a data folder next to the application.
Email passwords and tokens are stored in Windows Credential Manager. WhatsApp login sessions are stored in the
data folder. We have no access to any of it.</p>

<h2>What is sent to our license server</h2>
<p>Release builds contact the LeadOutreach license server to check that your license is valid. This sends your license
key, a hashed hardware fingerprint (never raw hardware identifiers) and the app version. Unless you turn it off in
Settings, the periodic check also sends anonymous usage counts: launches, active days, total leads, leads added,
messages sent and failed, number of projects and connected accounts, and your Windows and app version. It never
includes lead names, phone numbers, email addresses or message text. The server sees the request's IP address and
stores only the country and a keyed hash of it, not the address itself.</p>

<h2>Other network activity you trigger</h2>
<p>When you search Google Maps, connect WhatsApp, or send email, your computer talks to those services directly,
as any browser or mail program would. Their own privacy policies apply to that activity.</p>

<h2>Deleting your data and revoking access</h2>
<ul>
<li>To disconnect Google: in LeadOutreach, remove the account in Email accounts. This deletes the token from Windows
Credential Manager.</li>
<li>To revoke access at Google: visit
<a href="https://myaccount.google.com/permissions">myaccount.google.com/permissions</a>, select LeadOutreach and choose
"Delete all connections".</li>
<li>To delete local data: delete the LeadOutreach data folder. We hold no lead or message content on our servers.</li>
<li>For license or usage data held by our license server, contact us and we will delete it.</li>
</ul>

<h2>Changes and contact</h2>
<p>We may update this policy; the current version is always at this address. Contact: {{SUPPORT_EMAIL}}.</p>
</article>`,
);

const TERMS = page(
  "Terms of Service",
  `<article>
<h1>Terms of Service</h1>
<p class="muted">Publisher: Arth. Application: LeadOutreach (Windows desktop software).</p>

<h2>Using LeadOutreach</h2>
<p>LeadOutreach is software that runs on your computer. By using it you agree to these terms. You need a valid license
to use release builds.</p>

<h2>Your responsibilities</h2>
<ul>
<li>You are responsible for the leads you collect and the messages you send, and for complying with the laws and
rules that apply to you, including anti-spam, privacy and marketing laws, and the terms of Google, WhatsApp and any
email provider you connect.</li>
<li>Do not use LeadOutreach to send unlawful, deceptive or unsolicited bulk messages, or to harass anyone.</li>
<li>Keep your license key and your data folder private.</li>
</ul>

<h2>Third-party services</h2>
<p>Email providers and WhatsApp limit and may restrict sending. Automation can lead to a restricted or banned
account. LeadOutreach is built to fail safely but cannot guarantee delivery or protect an account from action by a
third party.</p>

<h2>No warranty and limitation of liability</h2>
<p>LeadOutreach is provided "as is", without warranties of any kind. To the extent allowed by law, Arth is not liable
for indirect or consequential damages, lost data, lost business, or account restrictions arising from your use of
the software.</p>

<h2>Privacy</h2>
<p>How your information is handled is described in the <a href="/privacy">Privacy Policy</a>.</p>

<h2>Changes and contact</h2>
<p>We may update these terms; continued use means you accept the current version. Contact: {{SUPPORT_EMAIL}}.</p>
</article>`,
);

const PAGES: Record<string, string> = { "/": HOME, "/download": DOWNLOAD, "/privacy": PRIVACY, "/terms": TERMS };

// ------------------------------------------------------------------ pricing

/** "3 days", "1 month", "1 year", "Lifetime" for a plan term in seconds. */
function termText(sec: number | null | undefined): string {
  if (sec === null || sec === undefined) return "Lifetime";
  if (sec > 0 && sec % 31536000 === 0) {
    const n = sec / 31536000;
    return `${n} year${n === 1 ? "" : "s"}`;
  }
  if (sec > 0 && sec % 2592000 === 0) {
    const n = sec / 2592000;
    return `${n} month${n === 1 ? "" : "s"}`;
  }
  if (sec > 0 && sec % 86400 === 0) {
    const n = sec / 86400;
    return `${n} day${n === 1 ? "" : "s"}`;
  }
  if (sec > 0 && sec % 3600 === 0) {
    const n = sec / 3600;
    return `${n} hour${n === 1 ? "" : "s"}`;
  }
  return `${sec} seconds`;
}

const limitText = (v: number | null | undefined) => (v === null || v === undefined ? "Unlimited" : String(v));

interface PlanRow {
  id: string;
  name: string;
  description: string | null;
  term_seconds: number | null;
  price_display: string | null;
  entitlements_json: string | null;
}

function planCard(p: PlanRow): string {
  const ent = parseStored(p.entitlements_json);
  const price = p.price_display && p.price_display.trim() ? esc(p.price_display.trim()) : `Contact us: {{SUPPORT_EMAIL}}`;
  const feature = (on: boolean, label: string) => `<li>${esc(label)}: ${on ? "Yes" : "No"}</li>`;
  return `<div class="plan-card">
<h2>${esc(p.name)}</h2>
${p.description ? `<p class="muted">${esc(p.description)}</p>` : ""}
<p class="plan-term">${esc(termText(p.term_seconds))}</p>
<p class="plan-price">${price}</p>
<ul>
<li>${limitText(ent.limits.leads_per_day)} leads/day</li>
<li>${limitText(ent.limits.messages_per_day)} messages/day</li>
<li>${limitText(ent.limits.whatsapp_accounts)} WhatsApp account(s), ${limitText(ent.limits.email_accounts)} email account(s)</li>
${feature(ent.features.schedules, "Schedules")}
${feature(ent.features.rotation, "Account rotation")}
${feature(ent.features.campaigns, "Campaigns")}
</ul>
</div>`;
}

async function renderPricing(env: Env): Promise<string> {
  let plans: PlanRow[] = [];
  let notice = "";
  try {
    const r = await env.DB.prepare(
      "SELECT id, name, description, term_seconds, price_display, entitlements_json FROM plans WHERE active = 1 ORDER BY created_at, name",
    ).all();
    plans = (r.results as any[] | undefined) ?? [];
  } catch {
    notice = `<p class="notice">Pricing is temporarily unavailable — contact {{SUPPORT_EMAIL}}.</p>`;
  }
  const cards = plans.map(planCard).join("\n");
  const body = `<section>
<h1>Pricing</h1>
<p>Pick the plan that fits. Every plan includes the LeadOutreach desktop app.</p>
${notice}
<div class="plan-grid">
${cards || (notice ? "" : `<p class="muted">Pricing is being set up. Contact {{SUPPORT_EMAIL}} for details.</p>`)}
</div>
</section>`;
  return fill(page("Pricing", body), env);
}

/** Public site pages. Returns null when the path is not one. Caller adds security headers. */
export async function handleSite(req: Request, env: Env, path: string): Promise<Response | null> {
  const clean = path.length > 1 ? path.replace(/\/+$/, "") : path;
  if (clean === "/pricing") {
    if (req.method !== "GET" && req.method !== "HEAD")
      return new Response("Method Not Allowed", { status: 405, headers: { allow: "GET, HEAD" } });
    const html = await renderPricing(env);
    return new Response(req.method === "HEAD" ? null : html, {
      headers: { "content-type": "text/html; charset=utf-8" },
    });
  }
  const html = PAGES[clean];
  if (html === undefined) return null;
  if (req.method !== "GET" && req.method !== "HEAD")
    return new Response("Method Not Allowed", { status: 405, headers: { allow: "GET, HEAD" } });
  return new Response(req.method === "HEAD" ? null : fill(html, env), {
    headers: { "content-type": "text/html; charset=utf-8" },
  });
}
