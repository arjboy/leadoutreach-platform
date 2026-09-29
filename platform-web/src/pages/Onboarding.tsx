import { useEffect, useState, type FormEvent } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { api, ApiError, GOALS, type OnboardingProfile } from "../api";
import { useAuth } from "../AuthContext";
import { homePath } from "../routing";

const STEPS = ["Your business", "Where & what", "Your goals"] as const;

export default function Onboarding() {
  const { user, workspace, loading, refresh } = useAuth();
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [form, setForm] = useState({ business_name: "", industry: "", location: "", offering: "" });
  const [goals, setGoals] = useState<string[]>([]);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const wsId = workspace?.id;

  // Resume where the user left off if they saved partial answers earlier.
  useEffect(() => {
    if (!wsId) return;
    let live = true; // ignore a stale response (StrictMode double-invoke, workspace change) so it can't clobber typing
    api
      .getOnboarding(wsId)
      .then((p: OnboardingProfile) => {
        if (!live) return;
        setForm({ business_name: p.business_name, industry: p.industry, location: p.location, offering: p.offering });
        setGoals(p.goals);
      })
      .catch(() => {})
      .finally(() => live && setReady(true));
    return () => {
      live = false;
    };
  }, [wsId]);

  if (loading) return <div className="loading-screen">Loading…</div>;
  if (!user) return <Navigate to="/login" replace />;
  if (!workspace) return <div className="loading-screen">No workspace found for this account.</div>;
  if (workspace.onboardingCompleted) return <Navigate to={homePath(user, workspace)} replace />;
  if (!ready) return <div className="loading-screen">Loading…</div>;

  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  const toggleGoal = (k: string) => setGoals(goals.includes(k) ? goals.filter((g) => g !== k) : [...goals, k]);

  const save = async (complete: boolean) => {
    setBusy(true);
    setError(null);
    try {
      await api.saveOnboarding(workspace.id, { ...form, goals, complete });
      if (complete) {
        await refresh();
        // Re-evaluated from fresh server state: subscribed -> app, otherwise -> pricing.
        const me = await api.me();
        navigate(homePath(me.user, me.workspaces[0] ?? null), { replace: true });
      }
      return true;
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Try again.");
      return false;
    } finally {
      setBusy(false);
    }
  };

  const next = async (e: FormEvent) => {
    e.preventDefault();
    if (step < STEPS.length - 1) {
      if (await save(false)) setStep(step + 1);
    } else {
      await save(true);
    }
  };

  return (
    <div className="auth-page">
      <form className="auth-card onboarding-card" onSubmit={next}>
        <div className="onboarding-progress" aria-label={`Step ${step + 1} of ${STEPS.length}`}>
          {STEPS.map((s, i) => (
            <span key={s} className={`onboarding-dot${i <= step ? " on" : ""}`} />
          ))}
        </div>
        <p className="faint small">
          Step {step + 1} of {STEPS.length}
        </p>

        {step === 0 && (
          <>
            <h1>Tell us about your business</h1>
            <p className="muted">This tailors LeadOutreach to you. You can change it later in Settings.</p>
            <label>
              Business name
              <input required autoFocus value={form.business_name} onChange={set("business_name")} maxLength={160} />
            </label>
            <label>
              Industry
              <input value={form.industry} onChange={set("industry")} maxLength={120} placeholder="e.g. Dental clinics, Restaurants, SaaS" />
            </label>
          </>
        )}
        {step === 1 && (
          <>
            <h1>Where and what</h1>
            <label>
              Location
              <input value={form.location} onChange={set("location")} maxLength={160} placeholder="City, region or 'Online'" />
            </label>
            <label>
              What do you sell or offer?
              <textarea rows={4} value={form.offering} onChange={set("offering")} maxLength={1000} />
            </label>
          </>
        )}
        {step === 2 && (
          <>
            <h1>What are you trying to achieve?</h1>
            <p className="muted">Pick everything that applies.</p>
            <div className="goal-grid">
              {GOALS.map((g) => (
                <button
                  type="button"
                  key={g.key}
                  className={`goal-chip${goals.includes(g.key) ? " on" : ""}`}
                  aria-pressed={goals.includes(g.key)}
                  onClick={() => toggleGoal(g.key)}
                >
                  {g.label}
                </button>
              ))}
            </div>
          </>
        )}

        {error && <p className="error">{error}</p>}
        <div className="onboarding-actions">
          {step > 0 && (
            <button type="button" className="ghost" onClick={() => setStep(step - 1)} disabled={busy}>
              Back
            </button>
          )}
          <button type="submit" disabled={busy || (step === 2 && goals.length === 0)}>
            {busy ? "Saving…" : step === STEPS.length - 1 ? "Finish" : "Continue"}
          </button>
        </div>
      </form>
    </div>
  );
}
