"use client";
import { Suspense, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { sb } from "@/lib/supabase";

/** Email + password. Every successful sign-in calls lo_claim_device(), which ends the session on any other device. */
function Login() {
  const router = useRouter();
  const reason = useSearchParams().get("reason");
  const [mode, setMode] = useState<"in" | "up">("in");
  const [email, setEmail] = useState("");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");

  async function claimAndGo() {
    const label = (navigator.userAgent.match(/\((.*?)\)/)?.[1] || "browser").slice(0, 100);
    const { error } = await sb().rpc("lo_claim_device", { p_label: label });
    if (error) { await sb().auth.signOut(); throw new Error(error.message); }
    router.replace("/dashboard");
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErr(""); setInfo("");
    if (mode === "up") {
      if (pw.length < 8) { setErr("Use at least 8 characters for your password."); return; }
      if (pw !== pw2) { setErr("The two passwords don't match."); return; }
    }
    setBusy(true);
    try {
      if (mode === "in") {
        const { error } = await sb().auth.signInWithPassword({ email: email.trim(), password: pw });
        if (error) throw new Error(/invalid login/i.test(error.message) ? "Wrong email or password." : /confirm/i.test(error.message) ? "Confirm your email first — check your inbox for the confirmation message." : error.message);
        await claimAndGo();
      } else {
        const { data, error } = await sb().auth.signUp({ email: email.trim(), password: pw });
        if (error) throw new Error(/rate|seconds/i.test(error.message) ? "Too many emails requested right now. Wait a few minutes and try again." : /registered|already/i.test(error.message) ? "That email already has an account — switch to Sign in." : error.message);
        if (data.user && (data.user.identities?.length ?? 1) === 0) throw new Error("That email already has an account — switch to Sign in.");
        if (data.session) await claimAndGo();
        else { setInfo("Account created. We sent a confirmation email — click the link in it, then come back and sign in."); setMode("in"); setPw(""); setPw2(""); }
      }
    } catch (x) { setErr(x instanceof Error ? x.message : "Something went wrong"); }
    setBusy(false);
  }

  return (
    <div className="auth">
      <form className="card" onSubmit={submit}>
        <div className="brand" style={{ padding: 0 }}><i>L</i> LeadOutreach</div>
        {reason === "other_device" && <div className="banner warn" role="alert"><div><b>Signed out.</b> This account was signed in on another device. LeadOutreach allows one device at a time.</div></div>}
        <div className="tabs" role="tablist" style={{ marginBottom: 0 }}>
          <button type="button" role="tab" aria-selected={mode === "in"} className={mode === "in" ? "on" : ""} onClick={() => { setMode("in"); setErr(""); }}>Sign in</button>
          <button type="button" role="tab" aria-selected={mode === "up"} className={mode === "up" ? "on" : ""} onClick={() => { setMode("up"); setErr(""); setInfo(""); }}>Create account</button>
        </div>
        <label className="field">Email<input className="input" type="email" autoComplete="email" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com" /></label>
        <label className="field">Password
          <div className="row" style={{ gap: 8, flexWrap: "nowrap" }}>
            <input className="input" type={show ? "text" : "password"} autoComplete={mode === "in" ? "current-password" : "new-password"} required minLength={mode === "up" ? 8 : undefined} value={pw} onChange={(e) => setPw(e.target.value)} />
            <button type="button" className="btn sm" onClick={() => setShow(!show)} aria-pressed={show}>{show ? "Hide" : "Show"}</button></div></label>
        {mode === "up" && <label className="field">Confirm password<input className="input" type={show ? "text" : "password"} autoComplete="new-password" required value={pw2} onChange={(e) => setPw2(e.target.value)} /></label>}
        {err && <div className="banner danger" role="alert">{err}</div>}
        {info && <div className="banner ok" role="status">{info}</div>}
        <button className="btn primary" disabled={busy || !email || !pw}>{busy ? "Please wait…" : mode === "in" ? "Sign in" : "Create account"}</button>
        <p className="faint small" style={{ margin: 0 }}>Signing in here ends your session on any other device.</p>
      </form>
    </div>
  );
}
export default function Page() { return <Suspense><Login /></Suspense>; }
