import { Link } from "react-router-dom";

export default function Landing() {
  return (
    <div className="landing">
      <header className="landing-header">
        <span className="brand">LeadOutreach</span>
        <nav>
          <Link to="/login">Log in</Link>
          <Link to="/signup" className="cta-small">
            Start Free
          </Link>
        </nav>
      </header>
      <main className="landing-hero">
        <h1>Your complete marketing operation, powered by AI.</h1>
        <p className="muted">
          Find leads, manage customers, create campaigns, publish everywhere, run ads, and understand your
          marketing — from one platform.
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
