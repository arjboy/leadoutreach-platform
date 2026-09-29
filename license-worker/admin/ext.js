// Plans, orders, integrations and the entitlements editor. Vanilla DOM (no innerHTML), same style as app.js.
import { h, clear, fmtNum, fmtDate, fmtDateTime, termLabel, dialog, confirmDialog, toast, copyText } from "./ui.js";

export const LIMITS = [
  ["leads_per_day", "Leads per day"], ["leads_per_month", "Leads per month"], ["searches_per_day", "Searches per day"],
  ["messages_per_day", "Messages per day (WhatsApp + email)"], ["whatsapp_accounts", "WhatsApp accounts"], ["email_accounts", "Email accounts"], ["projects", "Projects"],
  ["ai_generations_per_day", "AI generations per day"],
];
export const FEATURES = [
  ["schedules", "Schedules"], ["rotation", "Account rotation"], ["enrichment", "Enrichment"], ["import", "Import"],
  ["export", "Export"], ["google_signin", "Google sign-in"], ["live_announcements", "Live announcements"], ["campaigns", "Campaigns"],
  ["ai_byok", "AI BYOK (bring your own AI key)"],
];
const UNIT = { hours: 3600, days: 86400, months: 30 * 86400 };

export function limitText(v) { return v === null || v === undefined ? "Unlimited" : v === 0 ? "Blocked (0)" : fmtNum(v); }
export function termText(sec) { return sec === null || sec === undefined ? "Lifetime" : termLabel(sec); }

/** Entitlements form: each limit is a number or an "Unlimited" toggle; features are checkboxes; plus policy. get() throws on bad input. */
export function entEditor(ent, { showPolicy = true } = {}) {
  const e = ent || { limits: {}, features: {}, policy: {} };
  const limitInputs = {};
  const limRows = LIMITS.map(([k, label]) => {
    const unl = h("input", { type: "checkbox", checked: e.limits[k] === null || e.limits[k] === undefined, "aria-label": label + " unlimited", "data-unl": k });
    const num = h("input", { class: "input", type: "number", min: "0", max: "1000000000", step: "1", value: e.limits[k] === null || e.limits[k] === undefined ? "" : String(e.limits[k]), "aria-label": label, "data-limit": k, placeholder: "0 = blocked" });
    const sync = () => { num.disabled = unl.checked; };
    unl.addEventListener("change", () => { sync(); if (!unl.checked && num.value === "") num.value = "0"; });
    sync();
    limitInputs[k] = { unl, num };
    return h("div", { class: "lim-row" }, h("label", null, label), num, h("label", { class: "check small" }, unl, "Unlimited"));
  });
  const featInputs = {};
  const featRows = FEATURES.map(([k, label]) => {
    const cb = h("input", { type: "checkbox", checked: e.features[k] !== false, "data-feature": k });
    featInputs[k] = cb;
    return h("label", { class: "check" }, cb, label);
  });
  const p = e.policy || {};
  const minVer = h("input", { class: "input", value: p.min_app_version || "", placeholder: "none", "aria-label": "Block app versions below" });
  const offline = h("input", { class: "input", type: "number", min: "0", max: "365", value: p.offline_grace_days === null || p.offline_grace_days === undefined ? "" : String(p.offline_grace_days), placeholder: "server default", "aria-label": "Offline grace days" });
  const grace = h("input", { class: "input", type: "number", min: "0", max: "3650", value: String(p.expiry_grace_days || 0), "aria-label": "Expiry grace days" });
  const el = h("div", { class: "ent-editor" },
    h("h3", null, "Limits"), h("p", { class: "muted small", style: { margin: "0 0 8px" } }, "A number caps the feature; 0 blocks it; tick Unlimited for no cap."),
    h("div", { class: "lim-grid" }, limRows),
    h("h3", null, "Features"), h("div", { class: "feat-grid" }, featRows),
    showPolicy && h("div", null, h("h3", null, "Policy"),
      h("div", { class: "form-grid" },
        h("div", { class: "field" }, h("label", null, "Block app versions below"), minVer, h("span", { class: "hint" }, "Empty = no per-key minimum.")),
        h("div", { class: "field" }, h("label", null, "Offline grace (days)"), offline, h("span", { class: "hint" }, "Empty = server default.")),
        h("div", { class: "field" }, h("label", null, "Grace after expiry (days)"), grace))));
  const get = () => {
    const limits = {};
    for (const [k, label] of LIMITS) {
      const { unl, num } = limitInputs[k];
      if (unl.checked) { limits[k] = null; continue; }
      const n = Number(num.value);
      if (num.value === "" || !Number.isInteger(n) || n < 0 || n > 1e9) throw new Error(label + ": enter a whole number from 0 to 1,000,000,000, or tick Unlimited.");
      limits[k] = n;
    }
    const features = {};
    for (const [k] of FEATURES) features[k] = featInputs[k].checked;
    const out = { limits, features };
    if (showPolicy) {
      const ov = offline.value.trim(), gv = Number(grace.value || 0);
      if (ov !== "" && (!Number.isInteger(Number(ov)) || Number(ov) < 0 || Number(ov) > 365)) throw new Error("Offline grace must be 0-365 days or empty.");
      if (!Number.isInteger(gv) || gv < 0 || gv > 3650) throw new Error("Grace after expiry must be 0-3650 days.");
      if (minVer.value.trim() && !/^\d{1,5}(\.\d{1,5}){0,3}$/.test(minVer.value.trim())) throw new Error("Version must look like 1.2.3.");
      out.policy = { min_app_version: minVer.value.trim() || null, offline_grace_days: ov === "" ? null : Number(ov), expiry_grace_days: gv };
    }
    return out;
  };
  return { el, get };
}

export function entSummary(ent) {
  const L = ent.limits;
  const parts = [];
  if (L.leads_per_day !== null) parts.push(fmtNum(L.leads_per_day) + " leads/day");
  if (L.messages_per_day !== null) parts.push(fmtNum(L.messages_per_day) + " msgs/day");
  if (L.projects !== null) parts.push(fmtNum(L.projects) + " projects");
  const off = FEATURES.filter(([k]) => ent.features[k] === false).length;
  if (off) parts.push(off + " feature" + (off === 1 ? "" : "s") + " off");
  return parts.length ? parts.join(", ") : "Unlimited";
}

export function initExt({ api, guard, main, config, table, pageHead, loading, statusBadge }) {
  const badge = (text, cls) => h("span", { class: "badge plain " + (cls || "") }, text);

  // ------------------------------------------------------------------ plans

  /** Shared "Apply to keys" flow: dry-runs the bulk update, confirms, then pushes it (and an instant refresh to any open app). */
  async function applyToKeys(id, { quietIfNone = false } = {}) {
    const dry = await api("POST", `/plans/${id}/apply`, { dry_run: true });
    if (!dry.would_update) { if (!quietIfNone) toast("No keys use this plan yet."); return false; }
    if (await confirmDialog("Apply plan to all its keys?", `${dry.would_update} key${dry.would_update === 1 ? "" : "s"} will get this plan's current limits and features (custom edits on those keys are overwritten). Apps pick it up at their next check, or immediately if open.`, "Apply to " + dry.would_update + " keys")) {
      const r = await api("POST", `/plans/${id}/apply`, { confirm: true });
      toast(r.updated + " key" + (r.updated === 1 ? "" : "s") + " updated");
      return true;
    }
    return false;
  }

  function planForm(plan, done) {
    const isNew = !plan;
    const p = plan || { name: "", description: "", price_display: "", term_seconds: 30 * 86400, entitlements: null };
    const name = h("input", { class: "input", value: p.name, placeholder: "e.g. Pro", "aria-label": "Plan name" });
    const desc = h("input", { class: "input", value: p.description || "", placeholder: "Optional", "aria-label": "Description" });
    const price = h("input", { class: "input", value: p.price_display || "", placeholder: 'e.g. ₹999 / $12 — leave blank to show "Contact us"', maxlength: "80", "aria-label": "Price (shown on the public pricing page)" });
    const life = h("input", { type: "checkbox", checked: p.term_seconds === null, "aria-label": "Lifetime" });
    const inDays = p.term_seconds !== null && p.term_seconds % 86400 === 0;
    const tv = h("input", { class: "input", type: "number", min: "1", step: "any", value: p.term_seconds === null ? "30" : String(inDays ? p.term_seconds / 86400 : Math.round(p.term_seconds / 3600)), "aria-label": "Term amount" });
    const tu = h("select", { class: "input", "aria-label": "Term unit" }, [["hours", "Hours"], ["days", "Days"], ["months", "Months (30 d)"]].map(([v, l]) => h("option", { value: v, selected: v === (inDays ? "days" : "hours") }, l)));
    const syncTerm = () => { tv.disabled = tu.disabled = life.checked; };
    life.addEventListener("change", syncTerm); syncTerm();
    const ed = entEditor(p.entitlements);
    const body = h("div", null,
      h("div", { class: "form-grid" }, h("div", { class: "field" }, h("label", null, "Name"), name), h("div", { class: "field" }, h("label", null, "Description"), desc)),
      h("div", { class: "field" }, h("label", null, "Price (shown on the public pricing page)"), price),
      h("div", { class: "field" }, h("span", { class: "lbl" }, "Term"),
        h("div", { class: "row", style: { flexWrap: "nowrap" } }, tv, tu, h("label", { class: "check", style: { whiteSpace: "nowrap" } }, life, "Lifetime")),
        h("span", { class: "hint" }, "The term starts when the customer first activates the key.")),
      ed.el);
    dialog({ wide: true, title: isNew ? "New plan" : "Edit plan: " + p.name, subtitle: isNew ? undefined : "Saving only changes new keys and this template. Existing keys on this plan keep their current limits until you apply it to them.", body, actions: [
      { label: "Cancel", onclick: (c) => c() },
      { label: isNew ? "Create plan" : "Save plan", kind: "primary", onclick: guard(async (c) => {
        let payload;
        try {
          if (!name.value.trim()) throw new Error("Give the plan a name.");
          payload = { name: name.value.trim(), description: desc.value.trim() || null, price_display: price.value.trim() || null, entitlements: ed.get() };
          if (life.checked) payload.lifetime = true;
          else { const s = Math.round(parseFloat(tv.value) * UNIT[tu.value]); if (!Number.isFinite(s) || s < 3600 || s > 3650 * 86400) throw new Error("Term must be between 1 hour and 10 years."); payload.term_seconds = s; }
        } catch (e) { toast(e.message, true); return; }
        await api(isNew ? "POST" : "PUT", isNew ? "/plans" : "/plans/" + p.id, payload);
        c();
        if (isNew) { toast("Plan created"); done(); return; }
        toast("Plan saved");
        // Existing keys on this plan are NOT touched by the PUT above (see the plan-update handler in admin_ext.ts).
        // Prompt right here, instead of leaving it to a separate "Apply to keys" button the admin has to go find.
        await applyToKeys(p.id, { quietIfNone: true });
        done();
      }) }] });
  }

  async function viewPlans() {
    let showArchived = false;
    main().append(pageHead("Plans", "Reusable templates: a term plus limits and features. Store SKUs map to plans.", h("button", { class: "btn primary", onclick: () => planForm(null, reload) }, "+ New plan")));
    const holder = h("div", null, loading());
    const toggle = h("label", { class: "check small", style: { marginBottom: "12px" } }, h("input", { type: "checkbox", onchange: (e) => { showArchived = e.target.checked; reload(); }, "aria-label": "Show archived plans" }), "Show archived");
    main().append(toggle, holder);
    async function reload() {
      const d = await api("GET", "/plans" + (showArchived ? "?include_archived=1" : ""));
      clear(holder).append(table([
        { label: "Plan", render: (p) => h("div", null, h("b", null, p.name), p.description && h("div", { class: "muted small" }, p.description)) },
        { label: "Term", render: (p) => termText(p.term_seconds) },
        { label: "Limits", wrap: true, render: (p) => entSummary(p.entitlements) },
        { label: "Keys", cls: "num", render: (p) => fmtNum(p.licenses) }, { label: "SKUs", cls: "num", render: (p) => fmtNum(p.skus) },
        { label: "Status", render: (p) => badge(p.active ? "active" : "archived", p.active ? "active" : "") },
        { label: "", render: (p) => h("div", { class: "row", style: { flexWrap: "nowrap" } },
          h("button", { class: "btn sm", onclick: () => planForm(p, reload) }, "Edit"),
          h("button", { class: "btn sm", onclick: guard(async () => { await api("POST", `/plans/${p.id}/duplicate`, {}); toast("Plan duplicated"); reload(); }) }, "Duplicate"),
          h("button", { class: "btn sm", onclick: guard(() => applyDialog(p)) }, "Apply to keys"),
          p.active ? h("button", { class: "btn sm danger", onclick: guard(async () => { if (await confirmDialog("Archive plan?", "It can no longer be chosen for new keys. Existing keys and SKU mappings are unaffected.", "Archive", true)) { await api("DELETE", "/plans/" + p.id); toast("Plan archived"); reload(); } }) }, "Archive")
            : h("button", { class: "btn sm", onclick: guard(async () => { await api("PUT", "/plans/" + p.id, { active: true }); toast("Plan restored"); reload(); }) }, "Restore")) },
      ], d.plans, { empty: "No plans yet." }));
    }
    async function applyDialog(p) { if (await applyToKeys(p.id)) reload(); }
    await reload();
  }

  // ---------------------------------------------------- license entitlements
  /** Panel for the license detail page. */
  function entitlementsPanel(l, refresh) {
    const ed = entEditor(l.entitlements);
    const extend = h("input", { class: "input", type: "number", min: "1", max: "3650", placeholder: "days", style: { width: "90px" }, "aria-label": "Also extend term by days" });
    const save = guard(async () => {
      let ent;
      try { ent = ed.get(); } catch (e) { toast(e.message, true); return; }
      const body = { entitlements: ent, mode: "replace" };
      if (extend.value) body.also_extend_term = parseInt(extend.value, 10);
      const r = await api("PATCH", `/licenses/${l.id}/entitlements`, body);
      toast(r.pushed ? "Saved. The open app was told to refresh now." : "Saved. Takes effect at the app's next check.");
      refresh();
    });
    return h("div", { class: "panel", style: { marginBottom: "16px" }, "data-panel": "entitlements" },
      h("div", { class: "panel-head" }, h("h2", null, "Entitlements"), h("div", { class: "row" }, l.plan_name ? h("span", { class: "badge plan" }, l.plan_name) : h("span", { class: "muted small" }, "no plan template"))),
      ed.el,
      h("p", { class: "muted small" }, "Save applies instantly on the server. The app picks it up at its next check, or immediately if it is open."),
      h("div", { class: "row" },
        h("button", { class: "btn primary", "data-role": "save-ent", onclick: save }, "Save entitlements"),
        l.plan_id && h("button", { class: "btn", onclick: guard(async () => { const d = await api("GET", "/plans/" + l.plan_id); await api("PATCH", `/licenses/${l.id}/entitlements`, { entitlements: d.plan.entitlements, mode: "replace" }); toast("Reset to the plan's current values"); refresh(); }) }, "Reset to plan"),
        h("span", { class: "muted small", style: { marginLeft: "auto" } }, "Also extend term by"), extend, h("span", { class: "muted small" }, "days")));
  }

  // ------------------------------------------------------------------ orders
  const ordState = { status: "", q: "", pending: false };
  async function viewOrders() {
    main().append(pageHead("Orders", "Purchases received from your store. Keys are e-mailed to the customer automatically."));
    const status = h("select", { class: "input", "aria-label": "Filter orders by status", style: { width: "auto" } }, ["", "paid", "unmapped", "refunded", "cancelled", "failed"].map((v) => h("option", { value: v, selected: v === ordState.status }, v ? "Status: " + v : "All statuses")));
    const q = h("input", { class: "input", type: "search", placeholder: "Search customer, e-mail, order id, SKU...", value: ordState.q, "aria-label": "Search orders", style: { maxWidth: "320px" } });
    const pend = h("input", { type: "checkbox", checked: ordState.pending, "aria-label": "Only orders not e-mailed" });
    main().append(h("div", { class: "row", style: { marginBottom: "14px" } }, q, status, h("label", { class: "check small" }, pend, "Not e-mailed yet")));
    const holder = h("div", null, loading()); main().append(holder);
    let t;
    const reload = guard(async () => {
      ordState.status = status.value; ordState.q = q.value; ordState.pending = pend.checked;
      const p = new URLSearchParams();
      if (ordState.status) p.set("status", ordState.status);
      if (ordState.q) p.set("q", ordState.q);
      if (ordState.pending) p.set("emailed", "no");
      const d = await api("GET", "/orders?" + p);
      clear(holder).append(table([
        { label: "Received", render: (o) => fmtDateTime(o.created_at) },
        { label: "Order", render: (o) => h("div", null, h("span", { class: "mono" }, o.order_id.length > 22 ? o.order_id.slice(0, 20) + "…" : o.order_id), h("div", { class: "muted small" }, o.provider, o.is_test ? " (test)" : "")) },
        { label: "Customer", render: (o) => h("div", null, o.customer_name || "-", h("div", { class: "muted small" }, o.customer_email || "no e-mail")) },
        { label: "SKU", wrap: true, render: (o) => (o.sku || "-") + (o.quantity ? " x" + o.quantity : "") },
        { label: "Status", render: (o) => h("div", null, badge(o.status, o.status === "paid" ? "active" : o.status === "unmapped" || o.status === "failed" ? "expired" : "revoked"), o.note && h("div", { class: "muted small" }, o.note.slice(0, 60))) },
        { label: "Keys", cls: "num", render: (o) => fmtNum(o.keys_issued) },
        { label: "E-mail", render: (o) => o.emailed_at ? badge("sent " + fmtDate(o.emailed_at), "active") : o.status !== "paid" ? "-" : badge(o.email_error === "no_provider" ? "not sent: no provider" : o.email_error === "test_order" ? "test" : o.email_error ? "not sent" : "pending", "expired") },
        { label: "", render: (o) => h("div", { class: "row", style: { flexWrap: "nowrap" } }, orderActions(o)) },
      ], d.orders, { empty: "No orders yet. They appear here when your store sends a purchase." }));
    });
    function orderActions(o) {
      const a = [];
      if (o.has_pending) {
        a.push(h("button", { class: "btn sm", "data-role": "copy-email", onclick: guard(() => emailDialog(o)) }, "Copy email"));
        if (config().email_mode === "resend") a.push(h("button", { class: "btn sm", onclick: guard(async () => { await api("POST", `/orders/${o.id}/resend`, {}); toast("E-mail sent"); reload(); }) }, "Resend"));
        a.push(h("button", { class: "btn sm", onclick: guard(async () => { await api("POST", `/orders/${o.id}/mark-sent`, {}); toast("Marked as sent"); reload(); }) }, "Mark sent"));
      }
      if (o.status === "paid" && o.keys_issued) a.push(h("button", { class: "btn sm danger", onclick: guard(async () => { if (await confirmDialog("Revoke this order's keys?", `${o.keys_issued} key${o.keys_issued === 1 ? "" : "s"} will stop working on the next check.`, "Revoke keys", true)) { const r = await api("POST", `/orders/${o.id}/revoke`, {}); toast(r.revoked + " keys revoked"); reload(); } }) }, "Revoke keys"));
      return a;
    }
    async function emailDialog(o) {
      const r = await api("POST", `/orders/${o.id}/reveal`, {});
      const e = r.email;
      dialog({ wide: true, title: "Customer e-mail", subtitle: "Contains the license key(s): shown here until you mark the order as sent.",
        body: h("div", null, h("div", { class: "muted small" }, "To: ", h("b", null, e.to || "(no address)")), h("div", { class: "muted small", style: { marginTop: "4px" } }, "Subject: ", h("b", null, e.subject)), h("pre", { class: "tpl", style: { maxHeight: "360px" } }, e.body)),
        actions: [
          { label: "Copy email", onclick: () => copyText(e.subject + "\n\n" + e.body, "E-mail copied") },
          { label: "Mark as sent", kind: "primary", onclick: guard(async (c) => { await api("POST", `/orders/${o.id}/mark-sent`, {}); c(); toast("Marked as sent"); reload(); }) },
          { label: "Close", onclick: (c) => c() }] });
    }
    status.addEventListener("change", reload); pend.addEventListener("change", reload);
    q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(reload, 300); });
    await reload();
  }

  // ------------------------------------------------------------ integrations
  async function viewIntegrations() {
    main().append(pageHead("Integrations", "Connect your store so purchases create and e-mail license keys automatically."));
    const holder = h("div", null, loading()); main().append(holder);
    const [info, skus, plans] = await Promise.all([api("GET", "/integrations"), api("GET", "/skus"), api("GET", "/plans")]);
    clear(holder);
    holder.append(h("div", { class: "notice info" },
      info.secrets_set ? `${info.secrets_set} integration${info.secrets_set === 1 ? " is" : "s are"} enabled.` : "No integration is enabled yet: every webhook address answers 404 until its secret is set.",
      " E-mail delivery: ", h("b", null, info.email_mode === "resend" ? "automatic (Resend)" : "manual (copy the e-mail from the Orders page)"), ". Refund/cancel revokes keys: ", h("b", null, info.auto_revoke_on_refund ? "on" : "off"), "."));
    holder.append(h("div", { class: "grid-2" }, info.providers.map((p) => h("div", { class: "panel", "data-provider": p.id },
      h("div", { class: "panel-head" }, h("h2", null, p.label), badge(p.enabled ? "enabled" : "disabled", p.enabled ? "active" : "")),
      h("dl", { class: "kv" },
        h("dt", null, "Webhook URL"), h("dd", null, h("span", { class: "mono" }, p.url), " ", h("button", { class: "btn sm", onclick: () => copyText(p.url, "URL copied") }, "Copy")),
        h("dt", null, "Signature"), h("dd", null, p.signature), h("dt", null, "Events"), h("dd", null, p.events),
        h("dt", null, "Secret"), h("dd", null, h("span", { class: "mono" }, "npx wrangler secret put " + p.secret_var), " ", h("button", { class: "btn sm", onclick: () => copyText("npx wrangler secret put " + p.secret_var, "Command copied") }, "Copy"))),
      p.enabled ? null : h("p", { class: "muted small", style: { marginBottom: 0 } }, "Disabled until the secret above is set. See docs/INTEGRATIONS.md for the store-side steps."))))
    );
    // SKU mapping editor
    const skuBox = h("div");
    const planOpts = (sel) => plans.plans.map((p) => h("option", { value: p.id, selected: p.id === sel }, p.name));
    const drawSkus = (list) => {
      clear(skuBox).append(table([
        { label: "SKU", render: (s) => h("span", { class: "mono" }, s.sku) },
        { label: "Plan", render: (s) => s.plan_name || "(missing plan)" },
        { label: "Keys per unit", cls: "num", render: (s) => fmtNum(s.quantity_per_unit) },
        { label: "Note", wrap: true, render: (s) => s.note || "" },
        { label: "", render: (s) => h("button", { class: "btn sm danger", onclick: guard(async () => { await api("DELETE", "/skus/" + encodeURIComponent(s.sku)); toast("Mapping removed"); drawSkus((await api("GET", "/skus")).skus); }) }, "Remove") },
      ], list, { empty: "No SKU mapped yet. An order with an unknown SKU is stored as unmapped and gets no key." }));
    };
    drawSkus(skus.skus);
    const nsku = h("input", { class: "input", placeholder: "SKU (from your store)", "aria-label": "New SKU", style: { width: "220px" } });
    const nplan = h("select", { class: "input", "aria-label": "Plan for new SKU", style: { width: "auto" } }, planOpts());
    const nqty = h("input", { class: "input", type: "number", min: "1", max: "1000", value: "1", style: { width: "80px" }, "aria-label": "Keys per unit" });
    const nnote = h("input", { class: "input", placeholder: "Note (optional)", "aria-label": "SKU note", style: { width: "220px" } });
    holder.append(h("div", { class: "panel", style: { marginBottom: "16px" }, "data-panel": "skus" }, h("div", { class: "panel-head" }, h("h2", null, "SKU to plan mapping"), h("span", { class: "muted small" }, "Matched case-insensitively")),
      skuBox,
      h("div", { class: "row", style: { marginTop: "12px" } }, nsku, nplan, h("span", { class: "muted small" }, "keys per unit"), nqty, nnote,
        h("button", { class: "btn primary", "data-role": "add-sku", onclick: guard(async () => {
          if (!nsku.value.trim()) { toast("Enter the SKU.", true); return; }
          await api("PUT", "/skus", { sku: nsku.value.trim(), plan_id: nplan.value, quantity_per_unit: parseInt(nqty.value, 10) || 1, note: nnote.value.trim() || null });
          nsku.value = ""; nnote.value = ""; toast("Mapping saved"); drawSkus((await api("GET", "/skus")).skus);
        }) }, "Add / update"))));
    // test order
    const tsku = h("input", { class: "input", placeholder: "SKU to test", value: skus.skus[0] ? skus.skus[0].sku : "", "aria-label": "Test SKU", style: { maxWidth: "220px" } });
    const tqty = h("input", { class: "input", type: "number", min: "1", max: "50", value: "1", style: { width: "80px" }, "aria-label": "Test quantity" });
    const out = h("div", { class: "muted small", role: "status", style: { marginTop: "10px" } });
    holder.append(h("div", { class: "panel", "data-panel": "test" }, h("div", { class: "panel-head" }, h("h2", null, "Send test order")),
      h("p", { class: "muted small", style: { marginTop: 0 } }, "Runs a signed test purchase through the real pipeline (SKU lookup, key generation) marked as a test. No e-mail is sent and the test keys and order are deleted straight after."),
      h("div", { class: "row" }, tsku, h("span", { class: "muted small" }, "quantity"), tqty,
        h("button", { class: "btn primary", "data-role": "send-test", onclick: guard(async () => {
          const r = await api("POST", "/integrations/test", { sku: tsku.value.trim(), quantity: parseInt(tqty.value, 10) || 1 });
          out.textContent = r.message + " Signature: " + r.signature + ".";
          out.style.color = r.ok ? "var(--ok)" : "var(--warn)";
        }) }, "Send test order")), out));
  }

  // ----------------------------------------- generate-keys plan/overrides UI
  /** Returns {el, apply(payload), planLabel(), termNote} for the generate dialog. */
  function planPicker(plans, onChange) {
    const sel = h("select", { class: "input", "aria-label": "Plan template" }, h("option", { value: "" }, "No template (choose a term below)"), plans.map((p) => h("option", { value: p.id }, `${p.name} - ${termText(p.term_seconds)}`)));
    const custom = h("input", { type: "checkbox", "aria-label": "Customize for this key" });
    const box = h("div", { class: "hidden", style: { marginTop: "10px" }, "data-role": "overrides" });
    let ed = null;
    const current = () => plans.find((p) => p.id === sel.value) || null;
    const refresh = () => {
      const p = current();
      custom.disabled = !p;
      if (!p) { custom.checked = false; }
      box.classList.toggle("hidden", !custom.checked || !p);
      if (custom.checked && p) { ed = entEditor(p.entitlements); clear(box).append(ed.el); } else ed = null;
      onChange(p);
    };
    sel.addEventListener("change", refresh); custom.addEventListener("change", refresh);
    const el = h("div", { class: "field" }, h("label", null, "Plan template"), sel,
      h("label", { class: "check small", style: { marginTop: "6px" } }, custom, "Customize limits and features for this key"), box,
      h("span", { class: "hint" }, "Templates set the term and limits. Manage them on the Plans page."));
    return { el, plan: current, overrides: () => (ed ? ed.get() : null) };
  }

  // ------------------------------------------------- release enforcement UI
  function enforcePreview(f) {
    const box = h("div");
    const draw = () => {
      clear(box);
      const when = f.enforce.value ? new Date(f.enforce.value).toLocaleString() : null;
      const v = f.latest.value || "?";
      if (f.min.value) box.append(h("div", { class: "app-banner critical", style: { marginBottom: "8px" } }, h("b", null, "Update screen (blocked)"), h("p", null, `Versions below ${f.min.value} cannot be used. The app shows only: "Please update to LeadOutreach ${v} to continue" with a Download button.`)));
      if (f.mandatory.checked && when) box.append(h("div", { class: "app-banner warning", style: { marginBottom: "8px" } }, h("b", null, "Before " + when + ": warning banner"), h("p", null, `"Update to ${v} required by ${when}" with a live countdown. The app keeps working.`)),
        h("div", { class: "app-banner critical", style: { marginBottom: "8px" } }, h("b", null, "After " + when + ": blocked"), h("p", null, `Apps below ${v} show the update screen and cannot be used.`)));
      else if (f.mandatory.checked) box.append(h("div", { class: "app-banner critical", style: { marginBottom: "8px" } }, h("b", null, "Blocked immediately"), h("p", null, `Apps below ${v} show the update screen now. Set "Require update after" to give users a countdown first.`)));
      else box.append(h("div", { class: "app-banner info", style: { marginBottom: "8px" } }, h("b", null, `LeadOutreach ${v} is available`), h("p", null, "A dismissible banner. Nothing is blocked.")));
    };
    for (const el of Object.values(f)) { el.addEventListener("input", draw); el.addEventListener("change", draw); }
    draw();
    return box;
  }

  return { viewPlans, viewOrders, viewIntegrations, entitlementsPanel, planPicker, enforcePreview };
}
