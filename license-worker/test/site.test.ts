import { describe, expect, it } from "vitest";
import { E, call } from "./helpers";

describe("public site pages", () => {
  it.each(["/", "/privacy", "/terms"])("%s serves HTML with CSP and security headers", async (p) => {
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
  });
});
