import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type PublicPlan } from "../api";
import { useAuth } from "../AuthContext";

function periodLabel(p: PublicPlan["billing_period"]): string {
  return p === "month" ? "per month" : p === "year" ? "per year" : p === "lifetime" ? "one-time" : "";
}
function limitLabel(l: PublicPlan["limits"][number]): string {
  const per = l.reset_period === "never" ? "" : ` / ${l.reset_period}`;
  if (l.limit_value === null) return `${l.title}: unlimited`;
  if (l.limit_value === 0) return `${l.title}: not included`;
  return `${l.title}: ${l.limit_value.toLocaleString()}${l.unit ? ` ${l.unit}` : ""}${per}`;
}

export default function Pricing() {
  const { user, workspace, isAdmin, logout } = useAuth();
  const [plans, setPlans] = useState<PublicPlan[] | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    api.plans().then((r) => setPlans(r.plans)).catch(() => setError(true));
  }, []);

  const needsPlan = !!user && !!workspace && !workspace.subscribed && !isAdmin;

  return (
    <div className="landing">
      <header className="landing-header">
        <Link to="/" className="brand">
          <span className="brand-mark">✦</span> LeadOutreach
        </Link>
        <nav>
          {user ? (
            <>
              {(workspace?.subscribed || isAdmin) && <Link to="/dashboard">Open app</Link>}
              <a href="#logout" onClick={(e) => { e.preventDefault(); logout(); }}>Log out</a>
            </>
          ) : (
            <>
              <Link to="/login">Log in</Link>
              <Link to="/signup" className="cta-small">Start free</Link>
            </>
          )}
        </nav>
      </header>
      <main className="pricing">
        <h1>Pricing</h1>
        {needsPlan && (
          <p className="pricing-notice">
            Your workspace doesn't have an active plan yet, so the app is locked. Online checkout isn't enabled yet —
            once a plan is assigned to your workspace, you'll get straight into the app.
          </p>
        )}
        {error && <p className="error">Couldn't load plans. Please refresh.</p>}
        {!plans && !error && <p className="muted">Loading plans…</p>}
        {plans && plans.length === 0 && (
          <div className="empty-state">
            <h3>Plans haven't been published yet</h3>
            <p className="muted">Pricing will appear here as soon as it's configured.</p>
          </div>
        )}
        {plans && plans.length > 0 && (
          <div className="plan-grid">
            {plans.map((p) => (
              <article className="plan-card" key={p.id}>
                <h2>{p.name}</h2>
                <div className="plan-price">
                  {p.price_display ? (
                    <>
                      <span className="num">{p.price_display}</span>
                      {periodLabel(p.billing_period) && <span className="faint small"> {periodLabel(p.billing_period)}</span>}
                    </>
                  ) : (
                    <span>Contact us</span>
                  )}
                </div>
                {p.description && <p className="muted">{p.description}</p>}
                {p.trial_days > 0 && <p className="faint small">{p.trial_days}-day trial</p>}
                <ul className="plan-list">
                  {p.features.map((f) => (
                    <li key={f.key} title={f.description || undefined}>{f.title}</li>
                  ))}
                  {p.limits.map((l) => (
                    <li key={l.key}>{limitLabel(l)}</li>
                  ))}
                </ul>
                {!user ? (
                  <Link to="/signup" className="cta plan-cta">Get started</Link>
                ) : needsPlan ? (
                  <button className="plan-cta" disabled title="Checkout isn't enabled yet">Checkout not available yet</button>
                ) : (
                  <Link to="/dashboard" className="cta plan-cta">Open app</Link>
                )}
              </article>
            ))}
          </div>
        )}
      </main>
    </div>
  );
}
