import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { selectRecipients } from "../src/notice_email";
import { E, admin, makeKey, resetDb } from "./helpers";

beforeEach(async () => {
  await resetDb();
  await E.DB.prepare("DELETE FROM email_optout").run();
  delete E.RESEND_API_KEY;
  E.FROM_EMAIL = "";
});
afterEach(() => vi.restoreAllMocks());

async function seed() {
  const a = await makeKey("week", { customer_email: "Ann@Example.com", customer_name: "Ann" });
  await makeKey("year", { customer_email: "ann@example.com" }); // duplicate address (case-insensitive)
  const b = await makeKey("year", { customer_email: "bob@example.com" });
  const rev = await makeKey("year", { customer_email: "revoked@example.com" });
  await admin("POST", `/licenses/${rev.id}/revoke`);
  const exp = await makeKey("week", { customer_email: "expired@example.com" });
  await E.DB.prepare("UPDATE licenses SET status = 'expired' WHERE id = ?").bind(exp.id).run();
  await makeKey("year"); // no e-mail on file
  await makeKey("lifetime", { customer_email: "carol@example.com", customer_name: "Carol\r\nBcc: x@evil.test" });
  return { a, b };
}
const body = { subject: "Service notice", body: "The update is out.", confirm_count: 3 };

describe("selectRecipients", () => {
  it("dedupes, excludes revoked/expired/no-email/opted-out, honours plan and status filters", async () => {
    await seed();
    const all = await selectRecipients(E, {});
    expect(all.map((r) => r.email).sort()).toEqual(["ann@example.com", "bob@example.com", "carol@example.com"]);
    expect(all.find((r) => r.email === "ann@example.com")!.name).toBe("Ann");
    expect((await selectRecipients(E, { plan: "year" })).map((r) => r.email).sort()).toEqual(["ann@example.com", "bob@example.com"]);
    expect((await selectRecipients(E, { statuses: ["revoked", "expired"] }))).toEqual([]); // never mailed even if asked
    expect((await selectRecipients(E, { statuses: ["active"] }))).toEqual([]); // all seeded keys are unused
    expect((await admin("POST", "/email-optouts", { email: "BOB@example.com" })).status).toBe(201);
    expect((await selectRecipients(E, {})).map((r) => r.email)).not.toContain("bob@example.com");
  });
});

describe("POST /admin/api/email-customers", () => {
  it("without a provider: preview returns a copyable BCC list, CSV and ready subject/body; send is refused", async () => {
    await seed();
    const r = await admin("POST", "/email-customers/preview", { subject: "Service notice", body: "The update is out." });
    expect(r.status).toBe(200);
    expect(r.body).toMatchObject({ count: 3, mode: "manual" });
    expect(r.body.bcc.split(", ").sort()).toEqual(["ann@example.com", "bob@example.com", "carol@example.com"]);
    expect(r.body.csv.split("\n")[0]).toBe("email,name,license_id");
    expect(r.body.csv).toContain("ann@example.com,Ann,lic_");
    expect(r.body.subject).toBe("Service notice");
    expect(r.body.body).toContain("The update is out.");
    expect(r.body.body).toContain("service notice");
    expect((await admin("POST", "/email-customers/send", body)).status).toBe(409);
  });
  it("preview validates input and plan", async () => {
    expect((await admin("POST", "/email-customers/preview", { subject: "", body: "x" })).status).toBe(400);
    expect((await admin("POST", "/email-customers/preview", { subject: "s", body: "x", plan: "gold" })).status).toBe(400);
  });
  it("with a provider: needs the confirmed count, sends personalised batch mail, logs each recipient", async () => {
    await seed();
    E.RESEND_API_KEY = "re_test_1";
    E.FROM_EMAIL = "LeadOutreach <notice@example.test>";
    const calls: any[] = [];
    const real = globalThis.fetch;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: any, init?: any) => {
      if (String(input).startsWith("https://api.resend.com/")) {
        calls.push({ url: String(input), init });
        return new Response(JSON.stringify({ data: [] }), { status: 200 });
      }
      return real(input, init);
    });
    expect((await admin("POST", "/email-customers/send", { ...body, confirm_count: 99 })).status).toBe(409);
    expect(calls).toHaveLength(0);
    const r = await admin("POST", "/email-customers/send", body);
    expect(r.status).toBe(200);
    expect(r.body).toMatchObject({ ok: true, attempted: 3, sent: 3, failed: 0 });
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe("https://api.resend.com/emails/batch");
    expect(calls[0].init.headers.authorization).toBe("Bearer re_test_1");
    const sent = JSON.parse(calls[0].init.body);
    expect(sent).toHaveLength(3);
    const ann = sent.find((m: any) => m.to[0] === "ann@example.com");
    expect(ann.text.startsWith("Hi Ann,")).toBe(true);
    expect(ann.text).toContain("stop notices");
    expect(ann.from).toBe("LeadOutreach <notice@example.test>");
    const carol = sent.find((m: any) => m.to[0] === "carol@example.com");
    expect(carol.text.split("\n")[0]).toBe("Hi Carol  Bcc: x@evil.test,"); // header injection neutralised
    const log = (await E.DB.prepare("SELECT to_email, status, mode FROM email_log ORDER BY id").all()).results as any[];
    expect(log).toHaveLength(3);
    expect(log.every((l) => l.status === "sent" && l.mode === "resend")).toBe(true);
  });
  it("records provider failures per recipient", async () => {
    await seed();
    E.RESEND_API_KEY = "re_test_1";
    E.FROM_EMAIL = "n@example.test";
    const real = globalThis.fetch;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: any, init?: any) =>
      String(input).startsWith("https://api.resend.com/") ? new Response("nope", { status: 500 }) : real(input, init));
    const r = await admin("POST", "/email-customers/send", body);
    expect(r.body).toMatchObject({ ok: false, sent: 0, failed: 3 });
    const log = (await E.DB.prepare("SELECT status, error FROM email_log").all()).results as any[];
    expect(log.every((l) => l.status === "failed" && String(l.error).includes("500"))).toBe(true);
  });
  it("requires admin auth", async () => {
    const { call } = await import("./helpers");
    expect((await call("/admin/api/email-customers/preview", { method: "POST", body: "{}" })).status).toBe(401);
  });
});
