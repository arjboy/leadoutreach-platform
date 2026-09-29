import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { authApi } from "../api";
import { errText } from "../PageBits";

export function ForgotPassword() {
  const [email, setEmail] = useState("");
  const [done, setDone] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    try { await authApi.forgot(email); setDone(true); } catch (x) { setErr(errText(x)); }
  };
  return (
    <div className="auth-page">
      <form className="auth-card" onSubmit={submit}>
        <h1>Reset your password</h1>
        {done ? <p className="muted">If an account exists for that email, a reset link has been requested. (If no email provider is configured on the server yet, no email can be delivered.)</p> : (
          <>
            <label>Email<input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
            {err && <p className="error">{err}</p>}
            <button type="submit">Send reset link</button>
          </>
        )}
        <p className="muted small"><Link to="/login">Back to log in</Link></p>
      </form>
    </div>
  );
}

export function ResetPassword() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [pw, setPw] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const navigate = useNavigate();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    try { await authApi.reset(token, pw); navigate("/login"); } catch (x) { setErr(errText(x)); }
  };
  return (
    <div className="auth-page">
      <form className="auth-card" onSubmit={submit}>
        <h1>Choose a new password</h1>
        {!token && <p className="error">This link is missing its token.</p>}
        <label>New password<input type="password" required minLength={8} value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="new-password" /></label>
        {err && <p className="error">{err}</p>}
        <button type="submit" disabled={!token}>Set password</button>
      </form>
    </div>
  );
}

export function VerifyEmail() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [state, setState] = useState<"working" | "ok" | "bad">("working");
  useEffect(() => {
    if (!token) { setState("bad"); return; }
    authApi.verifyConfirm(token).then(() => setState("ok")).catch(() => setState("bad"));
  }, [token]);
  return (
    <div className="auth-page">
      <div className="auth-card">
        <h1>Email verification</h1>
        <p className="muted">{state === "working" ? "Verifying…" : state === "ok" ? "Your email is verified." : "This link is invalid or has expired."}</p>
        <p className="muted small"><Link to="/dashboard">Continue</Link></p>
      </div>
    </div>
  );
}
