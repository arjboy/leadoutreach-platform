import { beforeEach, describe, expect, it } from "vitest";
import { E, admin, call, resetDb } from "./helpers";

describe("public site pages", () => {
  it.each(["/", "/privacy", "/terms", "/pricing"])("%s serves HTML with CSP and security headers", async (p) => {
    const r = await call(p);
    expect(r.status).toBe(200);
    expect(r.headers.get("content-type")).toMatch(/^text\/html/);
    expect(r.headers.get("content-security-policy")).toContain("style-src 'self'");
    expect(r.headers.get("content-security-policy")).toContain("frame-ancestors 'none'");
    expect(r.headers.get("x-content-type-options")).toBe("nosniff");
    expect(r.headers.get("strict-transport-security")).toMatch(/max-age=\d{7,}/);
    expect(r.text).toContain("LeadOutreach");
    expect(r.text).not.toContain("<script");
  });

  it("fills {{SUPPORT_EMAIL}} from the var, escaped, and never leaves the placeholder", async () => {
    const old = E.SUPPORT_EMAIL;
    E.SUPPORT_EMAIL = 'help@example.test"><b>';
    try {
      const r = await call("/privacy");
      expect(r.text).not.toContain("{{SUPPORT_EMAIL}}");
      expect(r.text).toContain("help@example.test&quot;&gt;&lt;b&gt;");
      expect(r.text).not.toContain("<b>");
    } finally {
      E.SUPPORT_EMAIL = old;
    }
  });

  it("uses a neutral fallback when SUPPORT_EMAIL is unset", async () => {
    const old = E.SUPPORT_EMAIL;
    E.SUPPORT_EMAIL = "";
    try {
      const r = await call("/terms");
      expect(r.text).not.toContain("{{SUPPORT_EMAIL}}");
      expect(r.text).toContain("support contact");
    } finally {
      E.SUPPORT_EMAIL = old;
    }
  });

  it("privacy page carries the required statements", async () => {
    const r = await call("/privacy");
    for (const s of ["Limited Use", "Windows Credential Manager", "myaccount.google.com/permissions", "gmail.send", "Arth"])
      expect(r.text).toContain(s);
  });

  it("serves the stylesheet and keeps /healthz JSON", async () => {
    const css = await call("/site.css");
    expect(css.status).toBe(200);
    expect(css.headers.get("content-type")).toMatch(/css/);
    const h = await call("/healthz");
    expect(h.body).toEqual({ ok: true, service: "leadgen-license" });
  });

  it("rejects non-GET on pages", async () => {
    expect((await call("/privacy", { method: "POST", body: "{}" })).status).toBe(405);
    expect((await call("/pricing", { method: "POST", body: "{}" })).status).toBe(405);
  });
});

describe("pricing page", () => {
  beforeEach(resetDb);

  it("renders active plans with correct term text and excludes archived plans", async () => {
    const created = await admin("POST", "/plans", { name: "Weekly test plan", term_seconds: 7 * 86400, entitlements: {} });
    expect(created.status).toBe(201);
    const archived = await admin("POST", "/plans", { name: "Archived test plan", term_seconds: 30 * 86400, entitlements: {} });
    expect(archived.status).toBe(201);
    expect((await admin("DELETE", `/plans/${archived.body.id}`)).status).toBe(200);

    const r = await call("/pricing");
    expect(r.status).toBe(200);
    expect(r.text).toContain("Weekly test plan");
    expect(r.text).toContain("7 days");
    expect(r.text).not.toContain("Archived test plan");

    // seeded default plans, whose terms exercise every branch of the term-text helper
    expect(r.text).toContain("Trial");
    expect(r.text).toContain("3 days");
    expect(r.text).toContain("Starter");
    expect(r.text).toContain("1 month");
    expect(r.text).toContain("Pro");
    expect(r.text).toContain("1 year");
    expect(r.text).toContain("Unlimited");
    expect(r.text).toContain("Lifetime");
  });

  it("shows a set price_display, HTML-escaped", async () => {
    const created = await admin("POST", "/plans", {
      name: "XSS test plan",
      term_seconds: 86400,
      price_display: "<script>alert(1)</script>",
      entitlements: {},
    });
    expect(created.status).toBe(201);

    const r = await call("/pricing");
    expect(r.text).toContain("XSS test plan");
    expect(r.text).not.toContain("<script>alert(1)</script>");
    expect(r.text).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
  });

  it("shows Contact us with a mailto link when no price is set", async () => {
    const created = await admin("POST", "/plans", { name: "No price test plan", term_seconds: 86400, entitlements: {} });
    expect(created.status).toBe(201);

    const r = await call("/pricing");
    expect(r.text).toContain("Contact us");
    expect(r.text).toContain(`mailto:${E.SUPPORT_EMAIL}`);
  });
});
