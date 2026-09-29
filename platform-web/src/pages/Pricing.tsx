import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, wsApi, type PublicPlan, type Rec } from "../api";
import { errText } from "../PageBits";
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
  const { user, workspace, isAdmin, logout, refresh } = useAuth();
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [plans, setPlans] = useState<PublicPlan[] | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    api.plans().then((r) => setPlans(r.plans)).catch(() => setError(true));
  }, []);

  const subscribe = async (plan: PublicPlan) => {
    if (!workspace) return;
    setBusy(true);
    setStatus(null);
    try {
      const co = await wsApi.post<Rec>(workspace.id, "billing/checkout", { plan_id: plan.id });
      await loadRazorpay();
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const Rzp = (window as any).Razorpay;
      const rz = new Rzp({
        key: co.key_id,
        subscription_id: co.subscription_id,
        name: "LeadOutreach",
        description: plan.name,
        handler: async (resp: Rec) => {
          try {
            await wsApi.post(workspace.id, "billing/confirm", { payment_id: resp.razorpay_payment_id, subscription_id: resp.razorpay_subscription_id, signature: resp.razorpay_signature });
            setStatus("Payment received. Activating your plan…");
            // Activation only happens via Razorpay's server-to-server webhook; poll until it lands.
            for (let i = 0; i < 20; i++) {
              await new Promise((r) => setTimeout(r, 2000));
              await refresh();
              const me = await api.me();
              if (me.workspaces[0]?.subscribed) { window.location.href = "/dashboard"; return; }
            }
            setStatus("Payment received, but activation is taking longer than usual. It will apply automatically — refresh in a minute.");
          } catch (e) { setStatus(errText(e)); }
        },
        modal: { ondismiss: () => setBusy(false) },
      });
      rz.open();
    } catch (e) {
      setStatus(errText(e));
      setBusy(false);
    }
  };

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
            Your workspace doesn't have an active plan yet. Pick a plan below to unlock the app. If a plan shows checkout
            as unavailable, online payment isn't enabled for it yet — an admin can assign it to your workspace.
          </p>
        )}
        {status && <p className="pricing-notice">{status}</p>}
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
                  p.checkout_ready ? (
                    <button className="plan-cta" disabled={busy} onClick={() => subscribe(p)}>{busy ? "Working…" : "Subscribe"}</button>
                  ) : (
                    <button className="plan-cta" disabled title="Not available for online checkout yet">Checkout not available yet</button>
                  )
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

function loadRazorpay(): Promise<void> {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  if ((window as any).Razorpay) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const el = document.createElement("script");
    el.src = "https://checkout.razorpay.com/v1/checkout.js";
    el.onload = () => resolve();
    el.onerror = () => reject(new Error("Couldn't load the payment window"));
    document.body.appendChild(el);
  });
}
