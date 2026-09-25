import { initExt } from "./ext.js";
import {
  h, clear, fmtNum, fmtCompact, fmtDate, fmtDateTime, ago, inDays, planBadge, planText, termLabel, statusBadge, maskKey, PLAN_LABEL,
  toast, copyText, download, csvEscape, dialog, confirmDialog, lineChart, barChart, hbars, stackBar, icons,
} from "./ui.js";

// ------------------------------------------------------------------ session
const store = {
  get: (k) => { try { return sessionStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { sessionStorage.setItem(k, v); } catch {} },
  del: (k) => { try { sessionStorage.removeItem(k); } catch {} },
};
const prefs = {
  get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
};
let token = store.get("lg_admin_token") || "";
let config = null;
let authenticating = false;
const app = document.getElementById("app");

function applyTheme(t) {
  if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t);
  else document.documentElement.removeAttribute("data-theme");
}
applyTheme(prefs.get("lg_theme"));
function toggleTheme() {
  const cur = document.documentElement.getAttribute("data-theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const next = cur === "dark" ? "light" : "dark";
  applyTheme(next); prefs.set("lg_theme", next);
}

class ApiError extends Error { constructor(status, code, msg) { super(msg); this.status = status; this.code = code; } }
async function api(method, path, body) {
  let res;
  try {
    res = await fetch("/admin/api" + path, {
      method,
      headers: { authorization: "Bearer " + token, ...(body !== undefined ? { "content-type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch { throw new ApiError(0, "network", "Cannot reach the server"); }
  let data = null;
  try { data = await res.json(); } catch {}
  if (res.status === 401) { if (!authenticating) logout(); throw new ApiError(401, "unauthorized", "Session ended"); }
  if (!res.ok) throw new ApiError(res.status, data?.error?.code || "error", data?.error?.message || `Request failed (${res.status})`);
  return data;
}
const guard = (fn) => async (...a) => { try { return await fn(...a); } catch (e) { if (e.status !== 401) toast(e.message, true); } };

function logout() { token = ""; store.del("lg_admin_token"); showLogin(); }

// -------------------------------------------------------------------- login
function showLogin(error) {
  clear(app);
  const input = h("input", { class: "input", type: "password", placeholder: "Admin token", autocomplete: "current-password", "aria-label": "Admin token" });
  const err = h("div", { class: "notice bad " + (error ? "" : "hidden"), role: "alert" }, error || "");
  const submit = async (e) => {
    e.preventDefault();
    token = input.value.trim();
    if (!token) return;
    authenticating = true;
    try { config = await api("GET", "/config"); store.set("lg_admin_token", token); authenticating = false; start(); }
    catch (ex) { authenticating = false; token = ""; if (ex.status !== 401) { err.textContent = ex.message; err.classList.remove("hidden"); } else { err.textContent = "That token was not accepted."; err.classList.remove("hidden"); } }
  };
  app.append(h("div", { class: "login" }, h("form", { class: "panel box", onsubmit: submit },
    h("div", { class: "login-logo" }, brandLogo()),
    h("h1", null, "License admin"),
    h("p", { class: "muted", style: { margin: "6px 0 18px" } }, "Enter the admin token to continue. It is kept only for this browser tab."),
    err, h("div", { class: "field" }, input), h("button", { class: "btn primary", type: "submit", style: { width: "100%", justifyContent: "center" } }, "Sign in"))));
  input.focus();
}

// -------------------------------------------------------------------- shell
const NAV = [
  ["overview", "Overview", icons.overview], ["licenses", "Licenses", icons.licenses], ["devices", "Devices", icons.devices],
  ["plans", "Plans", icons.plans], ["orders", "Orders", icons.orders], ["integrations", "Integrations", icons.plug],
  ["announcements", "Announcements", icons.announce], ["releases", "Releases", icons.releases], ["audit", "Audit log", icons.audit], ["settings", "Settings", icons.settings],
];
let main;
// theme-aware wordmark: CSS shows the light-UI or dark-UI image
const brandLogo = () => h("span", { class: "brand-logo", role: "img", "aria-label": "LeadOutreach" },
  h("img", { class: "logo-light", src: "logo-for-light-ui.png", alt: "" }), h("img", { class: "logo-dark", src: "logo-for-dark-ui.png", alt: "" }));
function shell() {
  clear(app);
  main = h("main", { class: "main", id: "main" });
  app.append(h("div", { class: "shell" },
    h("aside", { class: "side" },
      h("div", { class: "brand" }, brandLogo(), h("span", { class: "brand-sub" }, "Licenses")),
      h("nav", { class: "nav", "aria-label": "Sections" }, NAV.map(([id, label, ic]) => h("a", { href: "#/" + id, "data-nav": id }, ic(), label))),
      h("div", { class: "spacer" }),
      h("div", { class: "foot" },
        h("button", { class: "btn sm", onclick: toggleTheme, title: "Toggle light/dark" }, icons.sun(), "Theme"),
        h("button", { class: "btn sm", onclick: logout }, icons.logout(), "Sign out"))),
    main));
}
function setActive(id) { document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === id)); }
function pageHead(title, sub, ...actions) {
  return h("div", { class: "page-head" }, h("div", null, h("h1", null, title), sub && h("p", null, sub)), h("div", { class: "row" }, actions));
}
const loading = () => h("div", { class: "empty" }, "Loading...");
function table(cols, rows, { empty = "Nothing here yet", onRow } = {}) {
  if (!rows.length) return h("div", { class: "table-wrap" }, h("div", { class: "empty" }, empty));
  return h("div", { class: "table-wrap" }, h("table", null,
    h("thead", null, h("tr", null, cols.map((c) => h("th", { class: c.cls || "" }, c.label)))),
    h("tbody", null, rows.map((r) => h("tr", { class: onRow ? "click" : "", onclick: onRow ? (e) => { if (!e.target.closest("button,a,input")) onRow(r); } : null },
      cols.map((c) => h("td", { class: (c.cls || "") + (c.wrap ? " wrap" : "") }, c.render(r))))))));
}

// ------------------------------------------------------------------ overview
async function viewOverview() {
  main.append(pageHead("Overview", "Live picture of activations and usage."));
  const body = h("div", null, loading()); main.append(body);
  const [o, ser, heavy] = await Promise.all([api("GET", "/stats/overview"), api("GET", "/stats/series?days=30"), api("GET", "/stats/heavy-users")]);
  clear(body);
  const card = (label, value, sub) => h("div", { class: "card" }, h("div", { class: "label" }, label), h("div", { class: "value" }, fmtNum(value)), sub && h("div", { class: "sub" }, sub));
  body.append(h("div", { class: "cards" },
    card("Active devices (24 h)", o.devices.active_24h, "of " + fmtNum(o.devices.total) + " bound devices"),
    card("Active devices (7 d)", o.devices.active_7d), card("Active devices (30 d)", o.devices.active_30d),
    card("Total licenses", o.licenses.total, fmtNum(o.licenses.by_status.active) + " active"),
    card("Unredeemed keys", o.licenses.unredeemed, "generated, not yet activated"),
    card("Expiring soon", o.licenses.expiring_soon, fmtNum(o.licenses.expiring_active) + " terms + " + fmtNum(o.licenses.expiring_unredeemed) + " unredeemed (7 d)")));

  const rangeBox = h("div", { class: "panel-body" });
  const drawSeries = (data) => {
    const labels = data.series.map((x) => x.day);
    clear(rangeBox).append(lineChart({ labels, series: [
      { name: "Daily active", values: data.series.map((x) => x.dau), area: true },
      { name: "Weekly active", values: data.series.map((x) => x.wau) },
      { name: "Monthly active", values: data.series.map((x) => x.mau) }] }));
  };
  drawSeries(ser);
  const seg = h("div", { class: "seg" }, [14, 30, 90].map((d) => h("button", { class: d === 30 ? "on" : "", onclick: guard(async (e) => {
    seg.querySelectorAll("button").forEach((b) => b.classList.remove("on")); e.currentTarget.classList.add("on");
    drawSeries(await api("GET", "/stats/series?days=" + d));
  }) }, d + " d")));
  body.append(h("div", { class: "panel", style: { marginBottom: "16px" } }, h("div", { class: "panel-head" }, h("h2", null, "Active devices over time"), seg), rangeBox));

  const u = o.usage;
  body.append(h("div", { class: "grid-3" },
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Version distribution"), h("span", { class: "muted small" }, "devices seen in 30 d")),
      hbars(o.versions.map((v) => ({ label: v.version, n: v.n })))),
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Countries"), h("span", { class: "muted small" }, "from request headers")),
      hbars(o.countries.map((v) => ({ label: v.country, n: v.n })))),
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Licenses"), h("span", { class: "muted small" }, fmtNum(o.licenses.total) + " total")),
      h("h3", { style: { margin: "0 0 8px" } }, "By status"),
      stackBar([{ label: "active", n: o.licenses.by_status.active, color: "var(--ok)" }, { label: "unused", n: o.licenses.by_status.unused, color: "var(--info)" },
        { label: "expired", n: o.licenses.by_status.expired, color: "var(--warn)" }, { label: "revoked", n: o.licenses.by_status.revoked, color: "var(--bad)" }]),
      h("h3", { style: { margin: "18px 0 8px" } }, "By plan"),
      stackBar([{ label: "1 week", n: o.licenses.by_plan.week, color: "var(--c3)" }, { label: "1 year", n: o.licenses.by_plan.year, color: "var(--c1)" }, { label: "lifetime", n: o.licenses.by_plan.lifetime, color: "var(--c2)" }, { label: "custom", n: o.licenses.by_plan.custom || 0, color: "var(--c4)" }]))));

  const sums = (k) => ser.series.reduce((a, x) => a + x[k], 0);
  body.append(h("div", { class: "grid-2" },
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Aggregate usage"), h("span", { class: "muted small" }, fmtNum(u.opted_in_licenses) + " opted-in installs")),
      h("div", { class: "big-stat" }, h("span", { class: "muted" }, "Leads stored (latest counters)"), h("b", null, fmtNum(u.leads_total))),
      h("div", { class: "big-stat" }, h("span", { class: "muted" }, "Leads added, last 7 d / 30 d"), h("b", null, fmtNum(u.last_7d.leads) + " / " + fmtNum(u.last_30d.leads))),
      h("div", { class: "big-stat" }, h("span", { class: "muted" }, "Messages sent, last 7 d / 30 d"), h("b", null, fmtNum(u.last_7d.sent) + " / " + fmtNum(u.last_30d.sent))),
      h("div", { class: "big-stat" }, h("span", { class: "muted" }, "Messages failed, last 30 d"), h("b", null, fmtNum(u.last_30d.failed))),
      h("div", { class: "big-stat" }, h("span", { class: "muted" }, "Projects across installs"), h("b", null, fmtNum(u.projects)))),
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Leads added per day"), h("span", { class: "muted small" }, fmtNum(sums("leads_added")) + " in 30 d")),
      barChart({ labels: ser.series.map((x) => x.day), values: ser.series.map((x) => x.leads_added), name: "leads", height: 190 }),
      h("div", { class: "panel-head", style: { margin: "14px 0 6px" } }, h("h2", null, "Messages sent per day"), h("span", { class: "muted small" }, fmtNum(sums("messages_sent")) + " in 30 d")),
      barChart({ labels: ser.series.map((x) => x.day), values: ser.series.map((x) => x.messages_sent), name: "messages", color: "var(--c2)", height: 150 }))));

  body.append(h("div", { class: "grid-2" },
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Recent activations")),
      table([
        { label: "Key", render: (r) => h("span", { class: "mono" }, "…" + r.key_hint) }, { label: "Plan", render: (r) => planBadge(r.plan, r.term_seconds) },
        { label: "Customer", render: (r) => r.customer_name || h("span", { class: "muted" }, "-") },
        { label: "When", render: (r) => ago(r.ts) }, { label: "Country", render: (r) => r.country || "-" }, { label: "Version", render: (r) => r.app_version || "-" },
      ], o.recent_activations, { empty: "No activations yet", onRow: (r) => (location.hash = "#/licenses/" + r.id) })),
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Heavy users"), h("span", { class: "muted small" }, "last 30 d, opted-in only")),
      table([
        { label: "License", render: (r) => h("span", null, r.customer_name || h("span", { class: "mono" }, "…" + r.key_hint)) },
        { label: "Leads added", cls: "num right", render: (r) => fmtNum(r.leads_added) }, { label: "Messages", cls: "num right", render: (r) => fmtNum(r.messages_sent) },
        { label: "Days", cls: "num right", render: (r) => fmtNum(r.active_days) },
      ], heavy.users.slice(0, 10), { empty: "No usage reports yet", onRow: (r) => (location.hash = "#/licenses/" + r.id) }))));
}

// ------------------------------------------------------------------ licenses
const licState = { q: "", status: "", plan: "", offset: 0, batch: "" };
const sel = new Map(); // selected licenses: id -> { id, status }

/** Styled delete confirmation. `byStatus` is {status: n}; active keys need a typed DELETE. Resolves true when deleted. */
function deleteDialog({ byStatus, request, title = "Delete license keys?" }) {
  return new Promise((resolve) => {
    const total = Object.values(byStatus).reduce((a, b) => a + b, 0);
    const active = byStatus.active || 0;
    let finished = false;
    const typed = h("input", { class: "input", placeholder: "Type DELETE to confirm", "aria-label": "Type DELETE to confirm", autocomplete: "off", style: { marginTop: "10px" } });
    const go = h("button", { class: "btn danger", "data-role": "confirm-delete", disabled: active > 0 }, `Delete ${fmtNum(total)} key${total === 1 ? "" : "s"}`);
    const cancel = h("button", { class: "btn" }, "Cancel");
    const body = h("div", null,
      h("p", { style: { margin: "0 0 10px" } }, `${fmtNum(total)} license key${total === 1 ? "" : "s"} will be permanently deleted, along with their devices, usage history and activation log.`),
      h("div", { class: "row", style: { marginBottom: "10px" } }, Object.entries(byStatus).map(([st, n]) => h("span", { class: "row", style: { gap: "6px" } }, statusBadge(st), h("span", null, fmtNum(n))))),
      h("p", { class: "muted small", style: { margin: 0 } }, "This cannot be undone. A deleted key can never be activated again."),
      active > 0 ? h("div", { class: "notice-danger" }, h("strong", null, `${fmtNum(active)} of these ${active === 1 ? "is" : "are"} ACTIVE. `), "The customer's app will stop working at its next check. This cannot be undone.", typed) : null);
    if (active > 0) typed.addEventListener("input", () => { go.disabled = typed.value.trim() !== "DELETE"; });
    const d = dialog({ title, body, actions: [{ el: cancel }, { el: go }], onClose: () => { if (!finished) resolve(false); } });
    cancel.onclick = () => d.close();
    go.onclick = async () => {
      go.disabled = true; cancel.disabled = true;
      try {
        const r = await api("POST", "/licenses/bulk-delete", { ...request, confirm: true, include_active: active > 0 });
        finished = true; d.close();
        const extra = (r.skipped_active ? `, ${r.skipped_active} active skipped` : "") + (r.not_found ? `, ${r.not_found} already gone` : "");
        toast(`Deleted ${fmtNum(r.deleted)} key${r.deleted === 1 ? "" : "s"}${extra}`);
        resolve(true);
      } catch (e) { toast(e.message, true); go.disabled = active > 0 && typed.value.trim() !== "DELETE"; cancel.disabled = false; }
    };
  });
}
/** Ask the server how many keys a filter would delete (no changes made), then confirm. */
async function deleteByFilter(filter, label, after) {
  const r = await api("POST", "/licenses/bulk-delete", { filter, dry_run: true });
  if (!r.would_delete) { toast(`No ${label} to delete`); return; }
  if (await deleteDialog({ byStatus: r.by_status, request: { filter } })) await after();
}
async function viewLicenses() {
  const searchBox = h("input", { class: "input", type: "search", placeholder: "Search customer, e-mail, note, id, key ending...", value: licState.q, "aria-label": "Search licenses", style: { maxWidth: "340px" } });
  const status = h("select", { class: "input", "aria-label": "Filter by status", style: { width: "auto" } }, ["", "unused", "active", "expired", "revoked"].map((v) => h("option", { value: v, selected: v === licState.status }, v ? "Status: " + v : "All statuses")));
  const plan = h("select", { class: "input", "aria-label": "Filter by plan", style: { width: "auto" } }, ["", "week", "year", "lifetime", "custom"].map((v) => h("option", { value: v, selected: v === licState.plan }, v ? "Plan: " + PLAN_LABEL[v] : "All plans")));
  main.append(pageHead("Licenses", "Every key you have generated. Raw keys are never stored, only their hashes.",
    h("button", { class: "btn primary", onclick: guard(() => generateDialog(reload)) }, "+ Generate keys")));
  main.append(h("div", { class: "row", style: { marginBottom: "14px" } }, searchBox, status, plan,
    licState.batch ? h("button", { class: "btn sm", onclick: () => { licState.batch = ""; reload(); } }, "Batch: " + licState.batch.slice(0, 14) + " ✕") : null));
  const days = h("input", { class: "input", type: "number", min: "0", value: "30", "aria-label": "Older than days", style: { width: "64px", padding: "3px 6px" } });
  main.append(h("div", { class: "row small", style: { marginBottom: "14px" } }, h("span", { class: "muted" }, "Clean up:"),
    h("button", { class: "btn sm danger", onclick: guard(() => deleteByFilter({ status: "revoked" }, "revoked keys", reload)) }, "Delete all revoked keys"),
    h("button", { class: "btn sm danger", onclick: guard(() => { const n = Math.max(0, parseInt(days.value, 10) || 0); return deleteByFilter({ status: "unused", older_than_days: n }, `unused keys older than ${n} days`, reload); }) }, "Delete unused keys older than"),
    days, h("span", { class: "muted" }, "days")));
  const bar = h("div", { class: "bulkbar", hidden: true });
  main.append(bar);
  const holder = h("div", null, loading()); main.append(holder);
  let d = { licenses: [], total: 0 };
  const filterParams = () => { const p = new URLSearchParams(); for (const k of ["q", "status", "plan", "batch"]) if (licState[k]) p.set(k, licState[k]); return p; };
  function renderBar() {
    clear(bar);
    if (!sel.size) { bar.hidden = true; return; }
    bar.hidden = false;
    const allOnPage = d.licenses.length > 0 && d.licenses.every((l) => sel.has(l.id));
    const cap = Math.min(d.total, 500);
    bar.append(...[h("strong", null, `${fmtNum(sel.size)} selected`),
      allOnPage && d.total > d.licenses.length && sel.size < cap ? h("button", { class: "btn sm ghost", onclick: guard(selectFiltered) }, `Select all ${fmtNum(cap)} filtered${d.total > 500 ? " (max 500)" : ""}`) : null,
      h("button", { class: "btn sm ghost", onclick: () => { sel.clear(); render(); } }, "Clear"),
      h("button", { class: "btn sm danger", onclick: guard(bulkDelete) }, `Delete selected (${sel.size})`)].filter(Boolean));
  }
  async function selectFiltered() {
    for (let off = 0; off < Math.min(d.total, 500); off += 200) {
      const p = filterParams(); p.set("limit", "200"); p.set("offset", String(off));
      const r = await api("GET", "/licenses?" + p);
      for (const l of r.licenses) if (sel.size < 500) sel.set(l.id, { id: l.id, status: l.status });
    }
    render();
  }
  async function bulkDelete() {
    const byStatus = {}; for (const v of sel.values()) byStatus[v.status] = (byStatus[v.status] || 0) + 1;
    if (await deleteDialog({ byStatus, request: { ids: [...sel.keys()] } })) { sel.clear(); await reload(); }
  }
  function render() {
    clear(holder).append(licenseTable(d.licenses, reload, render));
    holder.append(h("div", { class: "pager" }, h("span", null, `${fmtNum(d.total)} license${d.total === 1 ? "" : "s"}`),
      h("div", { class: "row" },
        h("button", { class: "btn sm", disabled: licState.offset === 0, onclick: () => { licState.offset = Math.max(0, licState.offset - 25); reload(); } }, "Previous"),
        h("button", { class: "btn sm", disabled: licState.offset + 25 >= d.total, onclick: () => { licState.offset += 25; reload(); } }, "Next"))));
    renderBar();
  }
  async function reload() {
    const p = filterParams(); p.set("limit", "25"); p.set("offset", String(licState.offset));
    d = await api("GET", "/licenses?" + p);
    if (!d.licenses.length && licState.offset > 0) { licState.offset = Math.max(0, licState.offset - 25); return reload(); }
    render();
  }
  const rl = guard(reload);
  let t; searchBox.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => { licState.q = searchBox.value.trim(); licState.offset = 0; sel.clear(); rl(); }, 250); });
  status.addEventListener("change", () => { licState.status = status.value; licState.offset = 0; sel.clear(); rl(); });
  plan.addEventListener("change", () => { licState.plan = plan.value; licState.offset = 0; sel.clear(); rl(); });
  sel.clear();
  await reload();
}

function licenseTable(rows, reload, rerender) {
  const allOn = rows.length > 0 && rows.every((l) => sel.has(l.id));
  const head = h("input", { type: "checkbox", "aria-label": "Select all on this page", checked: allOn, onchange: (e) => { for (const l of rows) e.target.checked ? sel.set(l.id, { id: l.id, status: l.status }) : sel.delete(l.id); rerender(); } });
  return table([
    { label: head, cls: "chk", render: (l) => h("input", { type: "checkbox", "aria-label": "Select license ending " + l.key_hint, checked: sel.has(l.id), onchange: (e) => { e.target.checked ? sel.set(l.id, { id: l.id, status: l.status }) : sel.delete(l.id); rerender(); } }) },
    { label: "Key", render: (l) => h("span", { class: "mono" }, "…" + l.key_hint) },
    { label: "Plan", render: (l) => planBadge(l.plan, l.term_seconds) }, { label: "Status", render: (l) => statusBadge(l.status) },
    { label: "Customer", wrap: true, render: (l) => h("div", null, l.customer_name || h("span", { class: "muted" }, "-"), l.customer_email && h("div", { class: "muted small" }, l.customer_email)) },
    { label: "Last seen", render: (l) => ago(l.last_seen_at) }, { label: "Version", render: (l) => l.app_version || "-" }, { label: "Country", render: (l) => l.last_country || "-" },
    { label: "Term", render: (l) => l.status === "unused" && !l.activated_at ? (l.redeem_by ? "redeem by " + fmtDate(l.redeem_by) : "not started") + (l.plan === "custom" ? " (" + termLabel(l.term_seconds) + ")" : "") : l.expires_at ? fmtDate(l.expires_at) + (l.plan === "custom" && l.status === "active" ? " (" + inDays(l.expires_at) + ")" : "") : "never expires" },
    { label: "Transfers", render: (l) => h("span", { title: "used / remaining" }, fmtNum(l.transfers_used) + " used / " + fmtNum(l.transfers_remaining) + " left") },
    { label: "Emailed", render: (l) => l.emailed_at ? h("span", { class: "badge plain active", title: l.emailed_to || "" }, "sent") : h("span", { class: "muted" }, "-") },
    { label: "", cls: "right stickyr", render: (l) => h("div", { class: "row", style: { justifyContent: "flex-end", flexWrap: "nowrap" } }, ...rowActions(l, reload)) },
  ], rows, { empty: "No licenses match. Generate some keys to get started.", onRow: (l) => (location.hash = "#/licenses/" + l.id) });
}

function rowActions(l, reload) {
  const run = (fn) => guard(async () => { await fn(); await reload(); });
  const acts = [];
  if (l.status === "revoked") acts.push(h("button", { class: "btn sm", onclick: run(() => api("POST", `/licenses/${l.id}/unrevoke`).then(() => toast("License restored"))) }, "Restore"));
  else acts.push(h("button", { class: "btn sm danger", onclick: run(async () => { if (await confirmDialog("Revoke license?", "The app will stop working on its next check. You can restore it later.", "Revoke", true)) { await api("POST", `/licenses/${l.id}/revoke`); toast("License revoked"); } }) }, "Revoke"));
  acts.push(h("button", { class: "btn sm danger", onclick: guard(async () => { if (await deleteDialog({ byStatus: { [l.status]: 1 }, request: { ids: [l.id] }, title: "Delete license key?" })) { sel.delete(l.id); await reload(); } }) }, "Delete"));
  return acts;
}

// generate keys dialog + results
async function generateDialog(onDone) {
  let planList = [];
  try { planList = (await api("GET", "/plans")).plans; } catch (e) { if (e.status === 401) return; }
  let planVal = "year";
  const seg = h("div", { class: "seg", role: "radiogroup", "aria-label": "Plan" }, [["week", "7 days"], ["year", "1 year"], ["lifetime", "Lifetime"], ["custom", "Custom…"]].map(([v, l]) =>
    h("button", { type: "button", class: v === planVal ? "on" : "", role: "radio", "aria-checked": v === planVal ? "true" : "false", onclick: (e) => { planVal = v; customRow.classList.toggle("hidden", v !== "custom"); updatePreview(); seg.querySelectorAll("button").forEach((b) => { b.classList.remove("on"); b.setAttribute("aria-checked", "false"); }); e.currentTarget.classList.add("on"); e.currentTarget.setAttribute("aria-checked", "true"); } }, l)));
  const termVal = h("input", { class: "input", type: "number", min: 1, step: "any", value: "1", "aria-label": "Custom term amount", oninput: () => updatePreview() });
  const termUnit = h("select", { class: "input", "aria-label": "Custom term unit", onchange: () => updatePreview() }, [["hours", "Hours"], ["days", "Days"], ["months", "Months"]].map(([v, l]) => h("option", { value: v, selected: v === "days" }, l)));
  const termPreview = h("div", { class: "hint", role: "status" });
  const customRow = h("div", { class: "field hidden" }, h("label", null, "Custom term"),
    h("div", { class: "row", style: { flexWrap: "nowrap" } }, termVal, termUnit), termPreview);
  const UNIT_SEC = { hours: 3600, days: 86400, months: 30 * 86400 };
  const customSeconds = () => Math.round(parseFloat(termVal.value) * UNIT_SEC[termUnit.value]);
  const termProblem = () => { const s = customSeconds(); return !Number.isFinite(s) ? "Enter a number." : s < 3600 ? "The minimum is 1 hour." : s > 3650 * 86400 ? "The maximum is 10 years." : ""; };
  function updatePreview() {
    if (planVal !== "custom") return;
    const p = termProblem();
    termPreview.textContent = p || "Expires " + termLabel(customSeconds()) + " after first activation" + (termUnit.value === "months" ? " (a month counts as 30 days)." : ".");
    termPreview.style.color = p ? "var(--bad)" : "";
  }
  const qty = h("input", { class: "input", type: "number", min: 1, max: 500, value: "1" });
  const redeem = h("input", { class: "input", type: "date" });
  const transfers = h("input", { class: "input", type: "number", min: 0, max: 100, placeholder: "Default (0 for terms up to 30 days, else 1)" });
  const name = h("input", { class: "input", placeholder: "Optional" });
  const emails = h("textarea", { class: "input", placeholder: "one address per line - each gets its own key", rows: 3 });
  const note = h("input", { class: "input", placeholder: "Optional internal note" });
  const email = h("input", { type: "checkbox" });
  const providerMode = config.email_mode === "resend";
  const picker = ext.planPicker(planList, (p) => { termBlock.classList.toggle("hidden", !!p); customRow.classList.toggle("hidden", !!p || planVal !== "custom"); });
  const termBlock = h("div", { class: "field" }, h("span", { class: "lbl" }, "Plan"), seg, h("span", { class: "hint" }, "The term starts when the customer first activates the key."));
  const body = h("div", null,
    planList.length ? picker.el : null,
    termBlock,
    customRow,
    h("div", { class: "form-grid" },
      h("div", { class: "field" }, h("label", null, "Quantity"), qty),
      h("div", { class: "field" }, h("label", null, "Redeem by (optional)"), redeem, h("span", { class: "hint" }, "Unused keys stop working after this date."))),
    h("div", { class: "field" }, h("label", null, "Transfers"), transfers, h("span", { class: "hint" }, "How many times the customer may deregister and move the key to another computer. Leave empty for the default.")),
    h("div", { class: "form-grid" },
      h("div", { class: "field" }, h("label", null, "Customer name"), name), h("div", { class: "field" }, h("label", null, "Note"), note)),
    h("div", { class: "field" }, h("label", null, "Recipient e-mails"), emails, h("span", { class: "hint" }, "If filled in, one key is created per address and the quantity above is ignored.")),
    h("label", { class: "check" }, email, providerMode ? "Send each key by e-mail now" : "Prepare a ready-to-send e-mail for each key"));
  dialog({ title: "Generate license keys", subtitle: "Raw keys are shown once, right after creating them.", body, actions: [
    { label: "Cancel", onclick: (c) => c() },
    { label: "Generate", kind: "primary", onclick: guard(async (close) => {
      const tpl = picker.plan();
      const payload = tpl ? { plan_id: tpl.id, email: email.checked } : { plan: planVal, email: email.checked };
      if (tpl) {
        try { const ov = picker.overrides(); if (ov) payload.entitlements = ov; } catch (e) { toast(e.message, true); return; }
      } else if (planVal === "custom") {
        const p = termProblem();
        if (p) { toast(p, true); return; }
        payload.term_seconds = customSeconds();
      }
      const list = emails.value.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);
      if (list.length) payload.emails = list; else payload.count = parseInt(qty.value, 10) || 1;
      if (redeem.value) payload.redeem_by = Math.floor(new Date(redeem.value + "T23:59:59").getTime() / 1000);
      if (transfers.value !== "") payload.transfers = parseInt(transfers.value, 10);
      if (name.value.trim()) payload.customer_name = name.value.trim();
      if (note.value.trim()) payload.note = note.value.trim();
      const r = await api("POST", "/licenses/generate", payload);
      if (tpl) { payload.plan = r.keys[0].plan; payload.term_seconds = r.keys[0].term_seconds; payload.plan_label = tpl.name; }
      close(); resultsDialog(r, payload); onDone && onDone();
    }) }] });
}

function resultsDialog(r, req) {
  const rows = r.keys;
  const csv = () => ["key,plan,term_seconds,redeem_by,recipient,batch,email_status", ...rows.map((k) => [k.key, k.plan, k.term_seconds || "", k.redeem_by ? new Date(k.redeem_by * 1000).toISOString().slice(0, 10) : "", k.customer_email, r.batch_id, k.email ? k.email.status : ""].map(csvEscape).join(","))].join("\n");
  const list = h("div");
  const drawItem = (k) => {
    const box = h("div", { style: { borderBottom: "1px solid var(--border)", padding: "10px 0" } });
    const head = h("div", { class: "row" },
      h("span", { class: "keybox grow" }, k.key), planBadge(k.plan, k.term_seconds), k.customer_email && h("span", { class: "muted small" }, k.customer_email),
      h("button", { class: "btn sm", onclick: () => copyText(k.key, "Key copied") }, "Copy"));
    box.append(head);
    if (k.email) box.append(emailBlock(k));
    return box;
  };
  const emailBlock = (k) => {
    const e = k.email, wrap = h("div", { style: { marginTop: "8px" } });
    if (e.mode === "resend") {
      wrap.append(h("div", { class: "row" }, h("span", { class: "badge plain " + (e.status === "sent" ? "active" : "revoked") }, e.status === "sent" ? "e-mail sent to " + e.to : "e-mail failed"), e.error && h("span", { class: "muted small" }, e.error)));
      return wrap;
    }
    const mailto = "mailto:" + encodeURIComponent(k.customer_email || "") + "?subject=" + encodeURIComponent(e.subject) + "&body=" + encodeURIComponent(e.body.replace(/\n/g, "\r\n"));
    wrap.append(h("details", null, h("summary", { class: "muted small", style: { cursor: "pointer" } }, "E-mail template"),
      h("div", { class: "muted small", style: { marginTop: "6px" } }, "Subject: ", h("b", null, e.subject)), h("pre", { class: "tpl" }, e.body),
      h("div", { class: "row" },
        h("button", { class: "btn sm", onclick: () => copyText(e.subject + "\n\n" + e.body, "Template copied") }, "Copy"),
        h("a", { class: "btn sm", href: mailto, onclick: guard(() => api("POST", `/licenses/${k.id}/mark-emailed`, { to: k.customer_email })) }, "Open in mail app"))));
    return wrap;
  };
  rows.forEach((k) => list.append(drawItem(k)));
  dialog({ wide: true, title: `${rows.length} key${rows.length === 1 ? "" : "s"} generated`, subtitle: `${req.plan_label ? req.plan_label + " - " + planText(req.plan, req.term_seconds) : planText(req.plan, req.term_seconds)} - batch ${r.batch_id}`,
    body: h("div", null, h("div", { class: "notice" }, "Copy or download these keys now. For security only their hashes are stored, so they cannot be shown again."), list),
    actions: [
      { label: "Copy all keys", onclick: () => copyText(rows.map((k) => k.key).join("\n"), rows.length + " keys copied") },
      { label: "Download CSV", onclick: () => download(`leadgen-keys-${r.batch_id}.csv`, csv()) },
      { label: "Done", kind: "primary", onclick: (c) => c() }] });
}

// ------------------------------------------------------------ license detail
async function viewLicense(id) {
  const body = h("div", null, loading()); main.append(body);
  const d = await api("GET", "/licenses/" + id);
  const l = d.license;
  clear(body);
  const refresh = () => { clear(main); viewLicense(id).catch((e) => toast(e.message, true)); };
  const run = (fn) => guard(async () => { await fn(); refresh(); });
  const actions = [
    h("button", { class: "btn", onclick: () => emailKeyDialog(l, refresh) }, "E-mail key"),
    h("button", { class: "btn", onclick: () => extendDialog(l, refresh) }, "Extend"),
    h("button", { class: "btn", onclick: () => transfersDialog(l, refresh) }, "Adjust transfers"),
    l.machine_short ? h("button", { class: "btn", onclick: run(async () => { if (await confirmDialog("Reset device?", "Frees the single computer binding so the customer can activate on a new machine. The term clock is NOT restarted. This is recorded in the audit log.", "Reset device")) { await api("POST", `/licenses/${id}/reset-device`); toast("Device binding cleared"); } else throw Object.assign(new Error("cancel"), { status: 401 }); }) }, "Reset device") : null,
    l.status === "revoked" ? h("button", { class: "btn", onclick: run(() => api("POST", `/licenses/${id}/unrevoke`)) }, "Restore") : h("button", { class: "btn danger", onclick: run(async () => { if (await confirmDialog("Revoke license?", "The app stops working on its next check.", "Revoke", true)) await api("POST", `/licenses/${id}/revoke`); else throw Object.assign(new Error("cancel"), { status: 401 }); }) }, "Revoke"),
    h("button", { class: "btn danger", onclick: guard(async () => { if (await deleteDialog({ byStatus: { [l.status]: 1 }, request: { ids: [id] }, title: "Delete license key?" })) location.hash = "#/licenses"; }) }, "Delete")];
  main.replaceChildren(pageHead(h("span", null, h("a", { href: "#/licenses", class: "muted", style: { fontWeight: 500 } }, "Licenses / "), h("span", { class: "keybox" }, maskKey(l.key_hint))), null, ...actions));
  main.append(body);
  const dev = d.device;
  const u = l.usage;
  body.append(h("div", { class: "grid-2" },
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "License"), h("div", { class: "row" }, l.plan_name && h("span", { class: "badge plan" }, l.plan_name), planBadge(l.plan, l.term_seconds), statusBadge(l.status))),
      h("dl", { class: "kv" },
        h("dt", null, "Customer"), h("dd", null, l.customer_name || "-"), h("dt", null, "E-mail"), h("dd", null, l.customer_email || "-"),
        h("dt", null, "Note"), h("dd", null, l.notes || "-"), h("dt", null, "Created"), h("dd", null, fmtDateTime(l.created_at)),
        h("dt", null, "Activated"), h("dd", null, l.activated_at ? fmtDateTime(l.activated_at) : "not yet"),
        l.plan === "custom" && h("dt", null, "Term"), l.plan === "custom" && h("dd", null, termLabel(l.term_seconds) + " from first activation"),
        h("dt", null, "Expires"), h("dd", null, l.plan === "lifetime" ? "never" : l.expires_at ? fmtDateTime(l.expires_at) + " (" + inDays(l.expires_at) + ")" : l.redeem_by ? "term not started (redeem by " + fmtDate(l.redeem_by) + ")" : "term not started"),
        h("dt", null, "Transfers"), h("dd", null, fmtNum(l.transfers_used) + " used, " + fmtNum(l.transfers_remaining) + " remaining"),
        h("dt", null, "Activations"), h("dd", null, fmtNum(l.activation_count)), h("dt", null, "E-mailed"), h("dd", null, l.emailed_at ? fmtDateTime(l.emailed_at) + (l.emailed_to ? " to " + l.emailed_to : "") : "no"),
        h("dt", null, "Batch"), h("dd", null, l.batch_id ? h("a", { href: "#/licenses", onclick: () => { licState.batch = l.batch_id; licState.offset = 0; } }, l.batch_id) : "-"))),
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Device"), dev ? h("span", { class: "badge plain active" }, "bound") : h("span", { class: "badge plain" }, "none")),
      dev ? h("dl", { class: "kv" },
        h("dt", null, "Machine id"), h("dd", { class: "mono" }, dev.machine_short + "…"), h("dt", null, "First seen"), h("dd", null, fmtDateTime(dev.first_seen)),
        h("dt", null, "Last seen"), h("dd", null, fmtDateTime(dev.last_seen) + " (" + ago(dev.last_seen) + ")"), h("dt", null, "App version"), h("dd", null, dev.app_version || "-"),
        h("dt", null, "OS"), h("dd", null, dev.os || "-"), h("dt", null, "Country"), h("dd", null, dev.country || "-"),
        h("dt", null, "Shares stats"), h("dd", null, l.stats_opt_in ? "yes" : "no"))
        : h("div", { class: "muted" }, "No computer is bound to this key."))));
  body.append(ext.entitlementsPanel(l, refresh));
  const daily = d.usage_daily;
  const days = lastDays(60);
  const byDay = Object.fromEntries(daily.map((x) => [x.day, x]));
  body.append(h("div", { class: "grid-2" },
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Usage timeline"), h("span", { class: "muted small" }, "last 60 days")),
      daily.length ? lineChart({ labels: days, series: [
        { name: "Leads added", values: days.map((x) => byDay[x]?.leads_added || 0), area: true }, { name: "Messages sent", values: days.map((x) => byDay[x]?.messages_sent || 0) },
        { name: "Launches", values: days.map((x) => byDay[x]?.launches || 0) }] }) : h("div", { class: "muted" }, "No usage yet.")),
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Latest usage snapshot"), h("span", { class: "muted small" }, u ? "opted in" : "not sharing")),
      u ? h("dl", { class: "kv" }, ...Object.entries({ "Leads stored": u.leads_total, "Projects": u.projects_count, "Active days (30 d)": u.active_days_30, "WhatsApp accounts": u.whatsapp_accounts, "E-mail accounts": u.email_accounts, "OS": u.os }).flatMap(([k, v]) => [h("dt", null, k), h("dd", null, v === undefined ? "-" : typeof v === "number" ? fmtNum(v) : String(v))]))
        : h("div", { class: "muted" }, "This install does not share usage statistics."))));
  body.append(h("div", { class: "panel", style: { marginBottom: "16px" } }, h("div", { class: "panel-head" }, h("h2", null, "Activation log")),
    table([{ label: "When", render: (r) => fmtDateTime(r.ts) }, { label: "Event", render: (r) => r.event }, { label: "Result", render: (r) => h("span", { class: "badge plain " + (r.result === "ok" ? "active" : "revoked") }, r.result) },
      { label: "Machine", render: (r) => h("span", { class: "mono" }, r.machine_short || "-") }, { label: "Version", render: (r) => r.app_version || "-" }, { label: "Country", render: (r) => r.country || "-" }],
    d.activation_log, { empty: "No logged events (successful heartbeats are not logged, to save writes)." })));
  if (d.devices.length > 1) body.append(h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Device history")),
    table([{ label: "Machine", render: (r) => h("span", { class: "mono" }, r.machine_short) }, { label: "First seen", render: (r) => fmtDateTime(r.first_seen) }, { label: "Last seen", render: (r) => fmtDateTime(r.last_seen) },
      { label: "Released", render: (r) => r.released_at ? fmtDateTime(r.released_at) : "current" }], d.devices)));
}
function lastDays(n) { const out = []; const now = Date.now(); for (let i = n - 1; i >= 0; i--) out.push(new Date(now - i * 86400000).toISOString().slice(0, 10)); return out; }

function transfersDialog(l, done) {
  const v = h("input", { class: "input", type: "number", min: 0, max: 100, value: String(l.transfers_remaining) });
  dialog({ title: "Adjust transfers", subtitle: `${l.transfers_used} used so far`,
    body: h("div", null, h("div", { class: "field" }, h("label", null, "Transfers remaining"), v),
      h("p", { class: "muted small" }, "A transfer lets the customer deregister this key from their computer and activate it on another. The term clock is never restarted. Changes are audit-logged.")),
    actions: [{ label: "Cancel", onclick: (c) => c() }, { label: "Save", kind: "primary", onclick: guard(async (c) => { await api("POST", `/licenses/${l.id}/transfers`, { value: parseInt(v.value, 10) }); c(); toast("Transfers updated"); done(); }) }] });
}

function extendDialog(l, done) {
  const days = h("input", { class: "input", type: "number", min: 1, max: 3650, value: "30" });
  const preset = (n) => h("button", { type: "button", class: "btn sm", onclick: () => (days.value = String(n)) }, "+" + n + " d");
  dialog({ title: "Extend license", subtitle: l.plan === "lifetime" ? "Lifetime licenses never expire." : undefined,
    body: h("div", null, h("div", { class: "field" }, h("label", null, "Days to add"), days), h("div", { class: "row" }, preset(7), preset(30), preset(90), preset(365)),
      h("p", { class: "muted small" }, "Counts from the current expiry, or from today if it already ended (this also revives an expired license).")),
    actions: [{ label: "Cancel", onclick: (c) => c() }, { label: "Extend", kind: "primary", onclick: guard(async (c) => { await api("POST", `/licenses/${l.id}/extend`, { days: parseInt(days.value, 10) }); c(); toast("License extended"); done(); }) }] });
}

function emailKeyDialog(l, done) {
  const key = h("input", { class: "input", placeholder: "LOUT-XXXX-XXXX-XXXX-XXXX-XXXX", autocomplete: "off", spellcheck: "false" });
  const to = h("input", { class: "input", type: "email", value: l.customer_email || "", placeholder: "customer@example.com" });
  const out = h("div");
  const send = async (confirm) => {
    try {
      const r = await api("POST", `/licenses/${l.id}/email`, { key: key.value, to: to.value || undefined, confirm });
      const e = r.email; clear(out);
      if (e.mode === "resend") out.append(h("div", { class: "notice " + (e.status === "sent" ? "info" : "bad") }, e.status === "sent" ? "Sent to " + e.to : "Sending failed: " + (e.error || "unknown error")));
      else {
        const mailto = "mailto:" + encodeURIComponent(to.value || "") + "?subject=" + encodeURIComponent(e.subject) + "&body=" + encodeURIComponent(e.body.replace(/\n/g, "\r\n"));
        out.append(h("div", { class: "muted small" }, "Subject: ", h("b", null, e.subject)), h("pre", { class: "tpl" }, e.body), h("div", { class: "row" },
          h("button", { class: "btn sm", onclick: () => copyText(e.subject + "\n\n" + e.body, "Template copied") }, "Copy"),
          h("a", { class: "btn sm primary", href: mailto, onclick: guard(async () => { await api("POST", `/licenses/${l.id}/mark-emailed`, { to: to.value || undefined }); }) }, "Open in mail app")));
      }
    } catch (ex) {
      if (ex.code === "already_emailed" && (await confirmDialog("Already e-mailed", "This key was already e-mailed. Send it again?", "Send again"))) return send(true);
      if (ex.status !== 401 && ex.code !== "already_emailed") toast(ex.message, true);
    }
  };
  dialog({ wide: true, title: "E-mail license key", subtitle: config.email_mode === "resend" ? "Sends through your configured provider." : "No provider configured - you get a ready-to-send template.",
    body: h("div", null, h("div", { class: "notice info" }, "Raw keys are not stored. Paste the key you want to send; it is checked against this license and never saved."),
      h("div", { class: "field" }, h("label", null, "License key"), key), h("div", { class: "field" }, h("label", null, "Recipient"), to), out),
    actions: [{ label: "Close", onclick: (c) => { c(); done(); } }, { label: config.email_mode === "resend" ? "Send" : "Prepare e-mail", kind: "primary", onclick: () => send(false) }] });
}

// ------------------------------------------------------------------- devices
const devState = { active: "7d" };
async function viewDevices() {
  const seg = h("div", { class: "seg" }, [["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"], ["all", "All"]].map(([v, l]) => h("button", { class: v === devState.active ? "on" : "", onclick: (e) => {
    devState.active = v; seg.querySelectorAll("button").forEach((b) => b.classList.remove("on")); e.currentTarget.classList.add("on"); rl();
  } }, l)));
  main.append(pageHead("Devices", "Computers bound to a license and when they last checked in.", seg));
  const showInactive = h("input", { type: "checkbox", checked: store.get("lg_dev_inactive") === "1", "aria-label": "Show revoked and expired" });
  showInactive.addEventListener("change", () => { store.set("lg_dev_inactive", showInactive.checked ? "1" : "0"); rl(); });
  main.append(h("div", { class: "row small", style: { marginBottom: "14px" } },
    h("label", { class: "row", style: { gap: "6px" } }, showInactive, "Show revoked/expired"),
    h("span", { class: "muted" }, "Clean up:"),
    h("button", { class: "btn sm danger", onclick: guard(async () => {
      const r = await api("POST", "/devices/remove-inactive", { dry_run: true });
      if (!r.would_remove) { toast("No revoked or expired device records to remove"); return; }
      if (await confirmDialog("Remove device records?", `${fmtNum(r.would_remove)} device record${r.would_remove === 1 ? "" : "s"} of revoked or expired licenses will be removed with their usage history. The licenses themselves and all active devices are untouched.`, `Remove ${fmtNum(r.would_remove)}`, true)) {
        const d = await api("POST", "/devices/remove-inactive", { confirm: true }); toast(`Removed ${fmtNum(d.removed)} device record${d.removed === 1 ? "" : "s"}`); await reload();
      }
    }) }, "Remove all revoked devices")));
  const holder = h("div", null, loading()); main.append(holder);
  const reload = async () => {
    const d = await api("GET", `/devices?active=${devState.active}&limit=100${showInactive.checked ? "&include_inactive=1" : ""}`);
    clear(holder).append(table([
      { label: "License", render: (x) => h("div", null, x.customer_name || h("span", { class: "mono" }, "…" + x.key_hint), h("div", { class: "muted small" }, PLAN_LABEL[x.plan] + " - " + x.status)) },
      { label: "Last seen", render: (x) => h("span", { title: fmtDateTime(x.last_seen) }, ago(x.last_seen)) }, { label: "Version", render: (x) => x.app_version || "-" },
      { label: "Country", render: (x) => x.country || "-" }, { label: "OS", render: (x) => x.os || "-" },
      { label: "Leads", cls: "num right", render: (x) => x.usage ? fmtNum(x.usage.leads_total) : h("span", { class: "muted" }, "n/a") },
      { label: "Projects", cls: "num right", render: (x) => x.usage ? fmtNum(x.usage.projects_count) : h("span", { class: "muted" }, "n/a") },
      { label: "Active days (30)", cls: "num right", render: (x) => x.usage ? fmtNum(x.usage.active_days_30) : h("span", { class: "muted" }, "n/a") },
      { label: "First seen", render: (x) => fmtDate(x.first_seen) },
      { label: "", cls: "right", render: (x) => (x.status === "revoked" || x.status === "expired") ? h("button", { class: "btn sm danger", onclick: guard(async () => {
        if (await confirmDialog("Remove device record?", "Removes this computer's record and its usage history. The license itself is not deleted.", "Remove", true)) { await api("DELETE", `/devices/${x.id}?confirm=true`); toast("Device record removed"); await reload(); }
      }) }, "Remove record") : null }],
    d.devices, { empty: "No devices in this window.", onRow: (x) => (location.hash = "#/licenses/" + x.license_id) }), h("div", { class: "pager" }, h("span", null, fmtNum(d.total) + " device" + (d.total === 1 ? "" : "s"))));
  };
  const rl = guard(reload);
  await reload();
}

// ------------------------------------------------------------- announcements
async function viewAnnouncements() {
  main.append(pageHead("Announcements", "Messages and update notices shown inside the desktop app."));
  const holder = h("div", null, loading()); main.append(holder);
  const load = async () => {
    const d = await api("GET", "/announcements");
    clear(holder);
    holder.append(composer(null, load));
    holder.append(h("div", { class: "panel", style: { marginTop: "16px" } }, h("div", { class: "panel-head" }, h("h2", null, "All announcements")),
      table([
        { label: "Title", wrap: true, render: (a) => h("div", null, h("b", null, a.title), h("div", { class: "muted small" }, a.body.slice(0, 90) + (a.body.length > 90 ? "…" : ""))) },
        { label: "Level", render: (a) => h("span", { class: "badge " + ({ info: "unused", warning: "expired", critical: "revoked" }[a.level]) }, a.level) },
        { label: "State", render: (a) => { const n = d.now; const live = a.enabled && a.starts_at <= n && (!a.expires_at || a.expires_at > n); return h("span", { class: "badge plain " + (live ? "active" : "") }, !a.enabled ? "disabled" : live ? "live" : a.starts_at > n ? "scheduled" : "ended"); } },
        { label: "Window", render: (a) => fmtDate(a.starts_at) + " - " + (a.expires_at ? fmtDate(a.expires_at) : "open") },
        { label: "Target", render: (a) => [a.plan && PLAN_LABEL[a.plan], a.min_version && ">= " + a.min_version, a.max_version && "<= " + a.max_version].filter(Boolean).join(", ") || "everyone" },
        { label: "", cls: "right", render: (a) => h("div", { class: "row", style: { justifyContent: "flex-end", flexWrap: "nowrap" } },
          h("button", { class: "btn sm", onclick: () => { clear(holder); holder.append(composer(a, load)); scrollTo({ top: 0, behavior: "smooth" }); } }, "Edit"),
          h("button", { class: "btn sm", onclick: guard(async () => { await api("PUT", "/announcements/" + a.id, { ...a, enabled: !a.enabled }); load(); }) }, a.enabled ? "Disable" : "Enable"),
          h("button", { class: "btn sm danger", onclick: guard(async () => { if (await confirmDialog("Delete announcement?", "It disappears from all apps on their next check.", "Delete", true)) { await api("DELETE", "/announcements/" + a.id); toast("Deleted"); load(); } }) }, "Delete")) },
      ], d.announcements, { empty: "No announcements yet." })));
  };
  await load();
}
const toLocalInput = (ts) => { if (!ts) return ""; const d = new Date(ts * 1000); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
const fromLocalInput = (v) => (v ? Math.floor(new Date(v).getTime() / 1000) : null);

function composer(existing, reload) {
  const a = existing || { title: "", body: "", level: "info", url: "", plan: "", min_version: "", max_version: "", enabled: 1 };
  const f = {
    title: h("input", { class: "input", maxlength: 120, value: a.title, placeholder: "e.g. Version 1.3 is out" }),
    body: h("textarea", { class: "input", maxlength: 2000, rows: 4, placeholder: "What should users know?" }),
    level: h("select", { class: "input" }, ["info", "warning", "critical"].map((v) => h("option", { value: v, selected: v === a.level }, v))),
    url: h("input", { class: "input", placeholder: "https:// (optional link)", value: a.url || "" }),
    starts: h("input", { class: "input", type: "datetime-local", value: toLocalInput(a.starts_at) }),
    expires: h("input", { class: "input", type: "datetime-local", value: toLocalInput(a.expires_at) }),
    plan: h("select", { class: "input" }, [["", "Everyone"], ["week", "1 week"], ["year", "1 year"], ["lifetime", "Lifetime"], ["custom", "Custom"]].map(([v, l]) => h("option", { value: v, selected: v === (a.plan || "") }, l))),
    min: h("input", { class: "input", placeholder: "e.g. 1.0.0", value: a.min_version || "" }),
    max: h("input", { class: "input", placeholder: "e.g. 1.2.9", value: a.max_version || "" }),
    email: h("input", { type: "checkbox" }),
  };
  f.body.value = a.body;
  const preview = h("div", { class: "preview-frame" });
  const draw = () => {
    clear(preview).append(h("div", { class: "muted small", style: { marginBottom: "8px" } }, "How it appears in the app"),
      h("div", { class: "app-banner " + f.level.value }, h("b", null, f.title.value || "Title"), h("p", null, f.body.value || "Message text..."),
        f.url.value ? h("span", { class: "lnk" }, "Learn more") : null),
      h("div", { class: "muted small", style: { marginTop: "10px" } }, [f.plan.value ? "Only " + PLAN_LABEL[f.plan.value] + " licenses" : "All licenses", f.min.value && "from v" + f.min.value, f.max.value && "up to v" + f.max.value].filter(Boolean).join(", ")));
  };
  Object.values(f).forEach((el) => { el.addEventListener("input", draw); el.addEventListener("change", draw); });
  draw();
  const save = guard(async () => {
    const payload = { title: f.title.value, body: f.body.value, level: f.level.value, url: f.url.value || null, plan: f.plan.value || null,
      min_version: f.min.value || null, max_version: f.max.value || null, starts_at: fromLocalInput(f.starts.value), expires_at: fromLocalInput(f.expires.value), enabled: existing ? !!existing.enabled : true };
    let res = null;
    if (existing) await api("PUT", "/announcements/" + existing.id, payload); else res = await api("POST", "/announcements", payload);
    toast(existing ? "Announcement updated" : "Announcement published" + (res && res.pushed ? " - pushed live to " + res.pushed + " app" + (res.pushed === 1 ? "" : "s") : ""));
    if (!existing && f.email.checked) { await emailCustomersFlow({ subject: payload.title, body: payload.body + (payload.url ? "\n\n" + payload.url : ""), plan: payload.plan }); }
    reload();
  });
  return h("div", { class: "grid-2" },
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, existing ? "Edit announcement" : "New announcement"), existing ? h("button", { class: "btn sm", onclick: reload }, "Cancel") : null),
      h("div", { class: "field" }, h("label", null, "Title"), f.title), h("div", { class: "field" }, h("label", null, "Message"), f.body),
      h("div", { class: "form-grid" }, h("div", { class: "field" }, h("label", null, "Level"), f.level), h("div", { class: "field" }, h("label", null, "Link"), f.url),
        h("div", { class: "field" }, h("label", null, "Starts"), f.starts, h("span", { class: "hint" }, "Empty = now")), h("div", { class: "field" }, h("label", null, "Ends"), f.expires, h("span", { class: "hint" }, "Empty = never")),
        h("div", { class: "field" }, h("label", null, "Audience"), f.plan), h("div", { class: "field" }, h("label", null, "App version (from / to)"), h("div", { class: "row", style: { flexWrap: "nowrap" } }, f.min, f.max))),
      existing ? null : h("label", { class: "check", style: { margin: "0 0 14px" } }, f.email, "Also email customers (service notice)"),
      h("button", { class: "btn primary", onclick: save }, existing ? "Save changes" : "Publish")),
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Preview")), preview));
}

// ------------------------------------------------- also email customers (service notice)
async function emailCustomersFlow({ subject, body, plan }) {
  const pv = await api("POST", "/email-customers/preview", { subject, body, plan: plan || null });
  if (!pv.count) { toast("No customers with an e-mail address match this audience"); return; }
  const canSend = pv.mode === "resend" && pv.count <= pv.max_send;
  const sentBox = h("div");
  const copyBtn = (label, text, msg) => h("button", { class: "btn sm", onclick: () => copyText(text, msg) }, label);
  const sendBtn = h("button", { class: "btn primary", onclick: guard(async () => {
    const ok = await confirmDialog("Send to " + pv.count + " customer" + (pv.count === 1 ? "" : "s") + "?", "Each customer gets a personalised service notice from your configured sender. This cannot be undone.", "Send " + pv.count, false);
    if (!ok) return;
    sendBtn.disabled = true;
    const r = await api("POST", "/email-customers/send", { subject, body, plan: plan || null, confirm_count: pv.count });
    clear(sentBox).append(h("div", { class: "notice " + (r.failed ? "bad" : "info") }, r.sent + " sent, " + r.failed + " failed." + (r.errors && r.errors.length ? " " + r.errors[0] : "")));
    toast(r.failed ? "Some e-mails failed (see Audit log)" : "E-mails sent", !!r.failed);
  }) }, "Send to " + pv.count);
  dialog({ title: "E-mail customers", subtitle: pv.count + " recipient" + (pv.count === 1 ? "" : "s") + " (customers with an e-mail on file, active or unredeemed licenses, deduplicated)", wide: true,
    body: h("div", null,
      h("div", { class: "notice info" }, "Service notices only: the message carries a footer explaining why they receive it and how to stop. Revoked and expired licenses and opted-out addresses are excluded."),
      canSend ? h("p", { style: { margin: "0 0 12px" } }, "Ready to send through your e-mail provider to ", h("b", null, String(pv.count)), " recipients.")
        : h("p", { class: "muted", style: { margin: "0 0 12px" } }, pv.mode === "resend" ? "Too many recipients for one send (max " + pv.max_send + "): use the CSV or narrow the audience." : "No e-mail provider is configured (see DEPLOY.md), so send it yourself: copy the BCC list and the message below, or download the CSV."),
      h("div", { class: "row", style: { marginBottom: "12px" } },
        copyBtn("Copy BCC list", pv.bcc, "BCC list copied"), copyBtn("Copy subject", pv.subject, "Subject copied"), copyBtn("Copy message", pv.body, "Message copied"),
        h("button", { class: "btn sm", onclick: () => download("customers-" + new Date().toISOString().slice(0, 10) + ".csv", pv.csv) }, "Download CSV")),
      h("div", { class: "field" }, h("label", null, "Subject"), h("input", { class: "input", readonly: true, value: pv.subject })),
      h("div", { class: "field" }, h("label", null, "Message"), h("textarea", { class: "input", readonly: true, rows: 8 }, pv.body)),
      sentBox),
    actions: [{ label: "Close", onclick: (c) => c() }, ...(canSend ? [{ el: sendBtn }] : [])] });
}

// ------------------------------------------------------------------ releases
async function viewReleases() {
  main.append(pageHead("Releases", "Tell installed apps which version is current and whether an update is required."));
  const d = await api("GET", "/releases");
  const c = d.current || {};
  const f = {
    latest: h("input", { class: "input", value: c.latest_version || "", placeholder: "1.3.0" }), min: h("input", { class: "input", value: c.min_supported || "", placeholder: "1.1.0" }),
    url: h("input", { class: "input", value: c.download_url || "", placeholder: "https://..." }), notes: h("textarea", { class: "input", rows: 5, placeholder: "What changed?" }),
    mandatory: h("input", { type: "checkbox", checked: !!c.mandatory }),
    enforce: h("input", { class: "input", type: "datetime-local", value: toLocalInput(c.enforce_after), "aria-label": "Require update after" }),
  };
  f.notes.value = c.notes || "";
  const preview = h("div", { class: "preview-frame" });
  const draw = () => clear(preview).append(h("div", { class: "muted small", style: { marginBottom: "8px" } }, "How the update prompt reads in the app"),
    h("div", { class: "app-banner " + (f.mandatory.checked ? "critical" : "info") }, h("b", null, f.mandatory.checked ? "Update required: LeadGen " + (f.latest.value || "?") : "LeadGen " + (f.latest.value || "?") + " is available"),
      h("p", null, f.notes.value || "Release notes appear here."), f.url.value ? h("span", { class: "lnk" }, "Download") : null),
    f.min.value ? h("div", { class: "muted small", style: { marginTop: "10px" } }, "Versions below " + f.min.value + " are forced to update.") : null);
  Object.values(f).forEach((el) => { el.addEventListener("input", draw); el.addEventListener("change", draw); }); draw();
  main.append(h("div", { class: "grid-2" },
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Current release manifest")),
      h("div", { class: "form-grid" }, h("div", { class: "field" }, h("label", null, "Latest version"), f.latest), h("div", { class: "field" }, h("label", null, "Block versions below"), f.min, h("span", { class: "hint" }, "Apps older than this are blocked and must update now."))),
      h("div", { class: "field" }, h("label", null, "Download URL"), f.url), h("div", { class: "field" }, h("label", null, "Release notes"), f.notes),
      h("label", { class: "check", style: { marginBottom: "10px" } }, f.mandatory, "Mandatory update (apps older than the latest version must update)"),
      h("div", { class: "field" }, h("label", null, "Require update after"), f.enforce, h("span", { class: "hint" }, "Before this time users see a warning with a countdown; after it the app is blocked. Empty = blocked immediately when mandatory.")),
      h("button", { class: "btn primary", onclick: guard(async () => { await api("PUT", "/releases", { latest_version: f.latest.value, min_supported: f.min.value || null, download_url: f.url.value || null, notes: f.notes.value || null, mandatory: f.mandatory.checked, enforce_after: fromLocalInput(f.enforce.value) }); toast("Release manifest published"); clear(main); viewReleases(); }) }, "Publish manifest")),
    h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "What users see")), ext.enforcePreview(f), preview)));
  main.append(h("div", { class: "panel", style: { marginTop: "16px" } }, h("div", { class: "panel-head" }, h("h2", null, "History")),
    table([{ label: "Published", render: (r) => fmtDateTime(r.created_at) }, { label: "Latest", render: (r) => r.latest_version }, { label: "Min supported", render: (r) => r.min_supported || "-" },
      { label: "Mandatory", render: (r) => (r.mandatory ? "yes" : "no") }, { label: "Require update after", render: (r) => (r.enforce_after ? fmtDateTime(r.enforce_after) : "-") }, { label: "Notes", wrap: true, render: (r) => (r.notes || "").slice(0, 80) }], d.history, { empty: "No manifest published yet." })));
}

// --------------------------------------------------------------------- audit
async function viewAudit() {
  main.append(pageHead("Audit log", "Every administrative action, newest first."));
  const holder = h("div", null, loading()); main.append(holder);
  const [a, e] = await Promise.all([api("GET", "/audit?limit=100"), api("GET", "/email-log")]);
  clear(holder).append(table([
    { label: "When", render: (r) => fmtDateTime(r.ts) }, { label: "Action", render: (r) => h("span", { class: "badge plain " + (r.action === "auth_failed" ? "revoked" : "") }, r.action) },
    { label: "Target", render: (r) => h("span", { class: "mono" }, r.target || "-") }, { label: "Detail", wrap: true, render: (r) => h("span", { class: "mono muted" }, r.detail_json || "") },
    { label: "Source", render: (r) => h("span", { class: "mono muted" }, r.ip_hash ? r.ip_hash.slice(0, 8) : "-") }], a.entries, { empty: "No entries yet." }),
  h("h2", { style: { margin: "26px 0 12px" } }, "E-mail log"),
  table([{ label: "When", render: (r) => fmtDateTime(r.ts) }, { label: "License", render: (r) => h("span", { class: "mono" }, r.license_id || "-") }, { label: "To", render: (r) => r.to_email || "-" },
    { label: "Mode", render: (r) => r.mode }, { label: "Status", render: (r) => h("span", { class: "badge plain " + (r.status === "failed" ? "revoked" : r.status === "sent" ? "active" : "") }, r.status) }, { label: "Error", wrap: true, render: (r) => r.error || "" }], e.entries, { empty: "No e-mails prepared or sent yet." }));
}

// ------------------------------------------------------------------ settings
async function viewSettings() {
  main.append(pageHead("Settings", "How often apps check in, live push status and dashboard security."));
  const st = await api("GET", "/settings");
  const mins = h("input", { class: "input", type: "number", min: Math.ceil(st.min / 60), max: Math.floor(st.max / 60), value: Math.round(st.check_interval_seconds / 60), style: { maxWidth: "120px" } });
  const liveCard = h("div", { class: "muted" }, "Loading...");
  const loadLive = async () => {
    try {
      const l = await api("GET", "/live");
      clear(liveCard).append(h("div", { class: "cards" }, h("div", { class: "card" }, h("div", { class: "label" }, "Apps connected now (estimate)"), h("div", { class: "value" }, fmtNum(l.connected)), h("div", { class: "sub" }, l.shards + " hub" + (l.shards === 1 ? "" : "s") + ", up to " + fmtNum(l.max_per_shard) + " sockets each"))),
        h("p", { class: "muted small", style: { margin: "8px 0 0" } }, "Apps hold one idle connection while open; new announcements are pushed to them within seconds. Apps that are closed or blocked pick announcements up at their next check."));
    } catch (e) { clear(liveCard).append("Live status unavailable: " + e.message); }
  };
  main.append(h("div", { class: "panel", style: { marginBottom: "16px" } }, h("div", { class: "panel-head" }, h("h2", null, "Check interval")),
    h("p", { class: "muted", style: { margin: "0 0 14px" } }, "How often installed apps check the server for license status, announcements and release notices. Allowed range: " + Math.round(st.min / 60) + " minutes to " + Math.round(st.max / 3600) + " hours. Apps pick up a change at their next check."),
    h("div", { class: "row" }, mins, h("span", { class: "muted" }, "minutes"),
      h("button", { class: "btn primary", onclick: guard(async () => { const r = await api("PUT", "/settings", { check_interval_seconds: Math.round(Number(mins.value) * 60) }); mins.value = Math.round(r.check_interval_seconds / 60); toast("Check interval saved: " + mins.value + " min" + (r.clamped ? " (adjusted to the allowed range)" : "")); }) }, "Save"))));
  main.append(h("div", { class: "panel", style: { marginBottom: "16px" } }, h("div", { class: "panel-head" }, h("h2", null, "Live push"), h("button", { class: "btn sm", onclick: loadLive }, "Refresh")), liveCard));
  loadLive();
  const rotate = h("button", { class: "btn danger", onclick: guard(async () => {
    const ok = await confirmDialog("Rotate the admin token?",
      "A new admin token will be generated. The current token (and the ADMIN_TOKEN secret) stops working immediately, and the new one is shown only once - " +
      "you will not be able to see it again. You stay signed in on this tab.", "Rotate token", true);
    if (!ok) return;
    const r = await api("POST", "/admin-token/rotate");
    token = r.token; store.set("lg_admin_token", token); // swap now: the old token is already dead. sessionStorage only.
    revealToken(r.token);
  }) }, "Rotate admin token");
  main.append(h("div", { class: "panel" }, h("div", { class: "panel-head" }, h("h2", null, "Admin token")),
    h("p", { class: "muted", style: { margin: "0 0 14px" } }, "Rotating replaces the token used to sign in here and to call the admin API. Only a salted hash of the new token is stored on the server."),
    rotate));
}
function revealToken(newToken) {
  const saved = h("input", { type: "checkbox" });
  const done = h("button", { class: "btn primary", disabled: true, onclick: () => d.close() }, "Done");
  saved.addEventListener("change", () => { done.disabled = !saved.checked; });
  const d = dialog({ title: "Your new admin token", subtitle: "Shown once - it cannot be retrieved later.",
    body: h("div", null,
      h("div", { class: "notice" }, "Save it in a password manager now. The old token no longer works. If you lose this one, follow the recovery steps in DEPLOY.md."),
      h("div", { class: "row" }, h("span", { class: "keybox grow", style: { wordBreak: "break-all" } }, newToken), h("button", { class: "btn sm", onclick: () => copyText(newToken, "Token copied") }, "Copy")),
      h("label", { class: "check", style: { marginTop: "14px" } }, saved, "I have saved the new token")),
    actions: [{ el: done }] });
}

// -------------------------------------------------------------------- router
const ext = initExt({ api, guard, main: () => main, config: () => config, table, pageHead, loading });
const VIEWS = { plans: ext.viewPlans, orders: ext.viewOrders, integrations: ext.viewIntegrations, settings: viewSettings, overview: viewOverview, licenses: viewLicenses, devices: viewDevices, announcements: viewAnnouncements, releases: viewReleases, audit: viewAudit };
let renderSeq = 0;
async function route() {
  if (!token || !main) return;
  const seq = ++renderSeq;
  const parts = (location.hash.replace(/^#\/?/, "") || "overview").split("/");
  const id = parts[0];
  clear(main);
  setActive(parts[0] === "licenses" ? "licenses" : id);
  try {
    if (id === "licenses" && parts[1]) await viewLicense(parts[1]);
    else await (VIEWS[id] || viewOverview)();
  } catch (e) { if (seq === renderSeq && e.status !== 401) main.append(h("div", { class: "notice bad", role: "alert" }, e.message)); }
  if (seq === renderSeq) document.title = "LeadOutreach License Admin";
}
addEventListener("hashchange", route);

async function start() {
  shell();
  route();
}
(async () => {
  if (!token) return showLogin();
  try { config = await api("GET", "/config"); start(); } catch (e) { if (e.status !== 401) showLogin(e.message); }
})();
