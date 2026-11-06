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
  useEffect(() => {
    const finish = async () => {
      if (claiming.current) return;
      claiming.current = true;
      const label = (navigator.userAgent.match(/\((.*?)\)/)?.[1] || "browser").slice(0, 100);
      const { error } = await sb().rpc("lo_claim_device", { p_label: label });
      if (error) { claiming.current = false; setErr(error.message); return; }
      try { sessionStorage.removeItem(PENDING); } catch {}
      router.replace("/dashboard");
    };
    const fromLink = typeof location !== "undefined" && /access_token=|error_description=/.test(location.hash);
    const { data: sub } = sb().auth.onAuthStateChange((ev, s) => {
      let pending = false; try { pending = !!sessionStorage.getItem(PENDING); } catch {}
      if (ev === "SIGNED_IN" && s && (pending || fromLink)) finish();
    });
    if (fromLink && /error_description=/.test(location.hash)) setErr(decodeURIComponent(location.hash.match(/error_description=([^&]+)/)?.[1] || "Sign-in link is invalid or expired").replace(/\+/g, " "));
    return () => sub.subscription.unsubscribe();
  }, [router]);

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

  async function verify(e: React.FormEvent) {
    e.preventDefault();
    setErr(""); setBusy(true);
    const { error } = await sb().auth.verifyOtp({ email: email.trim(), token: code.trim(), type: "email" });
    setBusy(false);
    if (error) setErr("That code didn't work. Check it and try again, or request a new one.");
  }

  return (
    <div className="auth">
      <div className="card">
        <div className="brand" style={{ padding: 0 }}><i>L</i> LeadOutreach</div>
        {reason === "other_device" && <div className="banner warn" role="alert"><div><b>Signed out.</b> This account was signed in on another device. LeadOutreach allows one device at a time.</div></div>}
        {stage === "email" ? (
          <form className="col" onSubmit={send}>
            <div><h1>Sign in or create account</h1><p className="muted" style={{ margin: "6px 0 0" }}>Enter your email. We'll send you a sign-in link and code — no password, no license key.</p></div>
            <label className="field">Email<input className="input" type="email" autoComplete="email" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com" /></label>
            {err && <div className="banner danger" role="alert">{err}</div>}
            <button className="btn primary" disabled={busy || !email}>{busy ? "Sending…" : "Continue with email"}</button>
            <p className="faint small" style={{ margin: 0 }}>Signing in here ends your session on any other device.</p>
          </form>
        ) : (
          <form className="col" onSubmit={verify}>
            <div><h1>Check your email</h1><p className="muted" style={{ margin: "6px 0 0" }}>We sent a message to <b style={{ color: "var(--text)" }}>{email}</b>. Click the link in it, or enter the code below if the email has one.</p></div>
            <label className="field">Code<input className="input mono" inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value.replace(/\s/g, ""))} placeholder="123456" /></label>
            {err && <div className="banner danger" role="alert">{err}</div>}
            <button className="btn primary" disabled={busy || code.length < 6}>{busy ? "Verifying…" : "Verify and sign in"}</button>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <button type="button" className="btn ghost sm" onClick={() => { setStage("email"); setCode(""); setErr(""); }}>Use a different email</button>
              <button type="button" className="btn ghost sm" disabled={cool > 0 || busy} onClick={() => send()}>{cool > 0 ? `Resend in ${cool}s` : "Resend email"}</button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
export default function Page() { return <Suspense><Login /></Suspense>; }
