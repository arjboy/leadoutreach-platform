// Tiny DOM + chart helpers. Everything is built with DOM APIs (no innerHTML) so server data can never inject markup.
const SVG_NS = "http://www.w3.org/2000/svg";

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  apply(el, props, children);
  return el;
}
export function s(tag, props, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  apply(el, props, children);
  return el;
}
function apply(el, props, children) {
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.setAttribute("class", v);
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (k === "checked" || k === "disabled" || k === "selected") el[k] = !!v;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  add(el, children);
}
function add(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}
export const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };

// ---------------------------------------------------------------- formatting
export const nf = new Intl.NumberFormat("en-US");
export const fmtNum = (n) => (n === null || n === undefined ? "-" : nf.format(n));
export function fmtCompact(n) {
  if (n === null || n === undefined) return "-";
  return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(n);
}
export function fmtDate(ts) {
  if (!ts) return "-";
  return new Date(ts * 1000).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}
export function fmtDateTime(ts) {
  if (!ts) return "-";
  return new Date(ts * 1000).toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
export function ago(ts, now = Date.now() / 1000) {
  if (!ts) return "never";
  const d = Math.max(0, now - ts);
  if (d < 90) return "just now";
  if (d < 3600) return Math.round(d / 60) + " min ago";
  if (d < 86400) return Math.round(d / 3600) + " h ago";
  if (d < 86400 * 45) return Math.round(d / 86400) + " d ago";
  return fmtDate(ts);
}
export function inDays(ts, now = Date.now() / 1000) {
  if (ts === null || ts === undefined) return "never";
  const d = ts - now;
  if (d <= 0) return "ended " + ago(ts, now);
  if (d < 86400) return "in " + Math.max(1, Math.round(d / 3600)) + " h";
  return "in " + Math.round(d / 86400) + " d";
}
export const PLAN_LABEL = { week: "1 week", year: "1 year", lifetime: "Lifetime", custom: "Custom" };
/** "3 hours", "1 day" for a term in seconds (whole days, else hours). */
export function termLabel(sec) {
  if (!sec) return "";
  const [n, u] = sec % 86400 === 0 ? [sec / 86400, "day"] : [Math.round(sec / 3600), "hour"];
  return n + " " + u + (n === 1 ? "" : "s");
}
export const planText = (p, termSeconds) => (p === "custom" && termSeconds ? "Custom (" + termLabel(termSeconds) + ")" : PLAN_LABEL[p] || p);
export const planBadge = (p, termSeconds) => h("span", { class: "badge plan" }, planText(p, termSeconds));
export const statusBadge = (st) => h("span", { class: "badge " + st }, st);
export const maskKey = (hint) => "••••-••••-••••-••••-" + hint;

// -------------------------------------------------------------------- toasts
let toastHost;
export function toast(msg, err = false) {
  if (!toastHost) { toastHost = h("div", { class: "toasts", role: "status", "aria-live": "polite" }); document.body.append(toastHost); }
  const t = h("div", { class: "toast" + (err ? " err" : "") }, msg);
  toastHost.append(t);
  setTimeout(() => t.remove(), err ? 6000 : 2600);
}
export async function copyText(text, label = "Copied") {
  try { await navigator.clipboard.writeText(text); toast(label); }
  catch {
    const ta = h("textarea", { style: { position: "fixed", opacity: "0" } }); ta.value = text; document.body.append(ta); ta.select();
    try { document.execCommand("copy"); toast(label); } catch { toast("Copy failed - select and copy manually", true); }
    ta.remove();
  }
}
export function download(filename, text, type = "text/csv") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = h("a", { href: url, download: filename });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
export function csvEscape(v) {
  let x = v === null || v === undefined ? "" : String(v);
  if (/^[=+\-@\t\r]/.test(x)) x = "'" + x; // neutralise spreadsheet formula injection
  return /[",\n\r]/.test(x) ? '"' + x.replace(/"/g, '""') + '"' : x;
}

// ------------------------------------------------------------------- dialogs
export function dialog({ title, subtitle, body, actions = [], wide = false, onClose }) {
  const dlg = h("dialog", { class: wide ? "wide" : "" });
  const close = () => { dlg.close(); };
  dlg.append(
    h("div", { class: "dlg-head" }, h("div", null, h("h2", null, title), subtitle && h("div", { class: "muted small" }, subtitle)),
      h("button", { class: "btn ghost sm", "aria-label": "Close", onclick: close }, "✕")),
    h("div", { class: "dlg-body" }, body),
    h("div", { class: "dlg-foot" }, actions.map((a) => a.el || h("button", { class: "btn " + (a.kind || ""), onclick: () => a.onclick(close, dlg) }, a.label))),
  );
  dlg.addEventListener("close", () => { dlg.remove(); onClose && onClose(); });
  document.body.append(dlg);
  dlg.showModal();
  return { dlg, close };
}
export function confirmDialog(title, message, confirmLabel = "Confirm", danger = false) {
  return new Promise((resolve) => {
    let done = false;
    dialog({
      title, body: h("p", { style: { margin: 0 } }, message),
      onClose: () => { if (!done) resolve(false); },
      actions: [
        { label: "Cancel", onclick: (c) => c() },
        { label: confirmLabel, kind: danger ? "danger" : "primary", onclick: (c) => { done = true; resolve(true); c(); } },
      ],
    });
  });
}

// -------------------------------------------------------------------- charts
function niceMax(v) {
  if (v <= 4) return 4;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  const n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
}
const colors = ["var(--c1)", "var(--c2)", "var(--c3)", "var(--c4)"];

/** Multi-series line/area chart. series: [{name, values, color?, area?}] labels: string[] */
export function lineChart({ labels, series, height = 220, format = fmtNum }) {
  const W = 720, H = height, L = 40, R = 10, T = 10, B = 24;
  const n = labels.length;
  const max = niceMax(Math.max(1, ...series.flatMap((x) => x.values)));
  const X = (i) => L + (n <= 1 ? 0 : (i * (W - L - R)) / (n - 1));
  const Y = (v) => T + (H - T - B) * (1 - v / max);
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Chart of " + series.map((x) => x.name).join(", ") });
  for (let i = 0; i <= 4; i++) {
    const v = (max * i) / 4, y = Y(v);
    svg.append(s("line", { class: "grid", x1: L, x2: W - R, y1: y, y2: y }), s("text", { x: L - 6, y: y + 4, "text-anchor": "end" }, fmtCompact(Math.round(v))));
  }
  const step = Math.max(1, Math.ceil(n / 7));
  labels.forEach((lb, i) => { if (i % step === 0 || i === n - 1) svg.append(s("text", { x: X(i), y: H - 6, "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle" }, lb.slice(5))); });
  series.forEach((sr, si) => {
    const col = sr.color || colors[si % colors.length];
    const pts = sr.values.map((v, i) => [X(i), Y(v)]);
    if (!pts.length) return;
    const d = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
    if (sr.area) svg.append(s("path", { d: d + ` L${pts[pts.length - 1][0]} ${Y(0)} L${pts[0][0]} ${Y(0)} Z`, fill: col, opacity: ".12" }));
    svg.append(s("path", { d, fill: "none", stroke: col, "stroke-width": 2.2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    if (n <= 40) pts.forEach((p) => svg.append(s("circle", { cx: p[0], cy: p[1], r: 2.6, fill: col })));
  });
  const hover = s("line", { class: "hover-line", y1: T, y2: H - B });
  svg.append(hover);
  const tip = h("div", { class: "tip" });
  const wrap = h("div", { class: "chart-wrap" }, svg, tip);
  const overlay = s("rect", { x: L, y: T, width: W - L - R, height: H - T - B, fill: "transparent" });
  overlay.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const i = Math.max(0, Math.min(n - 1, Math.round(((px - L) / (W - L - R)) * (n - 1))));
    hover.setAttribute("x1", X(i)); hover.setAttribute("x2", X(i)); hover.style.opacity = "1";
    clear(tip).append(h("b", null, labels[i]), ...series.map((sr) => h("div", null, sr.name + ": " + format(sr.values[i]))));
    tip.style.opacity = "1";
    tip.style.left = Math.min(r.width - 140, Math.max(0, (X(i) / W) * r.width + 12)) + "px";
    tip.style.top = "6px";
  });
  overlay.addEventListener("mouseleave", () => { hover.style.opacity = "0"; tip.style.opacity = "0"; });
  svg.append(overlay);
  const legend = series.length > 1 ? h("div", { class: "legend", style: { marginTop: "10px" } }, series.map((sr, si) => h("span", null, h("i", { style: { background: sr.color || colors[si % colors.length] } }), sr.name))) : null;
  return h("div", null, wrap, legend);
}

/** Vertical bars (one series). */
export function barChart({ labels, values, height = 160, color = "var(--c1)", name = "", format = fmtNum }) {
  const W = 720, H = height, L = 40, R = 10, T = 10, B = 24;
  const n = labels.length, max = niceMax(Math.max(1, ...values));
  const bw = ((W - L - R) / Math.max(1, n)) * 0.68;
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": name + " per day" });
  for (let i = 0; i <= 3; i++) {
    const v = (max * i) / 3, y = T + (H - T - B) * (1 - v / max);
    svg.append(s("line", { class: "grid", x1: L, x2: W - R, y1: y, y2: y }), s("text", { x: L - 6, y: y + 4, "text-anchor": "end" }, fmtCompact(Math.round(v))));
  }
  const step = Math.max(1, Math.ceil(n / 7));
  values.forEach((v, i) => {
    const cx = L + ((i + 0.5) * (W - L - R)) / n, hgt = (H - T - B) * (v / max);
    const bar = s("rect", { x: cx - bw / 2, y: H - B - hgt, width: bw, height: Math.max(v ? 1 : 0, hgt), rx: 3, fill: color });
    bar.append(s("title", null, `${labels[i]}: ${format(v)} ${name}`));
    svg.append(bar);
    if (i % step === 0 || i === n - 1) svg.append(s("text", { x: cx, y: H - 6, "text-anchor": "middle" }, labels[i].slice(5)));
  });
  return svg;
}

/** Horizontal bar list for distributions. */
export function hbars(rows, { total } = {}) {
  const max = Math.max(1, ...rows.map((r) => r.n));
  if (!rows.length) return h("div", { class: "muted" }, "No data yet");
  return h("div", null, rows.map((r) => h("div", { class: "hbar" },
    h("span", { class: "mono", title: r.label }, r.label), h("div", { class: "track" }, h("div", { class: "fill", style: { width: (r.n / max) * 100 + "%" } })),
    h("span", { class: "num right" }, fmtNum(r.n)))));
}

export function stackBar(parts) {
  const total = parts.reduce((a, p) => a + p.n, 0) || 1;
  return h("div", null,
    h("div", { class: "stackbar" }, parts.filter((p) => p.n).map((p) => h("div", { title: `${p.label}: ${p.n}`, style: { width: (p.n / total) * 100 + "%", background: p.color } }))),
    h("div", { class: "legend", style: { marginTop: "8px" } }, parts.map((p) => h("span", null, h("i", { style: { background: p.color } }), `${p.label} ${fmtNum(p.n)}`))));
}

export const icons = {
  overview: () => svgIcon("M3 12l9-9 9 9M5 10v10h5v-6h4v6h5V10"),
  licenses: () => svgIcon("M15 7a4 4 0 11-6.5 3.1L3 15.6V19h3v-2h2v-2h2l2.4-2.4A4 4 0 0015 7z"),
  devices: () => svgIcon("M4 5h16v11H4zM8 20h8M12 16v4"),
  announce: () => svgIcon("M4 10v4h3l7 4V6L7 10H4zM17 9a4 4 0 010 6"),
  releases: () => svgIcon("M12 3v12m0 0l-4-4m4 4l4-4M4 19h16"),
  plans: () => svgIcon("M4 5h16v4H4zM4 11h16v4H4zM4 17h10v3H4z"),
  orders: () => svgIcon("M6 6h15l-2 9H8zM6 6L5 3H2M9 20a1 1 0 100-2 1 1 0 000 2zM18 20a1 1 0 100-2 1 1 0 000 2z"),
  plug: () => svgIcon("M9 3v5M15 3v5M6 8h12v3a6 6 0 01-12 0zM12 17v4"),
  audit: () => svgIcon("M6 3h9l4 4v14H6zM9 12h7M9 16h7M9 8h3"),
  settings: () => svgIcon("M6 11V8a6 6 0 0112 0v3M5 11h14v10H5zM12 15v2"),
  sun: () => svgIcon("M12 4V2m0 20v-2M4 12H2m20 0h-2M6 6L4.6 4.6M19.4 19.4L18 18M18 6l1.4-1.4M4.6 19.4L6 18M12 8a4 4 0 100 8 4 4 0 000-8z"),
  logout: () => svgIcon("M9 4H5v16h4M16 8l4 4-4 4M20 12H9"),
  check: () => svgIcon("M5 12.5l4.5 4.5L19 7.5", "white", 3),
};
function svgIcon(d, stroke = "currentColor", w = 1.8) {
  return s("svg", { viewBox: "0 0 24 24", fill: "none", stroke, "stroke-width": w, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" }, s("path", { d }));
}
