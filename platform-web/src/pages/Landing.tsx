import { Link } from "react-router-dom";

export default function Landing() {
  return (
    <div className="landing">
      <header className="landing-header">
        <span className="brand">
          <span className="brand-mark">✦</span> LeadOutreach
        </span>
        <nav>
          <Link to="/login">Log in</Link>
          <Link to="/signup" className="cta-small">
            Start Free
          </Link>
        </nav>
      </header>
      <main className="landing-hero">
        <h1>Your complete marketing operation, powered by AI.</h1>
        <p>
          Start from finding real customers — not another CRM to fill in yourself. LeadOutreach finds local
          businesses, scores them, reaches out, and hands you a pipeline you can actually work.
        </p>
        <div className="landing-cta">
          <Link to="/signup" className="cta">
            Start Free
          </Link>
        </div>
      </main>
    </div>
  );
}
