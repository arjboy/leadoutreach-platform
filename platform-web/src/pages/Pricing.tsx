import { Link } from "react-router-dom";

export default function Pricing() {
  return (
    <div className="landing">
      <header className="landing-header">
        <span className="brand">
          <span className="brand-mark">✦</span> LeadOutreach
        </span>
        <nav>
          <Link to="/login">Log in</Link>
          <Link to="/signup" className="cta-small">
            Start free
          </Link>
        </nav>
      </header>
      <main className="landing-hero">
        <h1>Pricing</h1>
        <p>Real plans and prices are coming next — this page is being built now.</p>
        <div className="landing-cta">
          <Link to="/signup" className="cta">
            Start free
          </Link>
        </div>
      </main>
    </div>
  );
}
