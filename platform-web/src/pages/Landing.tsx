import { Link } from "react-router-dom";

const FEATURES = [
  {
    icon: "⌕",
    title: "Lead discovery",
    body: "Find local businesses by category and location, scored on review volume, rating and website quality.",
    big: true,
  },
  { icon: "◎", title: "CRM", body: "A real pipeline for every lead — stages, tasks, notes, deal value." },
  { icon: "↗", title: "Outreach", body: "Email and WhatsApp sequences that follow up so you don't have to." },
  { icon: "✦", title: "AI assistant", body: "Describe what you want done in plain language. It plans, you approve." },
  { icon: "✎", title: "Content studio", body: "On-brand copy and captions generated from your own business profile." },
  { icon: "◫", title: "Analytics", body: "Real numbers only — spend, leads, conversions, revenue. Never estimated." },
];

const STEPS = [
  { n: "01", title: "Find", body: "Search local businesses by category and city." },
  { n: "02", title: "Score", body: "AI ranks them by how likely they are to convert." },
  { n: "03", title: "Reach", body: "Email and WhatsApp sequences start the conversation." },
  { n: "04", title: "Grow", body: "Track the pipeline from first contact to revenue." },
];

export default function Landing() {
  return (
    <div className="landing">
      <header className="landing-header">
        <span className="brand">
          <span className="brand-mark">✦</span> LeadOutreach
        </span>
        <nav>
          <a href="#features">Features</a>
          <Link to="/pricing">Pricing</Link>
          <Link to="/login">Log in</Link>
          <Link to="/signup" className="cta-small">
            Start free
          </Link>
        </nav>
      </header>

      <main>
        <section className="landing-hero">
          <span className="pill">For local-business marketing teams</span>
          <h1>Your complete marketing operation, powered by AI.</h1>
          <p>
            Start from finding real customers — not another CRM to fill in yourself. LeadOutreach finds local
            businesses, scores them, reaches out, and hands you a pipeline you can actually work.
          </p>
          <div className="landing-cta">
            <Link to="/signup" className="cta">
              Start free
            </Link>
            <a href="#how" className="cta-ghost">
              See how it works
            </a>
          </div>
        </section>

        <section id="features" className="bento">
          {FEATURES.map((f) => (
            <div key={f.title} className={`bento-card${f.big ? " bento-card-lg" : ""}`}>
              <span className="bento-icon">{f.icon}</span>
              <h3>{f.title}</h3>
              <p>{f.body}</p>
            </div>
          ))}
        </section>

        <section id="how" className="steps">
          <h2>From nothing to a working pipeline</h2>
          <div className="steps-row">
            {STEPS.map((s) => (
              <div key={s.n} className="step">
                <span className="step-n">{s.n}</span>
                <h3>{s.title}</h3>
                <p>{s.body}</p>
              </div>
            ))}
          </div>
        </section>

        <section className="final-cta">
          <h2>Find your next customer before lunch.</h2>
          <Link to="/signup" className="cta">
            Start free
          </Link>
        </section>
      </main>

      <footer className="landing-footer">
        <span className="brand">
          <span className="brand-mark">✦</span> LeadOutreach
        </span>
        <nav>
          <Link to="/pricing">Pricing</Link>
          <a href="https://leadgen-license.leadgen-license-worker.workers.dev/privacy">Privacy</a>
          <a href="https://leadgen-license.leadgen-license-worker.workers.dev/terms">Terms</a>
          <Link to="/login">Log in</Link>
        </nav>
      </footer>
    </div>
  );
}
