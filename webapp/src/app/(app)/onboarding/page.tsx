"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { useApp } from "@/components/session";
import { useToast } from "@/components/ui";

const COUNTRIES: [string, string][] = [["91", "India (+91)"], ["1", "US / Canada (+1)"], ["44", "United Kingdom (+44)"], ["61", "Australia (+61)"], ["971", "UAE (+971)"], ["65", "Singapore (+65)"], ["49", "Germany (+49)"], ["33", "France (+33)"], ["27", "South Africa (+27)"], ["55", "Brazil (+55)"], ["62", "Indonesia (+62)"], ["92", "Pakistan (+92)"], ["880", "Bangladesh (+880)"], ["234", "Nigeria (+234)"], ["254", "Kenya (+254)"]];

/** Port of the desktop first-run wizard: name + signature, default phone country code, theme. */
export default function Onboarding() {
  const { profile, saveProfile, session } = useApp();
  const router = useRouter();
  const toast = useToast();
  const [step, setStep] = useState(0);
  const [name, setName] = useState(profile.display_name);
  const [sig, setSig] = useState(profile.signature);
  const [cc, setCc] = useState(profile.country_code);
  const [theme, setTheme] = useState(profile.theme);
  const [busy, setBusy] = useState(false);

  async function finish() {
    setBusy(true);
    try { await saveProfile({ display_name: name.trim(), signature: sig.trim(), country_code: cc, theme, onboarded: true }); router.replace("/dashboard"); }
    catch (e) { toast(e instanceof Error ? e.message : "Could not save", "err"); setBusy(false); }
  }

  return (
    <div className="auth">
      <div className="card" style={{ width: "min(520px,100%)" }}>
        <div className="steps" aria-label={`Step ${step + 1} of 3`}>{[0, 1, 2].map((i) => <i key={i} className={i <= step ? "on" : ""} />)}</div>
        <div className="caption">Step {step + 1} of 3</div>
        {step === 0 && <>
          <div><h1>Welcome to LeadOutreach</h1><p className="muted" style={{ margin: "6px 0 0" }}>Signed in as {session.user.email}. This tailors messages to you. You can change it later in Settings.</p></div>
          <label className="field">Your name<input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Priya Sharma" autoFocus /></label>
          <label className="field">Message signature<textarea value={sig} onChange={(e) => setSig(e.target.value)} placeholder={"Priya Sharma\nBrightSite Studio · +91 98xxx xxxxx"} /></label>
          <p className="faint small" style={{ margin: 0 }}>Used by the {"{my_name}"} and {"{my_signature}"} merge tags.</p>
        </>}
        {step === 1 && <>
          <div><h1>Default phone country</h1><p className="muted" style={{ margin: "6px 0 0" }}>Numbers without a country code (like 089828 40562) are completed with this one.</p></div>
          <label className="field">Country code<select value={cc} onChange={(e) => setCc(e.target.value)}>{COUNTRIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        </>}
        {step === 2 && <>
          <div><h1>Pick a theme</h1><p className="muted" style={{ margin: "6px 0 0" }}>Dark, light, or follow your system.</p></div>
          <div className="row">{["system", "dark", "light"].map((m) => <button key={m} className={`btn ${theme === m ? "primary" : ""}`} onClick={() => { setTheme(m); import("@/components/session").then((x) => x.applyTheme(m)); }}>{m[0].toUpperCase() + m.slice(1)}</button>)}</div>
        </>}
        <div className="row" style={{ justifyContent: "space-between" }}>
          <button className="btn ghost" disabled={step === 0} onClick={() => setStep(step - 1)}>Back</button>
          {step < 2 ? <button className="btn primary" disabled={step === 0 && !name.trim()} onClick={() => setStep(step + 1)}>Continue</button>
            : <button className="btn primary" disabled={busy} onClick={finish}>{busy ? "Saving…" : "Finish setup"}</button>}
        </div>
      </div>
    </div>
  );
}
