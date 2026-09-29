import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, type PublicPlan } from "../api";
import "./landing.css";

const Soon = ({ children = "Soon" }: { children?: string }) => <span className="lp-tag soon">{children}</span>;
const Live = ({ children = "Available" }: { children?: string }) => <span className="lp-tag live">{children}</span>;
const Sample = ({ children = "Illustrative preview · sample data" }: { children?: string }) => <span className="lp-sample">{children}</span>;

/** The real dashboard (screenshot of our own app, populated with a sample "John Doe" workspace) that floats and
 * tilts toward the cursor. Pointer-driven only; honours prefers-reduced-motion and skips touch devices. */
function TiltFrame() {
  const wrap = useRef<HTMLDivElement>(null);
  const card = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = wrap.current;
    const c = card.current;
    if (!el || !c) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches || window.matchMedia("(pointer: coarse)").matches) return;
    let tx = 0, ty = 0, x = 0, y = 0, raf = 0, active = true;
    const move = (e: PointerEvent) => {
      // -1..1 across the whole viewport, so the tilt follows the cursor anywhere on the page
      tx = (e.clientX / window.innerWidth - 0.5) * 2;
      ty = (e.clientY / window.innerHeight - 0.5) * 2;
      if (!raf) raf = requestAnimationFrame(tick);
    };
    const leave = () => { tx = 0; ty = 0; if (!raf) raf = requestAnimationFrame(tick); };
    const tick = () => {
      x += (tx - x) * 0.08;
      y += (ty - y) * 0.08;
      c.style.transform = `perspective(1400px) rotateY(${x * 9}deg) rotateX(${-y * 6 + 4}deg) translate3d(${x * -10}px, ${y * -6}px, 0)`;
      el.style.setProperty("--gx", `${50 + x * 25}%`);
      el.style.setProperty("--gy", `${50 + y * 25}%`);
      // stop once settled; the next pointermove restarts the loop
      if (active && (Math.abs(tx - x) > 0.001 || Math.abs(ty - y) > 0.001)) raf = requestAnimationFrame(tick); else raf = 0;
    };
    window.addEventListener("pointermove", move);
    document.documentElement.addEventListener("pointerleave", leave);
    raf = requestAnimationFrame(tick);
    return () => { active = false; cancelAnimationFrame(raf); window.removeEventListener("pointermove", move); document.documentElement.removeEventListener("pointerleave", leave); };
  }, []);
  return (
    <div className="lp-tilt" ref={wrap}>
      <div className="lp-tilt-glow" aria-hidden />
      <div className="lp-tilt-card" ref={card}>
        <picture>
          <source media="(max-width: 700px)" srcSet="/app-preview-mobile.jpg" />
          <img src="/app-preview.jpg" width={2040} height={1290} alt="LeadOutreach dashboard for a sample workspace: 128 leads, 76 contacted, 41 replied or further, 5 won, with a 30-day leads chart and pipeline breakdown" />
        </picture>
      </div>
    </div>
  );
}

function periodLabel(p: PublicPlan["billing_period"]): string {
  return p === "month" ? "per month" : p === "year" ? "per year" : p === "lifetime" ? "one-time" : "";
}

export default function Landing() {
  const [scrolled, setScrolled] = useState(false);
  const [plans, setPlans] = useState<PublicPlan[] | null>(null);

  useEffect(() => {
    const on = () => setScrolled(window.scrollY > 8);
    on();
    window.addEventListener("scroll", on, { passive: true });
    return () => window.removeEventListener("scroll", on);
  }, []);
  useEffect(() => {
    api.plans().then((r) => setPlans(r.plans)).catch(() => setPlans([]));
  }, []);

  return (
    <div className="lp">
      {/* 01 NAV */}
      <header className={`lp-nav${scrolled ? " scrolled" : ""}`}>
        <Link to="/" className="lp-brand"><span className="lp-mark">✦</span> LeadOutreach</Link>
        <nav>
          <a href="#features">Features</a>
          <a href="#how">How it works</a>
          <a href="#pricing">Pricing</a>
        </nav>
        <div className="lp-nav-cta">
          <Link to="/login" className="lp-link">Log in</Link>
          <Link to="/signup" className="lp-btn sm">Get started →</Link>
        </div>
      </header>

      <main>
        {/* 02 HERO */}
        <section className="lp-hero">
          <span className="lp-badge">✦ The complete marketing workspace</span>
          <h1>Find customers.<br /><span className="grad">Reach them. Grow.</span></h1>
          <p className="lp-sub">
            Discover businesses, automate outreach, create campaigns and content, and track what works — all from one
            workspace.
          </p>
          <div className="lp-cta-row">
            <Link to="/signup" className="lp-btn">Get started →</Link>
            <a href="#how" className="lp-btn ghost">See how it works</a>
          </div>

          <TiltFrame />
          <Sample>Real screenshot of the app · sample workspace &amp; sample data</Sample>
        </section>

        {/* 03 ONE WORKSPACE */}
        <section id="features" className="lp-section">
          <h2>Everything you need to turn attention into customers.</h2>
          <p className="lp-lead">One platform for prospecting, outreach, campaigns and marketing automation.</p>
          <div className="lp-cards">
            <article className="lp-card">
              <div className="lp-card-k">FIND</div>
              <h3>Find your next customers</h3>
              <p>Build a lead list by location, category and keywords, and keep every prospect in one CRM.</p>
              <ul>
                <li>Add leads manually or import a CSV <Live /></li>
                <li>Google Business discovery in the desktop app <Live>Desktop</Live></li>
                <li>Discovery inside the web workspace <Soon /></li>
              </ul>
            </article>
            <article className="lp-card">
              <div className="lp-card-k">REACH</div>
              <h3>Reach them automatically</h3>
              <p>Build follow-up sequences that run on their own and stop the moment a lead engages.</p>
              <ul>
                <li>Email sequences with delays &amp; personalization <Live /></li>
                <li>WhatsApp outreach <Soon /></li>
                <li>Full send log per lead <Live /></li>
              </ul>
            </article>
            <article className="lp-card">
              <div className="lp-card-k">MARKET</div>
              <h3>Create and plan campaigns</h3>
              <p>Write on-brand copy with your own AI key and keep content, ads and social posts organised.</p>
              <ul>
                <li>AI copy &amp; content library <Live /></li>
                <li>Social &amp; ad drafts, planning <Live>Drafts</Live></li>
                <li>Direct publishing to networks <Soon /></li>
              </ul>
            </article>
            <article className="lp-card">
              <div className="lp-card-k">GROW</div>
              <h3>Know what actually works</h3>
              <p>Every number comes from your own data — nothing estimated.</p>
              <ul>
                <li>Pipeline, leads over time, outcomes <Live /></li>
                <li>Attribution by outreach sequence <Live /></li>
                <li>Ad spend &amp; ROAS <Soon /></li>
              </ul>
            </article>
          </div>
        </section>

        {/* 04 AI ASSISTANT */}
        <section className="lp-section">
          <h2>Tell LeadOutreach what you want.</h2>
          <p className="lp-lead">Your marketing assistant turns plain language into drafts, plans and workflows.</p>
          <div className="lp-window chat">
            <div className="lp-window-bar"><span className="lp-ai">✦ LeadOutreach AI</span></div>
            <div className="lp-msg you"><b>You</b>Write a 3-step email sequence for restaurants in Indore that don’t have a website. Friendly, short.</div>
            <div className="lp-msg ai">
              <b>AI</b>
              Here’s a draft:
              <div className="lp-draft">
                <div><span className="lp-dim">Day 0</span> — “Quick idea for {"{{company}}"}”</div>
                <div><span className="lp-dim">Day 3</span> — “Did you see my note?”</div>
                <div><span className="lp-dim">Day 7</span> — “Last one from me”</div>
              </div>
              <div className="lp-actions"><span className="lp-chip solid">Review draft</span><span className="lp-chip">Regenerate</span></div>
            </div>
          </div>
          <div className="lp-chips">
            {["Write outreach copy", "Create an ad draft", "Plan a campaign", "Draft a social post", "Build a workflow"].map((c) => <span key={c} className="lp-chip">{c}</span>)}
          </div>
          <p className="lp-foot"><Sample /> Today the assistant advises and drafts using your own AI key; it doesn’t take actions inside your account on its own.</p>
        </section>

        {/* 05 LEAD → CUSTOMER */}
        <section id="how" className="lp-section">
          <h2>From first search to closed deal.</h2>
          <div className="lp-steps-row">
            {[
              ["01", "FIND", "Build a list of businesses and potential customers.", null],
              ["02", "SCORE", "Prioritise the opportunities most worth pursuing.", "Soon"],
              ["03", "REACH", "Automate personalised email follow-ups.", null],
              ["04", "CONVERT", "Work the CRM pipeline and track the result.", null],
            ].map(([n, t, b, tag], i) => (
              <div className="lp-step" key={n as string}>
                <div className="lp-step-n">{n}</div>
                <div className="lp-step-t">{t} {tag && <Soon>{tag as string}</Soon>}</div>
                <p>{b}</p>
                {i < 3 && <span className="lp-arrow">→</span>}
              </div>
            ))}
          </div>
          <p className="lp-lead" style={{ marginTop: 40 }}>Your marketing doesn’t stop there.</p>
          <div className="lp-flow">
            {["Content", "Ads", "Social", "Analytics"].map((x, i) => (<span key={x}><span className="lp-chip">{x}</span>{i < 3 && <span className="lp-arrow"> → </span>}</span>))}
          </div>
        </section>

        {/* 06 WORKFLOWS */}
        <section className="lp-section">
          <h2>Build marketing workflows visually.</h2>
          <p className="lp-lead">Connect your leads and outreach into automated workflows — or let AI draft them for you.</p>
          <div className="lp-window canvas">
            <svg viewBox="0 0 640 420" role="img" aria-label="Example workflow: new lead, condition, email sequence, task">
              <defs><marker id="ah" markerWidth="8" markerHeight="8" refX="6" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#5b6478" /></marker></defs>
              {[["M320,58 L320,104"], ["M320,158 C320,190 200,190 200,222"], ["M320,158 C320,190 440,190 440,222"], ["M200,268 L200,312"]].map((d, i) => (
                <path key={i} d={d[0]} stroke="#5b6478" strokeWidth="1.5" fill="none" markerEnd="url(#ah)" />
              ))}
              <g className="n"><rect x="240" y="14" width="160" height="44" rx="10" /><text x="320" y="41" textAnchor="middle">Trigger · New lead</text></g>
              <g className="n cond"><rect x="230" y="104" width="180" height="54" rx="10" /><text x="320" y="128" textAnchor="middle">Condition</text><text x="320" y="146" textAnchor="middle" className="s">city is Bhopal?</text></g>
              <text x="240" y="196" className="s">yes</text><text x="392" y="196" className="s">no</text>
              <g className="n"><rect x="110" y="222" width="180" height="46" rx="10" /><text x="200" y="250" textAnchor="middle">Enroll in email sequence</text></g>
              <g className="n"><rect x="350" y="222" width="180" height="46" rx="10" /><text x="440" y="250" textAnchor="middle">Add note</text></g>
              <g className="n"><rect x="110" y="312" width="180" height="46" rx="10" /><text x="200" y="340" textAnchor="middle">Create task · “Call lead”</text></g>
            </svg>
          </div>
          <div className="lp-center"><Link to="/signup" className="lp-btn ghost">Build with AI →</Link></div>
          <p className="lp-foot"><Sample /> Workflow nodes today: trigger, condition, create task, set pipeline, add note, enroll in sequence, AI note.</p>
        </section>

        {/* 07 CONTENT + ADS */}
        <section className="lp-section">
          <h2>Create once. Plan everywhere.</h2>
          <div className="lp-split">
            <div className="lp-window form">
              <div className="lp-window-bar"><span className="lp-dim">New campaign</span></div>
              <label>Campaign goal<div className="lp-field">Generate leads ▾</div></label>
              <label>Creative<div className="lp-field">Link an image or video</div></label>
              <label>AI copy<div className="lp-field tall">“Grow your restaurant’s online presence with…”</div></label>
              <div className="lp-checks"><span>☑ Instagram</span><span>☑ Facebook</span><span>☑ LinkedIn</span><span>☑ Google</span></div>
            </div>
            <div className="lp-platforms">
              <h3>Connect your marketing channels</h3>
              {[["Instagram", "Meta"], ["Facebook", "Meta"], ["Google Ads", "Google"], ["LinkedIn", "LinkedIn"]].map(([n, g]) => (
                <div className="lp-plat" key={n}><span><b>{n}</b> <span className="lp-dim">{g}</span></span><span><Live>Drafts &amp; planning</Live> <Soon>Publishing soon</Soon></span></div>
              ))}
              <p className="lp-dim small">Publishing requires each network’s developer approval; we’ll flag each channel here as it goes live.</p>
            </div>
          </div>
          <p className="lp-foot"><Sample /></p>
        </section>

        {/* 08 ANALYTICS */}
        <section className="lp-section">
          <h2>See what is actually driving growth.</h2>
          <p className="lp-lead">One view across your leads, outreach and results.</p>
          <div className="lp-window dash">
            <div className="lp-tiles">
              {[["Leads", "1,284"], ["Engaged", "327"], ["Won", "48"], ["Won deal value", "4.82 L"]].map(([k, v]) => (<div key={k} className="lp-tile"><div className="v">{v}</div><div className="k">{k}</div></div>))}
            </div>
            <svg viewBox="0 0 600 120" className="lp-chart" aria-hidden><path d="M0,100 C60,90 90,40 150,50 S250,90 310,60 S420,10 470,30 S560,70 600,40" fill="none" stroke="url(#g)" strokeWidth="2.5" /><defs><linearGradient id="g" x1="0" x2="1"><stop offset="0" stopColor="#7c6cff" /><stop offset="1" stopColor="#e8a33d" /></linearGradient></defs></svg>
            <table>
              <thead><tr><th>Sequence</th><th>Enrolled</th><th>Engaged</th><th>Won</th></tr></thead>
              <tbody>
                <tr><td>Intro — dentists</td><td>428</td><td>112</td><td>21</td></tr>
                <tr><td>Follow-up — restaurants</td><td>316</td><td>87</td><td>14</td></tr>
                <tr><td>Reactivation</td><td>287</td><td>61</td><td>9</td></tr>
              </tbody>
            </table>
          </div>
          <p className="lp-foot"><Sample /> Your workspace shows only your own real numbers.</p>
        </section>

        {/* 09 WHY */}
        <section className="lp-section">
          <div className="lp-why">
            <div>
              <h2 style={{ textAlign: "left" }}>Stop stitching your marketing together.</h2>
              <p className="lp-lead" style={{ textAlign: "left", margin: "12px 0 0" }}>One workspace instead of a pile of disconnected tools.</p>
            </div>
            <ul className="lp-checklist">
              {[["Lead management & CRM", 1], ["Email outreach", 1], ["Content & AI copy", 1], ["Visual automation", 1], ["Analytics & attribution", 1], ["AI assistant", 1], ["Lead discovery on the web", 0], ["Social publishing", 0], ["Ad launching", 0]].map(([t, on]) => (
                <li key={t as string}><span>{t}</span>{on ? <span className="ok">✓</span> : <Soon />}</li>
              ))}
            </ul>
          </div>
        </section>

        {/* 10 PRICING */}
        <section id="pricing" className="lp-section">
          <h2>Start simple. Scale when you need to.</h2>
          {plans === null && <p className="lp-lead">Loading plans…</p>}
          {plans && plans.length === 0 && <p className="lp-lead">Plans will appear here as soon as they’re published.</p>}
          {plans && plans.length > 0 && (
            <div className="lp-plans">
              {plans.map((p) => (
                <article className="lp-plan" key={p.id}>
                  <h3>{p.name}</h3>
                  {p.description && <p className="lp-dim">{p.description}</p>}
                  <div className="lp-price">{p.price_display ?? "Contact us"} {p.price_display && <span className="lp-dim small">{periodLabel(p.billing_period)}</span>}</div>
                  {p.trial_days > 0 && <p className="lp-dim small">{p.trial_days}-day trial</p>}
                  <ul>
                    {p.features.map((f) => <li key={f.key}>✓ {f.title}</li>)}
                    {p.limits.map((l) => <li key={l.key}>✓ {l.title}: {l.limit_value === null ? "unlimited" : l.limit_value === 0 ? "not included" : `${l.limit_value.toLocaleString()}${l.unit ? " " + l.unit : ""}${l.reset_period === "never" ? "" : " / " + l.reset_period}`}</li>)}
                  </ul>
                  <Link to="/signup" className="lp-btn">Get started</Link>
                </article>
              ))}
            </div>
          )}
        </section>

        {/* 11 FINAL CTA */}
        <section className="lp-final">
          <h2>Your next customer is out there.</h2>
          <p className="lp-lead">Find them. Reach them. Convert them.</p>
          <Link to="/signup" className="lp-btn">Get started →</Link>
        </section>
      </main>

      {/* 12 FOOTER */}
      <footer className="lp-footer">
        <div className="lp-foot-cols">
          <div><b>Product</b><a href="#features">Features</a><a href="#pricing">Pricing</a><a href="#how">How it works</a></div>
          <div><b>Company</b><a href="https://leadgen-license.leadgen-license-worker.workers.dev/privacy">Privacy</a><a href="https://leadgen-license.leadgen-license-worker.workers.dev/terms">Terms</a></div>
        </div>
        <div className="lp-copy">© 2026 LeadOutreach</div>
      </footer>
    </div>
  );
}
