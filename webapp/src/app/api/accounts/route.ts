import nodemailer from "nodemailer";
import { handle, encrypt, decrypt, HttpError } from "@/lib/server";

export const runtime = "nodejs";

interface SmtpCfg { host: string; port: number; secure: boolean; user: string; from: string }

function transport(cfg: SmtpCfg, pass: string) {
  return nodemailer.createTransport({ host: cfg.host, port: cfg.port, secure: cfg.secure, auth: { user: cfg.user, pass }, connectionTimeout: 15000, greetingTimeout: 15000, socketTimeout: 20000 });
}

/** Account + secret management. Secrets are AES-GCM encrypted here and are never returned to the browser. */
export const POST = handle(async (req, { sb, userId }) => {
  const b = await req.json();
  switch (b.action) {
    case "save_smtp": {
      const cfg: SmtpCfg = { host: String(b.host || "").trim(), port: Number(b.port) || 587, secure: !!b.secure, user: String(b.user || "").trim(), from: String(b.from || b.user || "").trim() };
      if (!cfg.host || !cfg.user) throw new HttpError(400, "Host and username are required");
      let secret: string | undefined;
      if (b.pass) secret = encrypt(String(b.pass));
      if (b.id) {
        const patch: Record<string, unknown> = { label: b.label || cfg.user, address: cfg.from, config: cfg, daily_cap: Number(b.daily_cap) || 40, status: "ready" };
        if (secret) patch.secret = secret;
        const { error } = await sb.from("lo_accounts").update(patch).eq("id", b.id);
        if (error) throw new HttpError(400, error.message);
        return { ok: true };
      }
      if (!secret) throw new HttpError(400, "Password / app password is required");
      const { count } = await sb.from("lo_accounts").select("id", { count: "exact", head: true }).eq("channel", "email");
      const { error } = await sb.from("lo_accounts").insert({ user_id: userId, channel: "email", label: b.label || cfg.user, address: cfg.from, config: cfg, secret, daily_cap: Number(b.daily_cap) || 40, is_default: !count });
      if (error) throw new HttpError(400, error.message);
      return { ok: true };
    }
    case "test_smtp": {
      const { data: a } = await sb.from("lo_accounts").select("*").eq("id", b.id).eq("channel", "email").single();
      if (!a) throw new HttpError(404, "Account not found");
      try { await transport(a.config as SmtpCfg, decrypt(a.secret)).verify(); await sb.from("lo_accounts").update({ status: "ready" }).eq("id", a.id); return { ok: true }; }
      catch (e) { await sb.from("lo_accounts").update({ status: "needs_reauth" }).eq("id", a.id); throw new HttpError(400, `SMTP check failed: ${e instanceof Error ? e.message : "unknown error"}`); }
    }
    case "save_wa_engine": {
      const url = String(b.url || "").trim();
      if (url && !/^https:\/\//i.test(url)) throw new HttpError(400, "Engine URL must start with https://");
      const { error } = await sb.from("lo_accounts").insert({ user_id: userId, channel: "whatsapp", label: b.label || "WhatsApp engine", address: b.number || "", config: { engine_url: url }, secret: b.token ? encrypt(String(b.token)) : "", daily_cap: Number(b.daily_cap) || 30, status: url ? "ready" : "manual" });
      if (error) throw new HttpError(400, error.message);
      return { ok: true };
    }
    case "set_default": {
      await sb.from("lo_accounts").update({ is_default: false }).eq("channel", b.channel);
      await sb.from("lo_accounts").update({ is_default: true }).eq("id", b.id);
      return { ok: true };
    }
    case "set_places_key": {
      const v = String(b.key || "").trim();
      const { error } = await sb.from("lo_settings").upsert({ user_id: userId, key: "places_key_enc", value: v ? encrypt(v) : "" }, { onConflict: "user_id,key" });
      if (error) throw new HttpError(400, error.message);
      await sb.from("lo_settings").upsert({ user_id: userId, key: "places_key_set", value: v ? "1" : "" }, { onConflict: "user_id,key" });
      return { ok: true };
    }
    default: throw new HttpError(400, "Unknown action");
  }
});
