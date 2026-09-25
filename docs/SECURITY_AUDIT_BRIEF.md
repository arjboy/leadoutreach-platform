# Security audit brief (owner-supplied, adapted to LeadGen)

Act as senior application-security engineer + pentester + code reviewer. Workflow: **Find -> Prove -> Fix -> Test -> Re-audit -> Report.** Passing tests is not proof of security. Never claim "no vulnerabilities exist" — say "none identified within the tested scope" and label every item Verified / Fixed / Not tested / Partially tested / Requires manual verification / UNVERIFIED.

## Rules
Stay inside this project. No attacks on external sites/services. NO real WhatsApp/email/SMS sends and no real payments during tests (use fakes: `tests/fake_bridge.py`, local aiosmtpd). Never print, commit or transmit secrets (report type/file/line/severity/action only; recommend rotation if real). Test on throwaway copies of data, never the owner's real data or live Cloudflare account. Do not weaken security to make tests pass; preserve functionality. Back up before destructive DB ops. If something catastrophic turns up, stop and report before continuing.

## Scope (this is a desktop app + one internet-facing server)
Components: (1) `leadgen/` desktop app (PySide6, SQLite, scraper, WhatsApp Node sidecar `leadgen/wa_engine/`, email OAuth/SMTP, licensing client `leadgen/licensing/`, outreach runner/scheduler, importer/exporter); (2) `license-worker/` Cloudflare Worker + D1 + admin dashboard SPA; (3) `licensing_reference/` (test double only); (4) build/packaging (`build/`), dependencies (pip + npm), git history.
Web-app sections that do not apply to the desktop app (RLS, multi-tenant, CORS, CSRF, cookies) must be marked N/A with a one-line reason; apply them fully to `license-worker/`.

## Must cover
0. Discovery first (no code changes): architecture map, trust boundaries, sensitive-data inventory (leads PII, message text, phone numbers, OAuth/SMTP secrets, WhatsApp auth state, license tokens/keys, admin token, signing key), every network call, every place untrusted input enters (scraped Google Maps names/notes/URLs, CSV/XLSX imports, WhatsApp inbox text, API bodies). Present findings by severity, then fix.
1. Secrets: scan working tree AND git history (never print values), `.env`, build outputs, logs, `dist/`, screenshots, docs, npm/pip files.
2. Injection: SQL (all `repo.py`/raw SQL, sort/filter whitelists, LIKE escaping), command injection (subprocess, PowerShell/CIM, Node spawn, installer scripts), path traversal (imports/exports/data dirs/zip extraction/payload archive), unsafe deserialization, prototype pollution (Node).
3. Untrusted content rendering: Qt rich-text/HTML injection from scraped lead names/notes/tags/templates (QLabel auto-detects rich text); template merge injection; admin-dashboard XSS (license notes, customer names, announcements) and CSP.
4. CSV/XLSX: formula injection on import AND export (`= + - @`, tab/CR prefixes), size/row limits, encoding, zip-bomb/xlsx parser resource exhaustion.
5. SSRF: website enrichment fetches scraped URLs — block localhost/private/link-local/metadata IPs, DNS rebinding, redirects, non-http schemes, size/time limits; also any other URL-taking feature.
6. WhatsApp sidecar: bind 127.0.0.1 only, bearer token strength/handling/compare, other local processes/users, log redaction (no message bodies, phones only last 4), auth-state file permissions, orphan processes, engine payload unlocking.
7. Email: OAuth token storage (keyring), SMTP password handling, header injection (CRLF in subject/to/from), unsubscribe handling, log leakage.
8. Licensing: token verification (algorithm/signature/expiry/machine binding), clock rollback, offline grace, fingerprint privacy, DPAPI store, integrity manifest, patchability, replay; document what is and is not stopped. Server (`license-worker`): authn/authz on every route, admin token handling and constant-time compare, key enumeration, rate limiting and its bypasses, input validation, error leakage, security headers (CSP, HSTS, nosniff, referrer, frame), CORS, mass assignment, audit-log integrity, email-key flow, D1 SQL parameterization, secrets in wrangler config, replay of activation, business logic (double redemption races, extend/reset abuse, term math, redeem_by).
9. Outreach business logic: double-send races, suppression bypass, contact-history bypass, queue tampering, needs_review handling, scheduler abuse, rotation/caps bypass, opt-out reliability, unlimited bulk ops.
10. Logging/errors: no secrets/PII/stack traces in user-visible errors or shipped logs. Privacy: the app's privacy promise (PRIVACY.md + panel) must match reality; audit all outbound calls (`tests/` privacy audit exists — verify it, and note the license heartbeat/usage counters wording problem: `SHARE_USAGE_DEFAULT` is True but panel text says "no servers").
11. Dependencies/supply chain: `pip-audit` (install if needed) on requirements, `npm audit` for `leadgen/wa_engine` and `license-worker`, install scripts, pinned versions, typosquat check, PyInstaller/Inno scripts, GitHub workflows if any, Node/Baileys provenance.
12. Data at rest: DB and auth folders permissions, backups, export/delete (GDPR/DPDP) completeness, retention.
13. AI/MCP: N/A for the app itself; note only if any agent/AI hooks exist.

## Fix priority
auth bypass > authz bypass > secret exposure > RCE/injection > SSRF > privilege escalation > sensitive-data exposure > business logic > rate limiting > config/headers > dependencies > defense in depth. For each vulnerability record: VULNERABILITY / SEVERITY / FILE:LINE / ROOT CAUSE / ATTACK SCENARIO / IMPACT / FIX. After each fix run relevant tests and add a regression test; no unrelated refactors.

## Second audit + report
After fixes, repeat the whole audit (regressions, new surface). Final report `docs/SECURITY_REPORT.md`: executive summary, architecture, findings table (ID/severity/vuln/location/status), fixed, remaining, per-area status (auth, authz, DB, API, frontend/UI, dependencies, secrets, files/imports, WhatsApp, email, licensing, deployment), next steps, and an explicit verdict **READY / READY WITH CONDITIONS / NOT READY** with reasons. Scorecard by severity (Critical/High/Medium/Low) — never a single "security score".
