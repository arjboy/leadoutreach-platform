# LeadGen security audit and hardening report

Scope: `leadgen/` desktop app (PySide6, SQLite, scraper, WhatsApp Node sidecar, email OAuth/SMTP, licensing client,
outreach runner, importer/exporter), `license-worker/` (Cloudflare Worker + D1 + admin SPA), `licensing_reference/`
(test double only), `build/` packaging, pip + npm dependencies, git history. Method: Find, Prove, Fix, Test, Re-audit.
Labels: **Verified** (exercised by a test or a probe), **Fixed**, **Partially tested**, **Not tested**,
**Requires manual verification**. "None identified within the tested scope" never means "none exist".

No real WhatsApp/email was sent (fake bridge, local aiosmtpd, stub servers), no Cloudflare account or owner data was
touched, no secret value was printed or committed.

## 1. Executive summary

The codebase was in good shape on its fundamentals: every SQL statement is parameterised or built from fixed
whitelists, the sidecar binds loopback with a constant-time bearer token and Host check, secrets live in the OS
keyring/DPAPI, the licence server authenticates every admin route with a constant-time compare, and the outreach runner
has durable "sending" markers, suppression/contact-history checks and fail-closed behaviour. The audit found **no
Critical issue**, two **High** issues (a false privacy promise, and a licence lifecycle that was not actually wired
into the app), and several Medium/Low issues around untrusted scraped/imported data (spreadsheet formulas, rich text,
protocol-handler links, SSRF in the dormant email-finder). All fixable items were fixed with regression tests.

Scorecard (found / fixed / remaining):

| Severity | Found | Fixed | Remaining |
|---|---|---|---|
| Critical | 0 | 0 | 0 |
| High | 2 | 2 | 0 |
| Medium | 7 | 5 | 2 (accepted/documented) |
| Low | 17 | 12 | 5 |

**Verdict: READY WITH CONDITIONS** (section 8).

## 2. Architecture and trust boundaries

* Desktop app (Windows, single user): PySide6 UI, SQLite `data/leadgen.db`, Selenium/Chrome scraper, Node Baileys sidecar
  (`127.0.0.1`, per-launch bearer token), email (Gmail API OAuth / SMTP, secrets in keyring), licence client
  (release channel only, DPAPI store, Ed25519 token verification).
* Internet-facing: `license-worker/` only (Cloudflare Worker + D1): `POST /v1/activate`, `POST /v1/validate` (public,
  rate limited), `/admin/api/*` (bearer `ADMIN_TOKEN`), `/admin/` (static SPA, CSP).
* Untrusted input entry points: Google Maps listing fields (names, notes, URLs, phone), CSV/XLSX/legacy-DB imports,
  WhatsApp inbox text, scraped websites (enrichment), licence-server responses (announcements, release notes, URLs),
  admin-entered licence notes/names/announcements (dashboard).
* Sensitive data: lead PII, message text, phones, OAuth/SMTP secrets (keyring), WhatsApp auth folder, licence token
  (DPAPI), admin token, Ed25519 signing key, `KEY_HMAC_SECRET`, `ENGINE_KEY` (Worker secrets).
* Every outbound call is enumerated in `docs/PRIVACY.md` (rows 1-9) and enforced by `tests/test_privacy_audit.py`.

Web-app items: RLS, multi-tenancy, cookies, CSRF for the desktop app: **N/A** (single-user local app, no web session).
Applied fully to `license-worker/` (CORS: none by design; CSRF: bearer header, not cookie, plus Origin check).

## 3. Findings

| ID | Severity | Vulnerability | Location | Status |
|---|---|---|---|---|
| SEC-09 | High | Licence lifecycle not wired: no activation UI, no heartbeat (token lapses after the 7-day grace and locks the user out, revocation never seen, usage counts never sent) | `leadgen/ui/app.py`, `licensing/refresher.py` | Fixed |
| SEC-10 | High | Privacy promise false for release builds ("no servers, no analytics") while a licence server and default-ON usage counts exist; no Settings switch | `ui/widgets/privacy_panel.py`, `docs/PRIVACY.md`, wizard | Fixed |
| SEC-01 | Medium | CSV/XLSX export formula injection (`= + - @ TAB CR`); openpyxl writes `=...` strings as live formulas | `services/exporter.py` | Fixed |
| SEC-02 | Medium (latent) | SSRF in website enrichment: no scheme/host/IP checks, redirects, DNS rebinding, size/time limits (feature implemented but no screen calls it yet) | `services/enrichment.py` | Fixed |
| SEC-03 | Medium | Qt rich-text injection: `QLabel`/tooltips auto-detect HTML in scraped lead/project names (spoofing, local-image references) | `ui/widgets/base.py`, `leads_model.py`, `project.py`, `account_chips.py` | Fixed |
| SEC-04 | Medium | Untrusted `website`/`place_url`/`email` passed to `QDesktopServices.openUrl` unchecked (`file:`, `smb:` UNC/NTLM, `ms-msdt:`, `mailto:?attach=`) | `ui/pages/lead_detail.py` | Fixed |
| SEC-06 | Medium | SMTP security `none` allowed password login + message in clear text to remote hosts | `services/email_auth.py:open_smtp` | Fixed |
| SEC-R1 | Medium | Licensing is patchable and the encrypted-engine unlock (`payload.unlock_engine`) and `checkpoint()` are not called by the app, so the only cryptographic tie between licence and product is unused | `licensing/guard.py`, `payload.py` | Remaining (documented in `docs/LICENSING.md` s8) |
| SEC-R5 | Medium | WhatsApp auth state and DB are plaintext files protected only by the OS user ACL (portable build keeps `data\` next to the exe) | `data/` | Remaining (documented in `docs/PRIVACY.md`) |
| SEC-05 | Low | Import had no file-size, row, cell-length, control-char or zip-bomb limits | `services/importer.py` | Fixed |
| SEC-07 | Low | CR/LF from a scraped name reached the email subject (EmailMessage refused it, so the send failed permanently instead of injecting a header) | `services/email_sender.py` | Fixed |
| SEC-08 | Low | Channel selection trusted the environment in shipped builds; release build script accepted the `.invalid` server placeholder | `ui/app.py`, `build/build_portable.ps1` | Fixed |
| SEC-11 | Low | Licence client accepted `http://` server URLs, followed redirects (307 replays the key), stored server-supplied `file:`/`smb:` URLs, unbounded text | `licensing/client.py`, `updates.py` | Fixed |
| SEC-12 | Low | `powershell` and `taskkill` started by bare name (Windows searches the app folder first; portable installs are user-writable) | `licensing/fingerprint.py`, `wa_baileys.py` | Fixed |
| SEC-13 | Low | Sidecar `connect`/`logout` accepted any `authDir` (logout wipes the folder) from an authenticated caller | `wa_engine/bridge.js` | Fixed (defence in depth) |
| SEC-14 | Low | Scraper opened any anchor containing `/maps/place/` (third-party content could steer the automated browser) | `services/scraper.py` | Fixed |
| SEC-15 | Low | Per-lead data export omitted queued/sent messages and contact history | `services/exporter.py` | Fixed |
| SEC-W1 | Low | Worker: hardening headers only on admin assets (no HSTS/nosniff/CSP/frame on API, 404, health) | `license-worker/src/index.ts` | Fixed |
| SEC-W2 | Low | Worker: after an admin device reset, a licence whose term had lapsed could be re-bound on a new machine (status `unused` never expired) | `src/public.ts`, `src/stats.ts` | Fixed |
| SEC-W3 | Low | Worker: chunked bodies were fully buffered before the size check | `src/public.ts`, `src/admin.ts` | Fixed |
| SEC-W4 | Low | Worker: unbounded anonymous `auth_failed` audit rows | `src/ratelimit.ts` | Fixed (60-day prune of anonymous rows only) |
| SEC-R2 | Low | Python deps unpinned (no lockfile); `pip` 24.0 / `setuptools` 65.5 in the venv have advisories (build tooling, not shipped) | `requirements.txt` | Remaining |
| SEC-R3 | Low | `npm audit` (license-worker): 4 High in dev-only tooling (`sharp` via miniflare/wrangler); production `wa_engine`: 0 | `license-worker/package.json` | Remaining (dev only) |
| SEC-R4 | Low | Per-IP rate limit and failure lock are keyed on the exact address, so an attacker with an IPv6 /64 can rotate; the per-key limit and the 2^80 key space still apply | `src/public.ts` | Remaining |
| SEC-R6 | Low | Settings > Restore backup accepts any SQLite file (a foreign DB brings its own queue/settings); a safety backup is made first, user-initiated | `ui/pages/settings.py` | Remaining (accepted) |
| SEC-R7 | Low | Installers/exe are unsigned unless `LEADGEN_SIGN_THUMBPRINT` is set (SmartScreen warning, weaker supply-chain trust) | `build/` | Remaining (owner action) |

## 4. Fixed: proof and root cause (VULNERABILITY / ROOT CAUSE / ATTACK / IMPACT / FIX)

* **SEC-01 formula injection.** Root cause: values written verbatim; openpyxl turns strings starting with `=` into formula
  cells. Attack: a scraped business named `=HYPERLINK("http://x","Open invoice")` or `=cmd|' /C calc'!A0` exports into the
  owner's file and runs/lures when opened in Excel. Fix: `exporter.safe_cell` prefixes `'` for cells starting `= + - @ TAB CR LF`
  (phone-number-looking values stay intact); applied to CSV and XLSX including the project column.
  Tests: `test_security_hardening.py::test_csv_export_neutralises_formulas`, `test_xlsx_export_never_writes_formula_cells`.
* **SEC-02 SSRF.** Root cause: `requests.get(<scraped URL>)`. Attack: a lead website `http://169.254.169.254/...`,
  `http://localhost:port`, a DNS name that resolves to a private IP or rebinds, or a redirect into them. Fix:
  `services/netguard.py`: scheme allow-list, no credentials, literal/obfuscated IP forms (decimal, hex, octal, short,
  IPv4-mapped IPv6), `.local/.internal` names, EVERY resolved address must be public, and the check runs at connect time
  on the address actually dialled (defeats rebinding), manual redirect loop (3 hops, each re-validated), 2 MB and 20 s caps,
  system proxies ignored. Tests: 26 URL forms, real loopback server that must see 0 requests, mixed DNS answers, redirect to
  metadata IP, size cap, plus a positive control that the pinned path fetches when policy allows.
  Limit: **not tested against the real internet/TLS** (no outbound calls made); the code path is the stock urllib3 TLS path.
* **SEC-03 / SEC-04 UI.** `label()` and `ElidedLabel` now use `PlainText` (`rich=True` is opt-in for our own fixed markup);
  `plain_tip()` defuses tags in tooltips (leads table, project chip, account chip, elided labels). `fmt.safe_web_url` opens
  only http(s) (bare hosts get https; `file:`, `smb:`, `ms-msdt:`, `search-ms:`, `javascript:`, UNC/backslash, `//host`, embedded
  credentials refused); `fmt.safe_mailto` refuses `?`/`&`/`%`/whitespace. Offscreen Qt tests cover each.
* **SEC-06 SMTP.** `open_smtp` refuses `none` security for any non-loopback host with a plain-language message.
* **SEC-09 licence lifecycle.** Added `ui/license_dialog.py` (activation prompt with the disclosure and the usage-counts choice),
  `app.activate_license`, an online renewal attempt when the offline window ran out, and `start_license_background`
  (launch counter, heartbeat now and about every 6 h, hard denial closes the app; network trouble never does). Dev channel does none of this.
* **SEC-10 privacy wording.** Owner decision applied: counts stay ON by default; panel, short text, wizard line, About text and
  `docs/PRIVACY.md` (promise, new row 9, licensing section) now say: everything stays on this computer except the licence check
  and anonymous usage counts (counts only, never lead or message content); the counts can be turned off in Settings. Note: the
  licence check itself cannot be turned off, so the sentence says "You can turn the usage counts off". New switch:
  Settings > General > Privacy (`share_usage_stats`, shared by `leadgen/usage_setting.py`, read by the licence client); test proves
  toggling changes what `usage.is_sharing_enabled()` returns and that no `usage` block is sent when off. The privacy audit test
  was updated to require the new wording and to reject "no servers/no analytics/no tracking".
* **SEC-08 channels.** Verified: a shipped (frozen) build decides `dev` only from its own exe name (`LeadGen-DEV.exe`);
  the environment cannot downgrade a release build; a dev build is named, titled ("DEV - not for distribution") and marked in
  `channel.json`. Release channel fails closed with an empty public key (tokens never verify; `license_gate()` refuses) and the
  release build script refuses an empty key, a non-https server URL and the `.invalid` placeholder.
* Worker fixes are covered by `license-worker/test/security.test.ts` (headers on all routes, 401 on every admin route without
  a token, cross-origin refusal, lapsed-term rebind (fails without the fix), size limits, SQL metacharacters in filters).

## 5. Verified without findings (within the tested scope)

SQL (all `repo.py` dynamic fragments come from fixed whitelists; `LIKE` escaped; D1 statements parameterised); prototype
pollution (sidecar uses `Map`, no merges of request bodies); sidecar auth (token, constant-time compare, Host check, loopback bind,
1 MB body cap; live-tested: missing/wrong/short token and foreign Host rejected); zip extraction (`extract_zip_safe`, authenticated
archive); Ed25519 token verification (signature over `LGT1.<body>`, machine binding, expiry, clock rollback high-water mark,
forged token with empty key); admin token compare (hash then constant-time); admin dashboard renders with DOM APIs only (no
`innerHTML`), CSP `script-src 'self'`; key generation (16 random symbols, checksum only for typo detection); raw keys never stored;
outreach (claim-before-send marker, suppression and contact-history rechecked at send time, uncertain sends become `needs_review`,
opt-out list survives lead deletion); logs (no message text/secrets; phones reduced to 4 digits in the engine log); git history and
tree: no secret patterns (AWS/Google/GitHub/Stripe/PEM/Resend/`client_secret` values/real `LGEN-` keys); only placeholders found.
`npm audit --omit=dev` (wa_engine): 0. `pip-audit` (installed env): only build-tool `pip`/`setuptools` advisories.

## 6. What the licensing does and does not stop

Stops: casual key sharing (one machine binding, fuzzy 2-of-N hardware match), clock rollback, editing `license.dat` (DPAPI), using an
expired/revoked key once online, forging tokens without the private key, pointing the shipped exe at another key. Does not stop: a
determined patcher of the Python/exe (guard, integrity check and public key can be replaced together), a paying user sharing
`engine_key`/the decrypted engine, or revocation being instant for an offline machine (7-day grace). The protected-engine unlock is not
wired into the app (SEC-R1); doing so needs the release build pipeline.

## 7. Per-area status

| Area | Status |
|---|---|
| Authentication (admin token, licence tokens) | Verified |
| Authorization (admin routes, device binding) | Verified (all admin routes tested for 401) |
| Database / SQL | Verified |
| API (public + admin) | Verified, headers hardened; live Cloudflare behaviour **Requires manual verification** |
| Frontend / UI (Qt, admin SPA) | Fixed; admin SPA verified (DOM APIs, CSP) |
| Dependencies | pip-audit / npm audit run; findings SEC-R2/R3 |
| Secrets | Verified none in tree/history; rotation advice if any real secret was ever pasted elsewhere |
| Files / imports / exports | Fixed (SEC-01, SEC-05) |
| WhatsApp sidecar | Verified live against the real `bridge.js` (no WhatsApp connection made) |
| Email | Fixed (SEC-06, SEC-07); OAuth token storage in keyring Verified by code, real Google sign-in **Not tested** |
| Licensing | Fixed (SEC-09, SEC-11, SEC-08); limits in section 6 |
| Deployment / build | Placeholders refused by the script (script parse-checked; a real release build **Not tested**) |
| Privacy | Wording and switch fixed and tested; outbound calls enumerated and enforced by test |

## 8. Verdict: READY WITH CONDITIONS

No Critical or High issue remains. Conditions before shipping to customers:

1. Deploy the Worker (`license-worker/DEPLOY.md`), embed `PUBLIC_KEY_B64`, `MANIFEST_PUBKEY_B64` and the real `SERVER_URL`, then run
   `build_portable.ps1 -Channel release` (it now refuses placeholders).
2. On a real Windows machine: fresh install, activation prompt, heartbeat, revoke from the dashboard (app closes at next check),
   Settings > Privacy switch, dev vs release exe behaviour, engine start, uninstall.
3. After deploy, confirm headers (`curl -I https://<worker>/healthz`: HSTS, nosniff, CSP) and consider putting `/admin/` behind
   Cloudflare Access plus a WAF rate-limit rule on `/v1/*`.
4. Set `SUPPORT_EMAIL` (support line only) and consider code signing (SEC-R7).
5. Pin Python dependencies (SEC-R2) and rebuild the venv with current `pip`/`setuptools` before the release build.

## 9. Next steps

Wire `payload.unlock_engine` into the release build (SEC-R1); optional DPAPI protection for `wa_accounts/`; IPv6 /64 rate keys;
signing; when the "find emails" screen is added it must call `find_emails` only on user request (netguard already applies).
