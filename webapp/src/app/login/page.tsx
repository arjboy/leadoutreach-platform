"use client";
import { Suspense, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { sb } from "@/lib/supabase";

const PENDING = "lo-login-pending";

function Login() {
  const router = useRouter();
  const params = useSearchParams();
  const reason = params.get("reason");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [stage, setStage] = useState<"email" | "code">("email");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [cool, setCool] = useState(0);
  const claiming = useRef(false);

  // Only a sign-in that THIS page started (code entry, or the emailed link) may take over the account.
  // Restoring an old session elsewhere never calls lo_claim_device, so a stale device cannot steal it back.
  const finish = async () => {
    if (claiming.current) return;
    claiming.current = true;
    const label = (navigator.userAgent.match(/\((.*?)\)/)?.[1] || "browser").slice(0, 100);
    const { error } = await sb().rpc("lo_claim_device", { p_label: label });
    if (error) { claiming.current = false; setErr(error.message); return; }
    try { sessionStorage.removeItem(PENDING); } catch {}
    router.replace("/dashboard");
  };

  useEffect(() => {
    const fromLink = typeof location !== "undefined" && /access_token=|error_description=/.test(location.hash);
    const { data: sub } = sb().auth.onAuthStateChange((ev, s) => {
      let pending = false; try { pending = !!sessionStorage.getItem(PENDING); } catch {}
      if (ev === "SIGNED_IN" && s && (pending || fromLink)) finish();
    });
    if (fromLink && /error_description=/.test(location.hash)) setErr(decodeURIComponent(location.hash.match(/error_description=([^&]+)/)?.[1] || "Sign-in link is invalid or expired").replace(/\+/g, " "));
    return () => sub.subscription.unsubscribe();
  }, [router]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (cool > 0) { const t = setTimeout(() => setCool(cool - 1), 1000); return () => clearTimeout(t); } }, [cool]);

  async function send(e?: React.FormEvent) {
    e?.preventDefault();
    setErr(""); setBusy(true);
    try { sessionStorage.setItem(PENDING, "1"); } catch {}
    const { error } = await sb().auth.signInWithOtp({ email: email.trim(), options: { shouldCreateUser: true, emailRedirectTo: `${location.origin}/login` } });
    setBusy(false);
    if (error) { setErr(/rate|seconds/i.test(error.message) ? "Too many emails requested. Wait a minute and try again." : error.message); return; }
    setStage("code"); setCool(45);
  }

  /** Accepts a 6-digit code, the emailed sign-in link (right-click "Sign in" > Copy link address), or the localhost URL the link redirected to. */
  async function verify(e: React.FormEvent) {
    e.preventDefault();
    setErr(""); setBusy(true);
    const raw = code.trim();
    try {
      if (/^\d{6,8}$/.test(raw)) {
        const { error } = await sb().auth.verifyOtp({ email: email.trim(), token: raw, type: "email" });
        if (error) throw error;
      } else {
        let u: URL;
        try { u = new URL(raw); } catch { throw new Error("Paste the full link from the email, or the code."); }
        const q = new URLSearchParams(u.hash.replace(/^#/, "") || u.search);
        if (q.get("access_token") && q.get("refresh_token")) {
          const { error } = await sb().auth.setSession({ access_token: q.get("access_token")!, refresh_token: q.get("refresh_token")! });
          if (error) throw error;
        } else if (q.get("token") || q.get("token_hash")) {
          const type = (q.get("type") || "magiclink") as "magiclink" | "email" | "signup";
          const { error } = await sb().auth.verifyOtp({ token_hash: (q.get("token") || q.get("token_hash"))!, type });
          if (error) throw error;
        } else if (q.get("error_code")) {
          throw new Error("That link was already used or has expired. Request a new email and use it once.");
        } else throw new Error("That doesn't look like a sign-in link.");
      }
      await finish();
    } catch (x) {
      setErr(x instanceof Error && !/invalid|expired|otp/i.test(x.message) ? x.message : "That didn't work — the link or code may be expired or already used. Request a new email.");
    }
    setBusy(false);
  }

  return (
    <div className="auth">
      <div className="card">
        <div className="brand" style={{ padding: 0 }}><i>L</i> LeadOutreach</div>
        {reason === "other_device" && <div className="banner warn" role="alert"><div><b>Signed out.</b> This account was signed in on another device. LeadOutreach allows one device at a time.</div></div>}
        {stage === "email" ? (
          <form className="col" onSubmit={send}>
            <div><h1>Sign in or create account</h1><p className="muted" style={{ margin: "6px 0 0" }}>Enter your email. We'll email you a sign-in link — no password, no license key.</p></div>
            <label className="field">Email<input className="input" type="email" autoComplete="email" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com" /></label>
            {err && <div className="banner danger" role="alert">{err}</div>}
            <button className="btn primary" disabled={busy || !email}>{busy ? "Sending…" : "Continue with email"}</button>
            <button type="button" className="btn ghost sm" onClick={() => { try { sessionStorage.setItem(PENDING, "1"); } catch {} setErr(""); setStage("code"); }}>I already have a link or code from an email</button>
            <p className="faint small" style={{ margin: 0 }}>Signing in here ends your session on any other device.</p>
          </form>
        ) : (
          <form className="col" onSubmit={verify}>
            <div><h1>Check your email</h1><p className="muted" style={{ margin: "6px 0 0" }}>We sent a message to <b style={{ color: "var(--text)" }}>{email}</b>.</p></div>
            <div className="banner info small"><div><b>No code in the email?</b> Right-click <b>Sign in</b> in the email, choose <b>Copy link address</b>, and paste it below. (If you click it and land on a “localhost” error page, copy that page's address and paste it instead.)</div></div>
            <label className="field">Link or code<input className="input mono" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value.trim())} placeholder="Paste the link, or a 6-digit code" /></label>
            {err && <div className="banner danger" role="alert">{err}</div>}
            <button className="btn primary" disabled={busy || code.length < 6}>{busy ? "Signing in…" : "Sign in"}</button>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <button type="button" className="btn ghost sm" onClick={() => { setStage("email"); setCode(""); setErr(""); }}>Use a different email</button>
              <button type="button" className="btn ghost sm" disabled={cool > 0 || busy || !email} onClick={() => send()}>{cool > 0 ? `Resend in ${cool}s` : "Resend email"}</button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
export default function Page() { return <Suspense><Login /></Suspense>; }
