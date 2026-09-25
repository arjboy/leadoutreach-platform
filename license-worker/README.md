# LeadOutreach license server

Cloudflare Worker (TypeScript) + D1 (SQLite) + a static admin dashboard. Free-tier friendly.
Implements the contract in `../docs/LICENSE_API.md` (`POST /v1/activate`, `POST /v1/validate`).
Deployment steps: see [DEPLOY.md](DEPLOY.md).

## What it does

- Unique, single-use, hardware-bound keys `LOUT-XXXX-XXXX-XXXX-XXXX-CCCC` (older `LGEN-` keys still accepted) (80 random bits + public checksum).
  Only `HMAC-SHA256(KEY_HMAC_SECRET, key)` is stored; raw keys are shown once at generation.
- Plans: 1 week, 1 year, lifetime, or custom (any term from 1 hour to 10 years set when generating). The term starts at first activation; optional `redeem_by` for unused keys.
- Ed25519 tokens (WebCrypto) carrying the license, machine binding, and the engine key.
- Fuzzy machine matching (2 of the hashed hardware parts), uniform errors, per-IP and per-key rate limits
  plus a persistent failure lock, strict input validation, redacted logs, no CORS.
- Usage stats from opted-in installs (counts only), daily rollups, announcements and release notices delivered in every response.
- Admin API (`/admin/api/*`, bearer token, rate-limited, audit-logged) and the dashboard at `/admin/`.

## Dashboard tour

Screenshots are in `docs/screens/`.

| Screen | What you get |
|---|---|
| Login (`01-login`) | Paste the admin token; it stays in `sessionStorage` for the tab only. |
| Overview (`02-overview`, dark `11`, mobile `12`) | Active devices 24 h / 7 d / 30 d, totals, unredeemed and expiring keys, DAU/WAU/MAU chart, version and country distribution, licenses by status/plan, aggregate leads and messages with growth, recent activations, heavy users. |
| Licenses (`03-licenses`) | Search and filter table, Revoke/Restore/Delete in the row, checkboxes for bulk delete, "Delete all revoked keys" quick action, click for details. **Generate keys** dialog (`04`): plan, quantity, redeem-by, customer, note, recipients, e-mail option. |
| Keys generated (`05`) | One-time results: Copy per key, Copy all, Download CSV, e-mail template per key with Copy and "Open in mail app". |
| License detail (`06`) | Device, last seen, version, country, usage timeline, latest usage snapshot, activation log; E-mail key, Extend, Reset device, Revoke. |
| Devices (`07`) | Active devices by window with counters. |
| Announcements (`08`) | Composer with live in-app preview, audience by plan and app version, schedule, enable/disable/delete. |
| Releases (`09`) | Latest version, minimum supported, download URL, notes, mandatory flag, history. |
| Audit log (`10`) | Every admin action and failed login, plus the e-mail log. |

## E-mailing keys

Default (no provider): the dashboard renders a ready-to-send subject and body (key, plan and term, how to activate,
download link, support line) with **Copy** and a **mailto:** button. With `RESEND_API_KEY` + `FROM_EMAIL` set, the
server sends through Resend and records every attempt in `email_log`. Because raw keys are never stored, sending to an
existing license needs the key pasted in; the server checks it matches. A key already e-mailed is refused (409) unless `confirm: true`.

## Layout

```
src/            Worker (public.ts = /v1, admin.ts = /admin/api, stats.ts, email.ts, keys.ts, tokens.ts, ...)
admin/          Dashboard (index.html, app.css, app.js, ui.js; no CDN, charts are inline SVG)
migrations/     D1 schema
scripts/        keygen, seed-demo, screenshots, e2e, make-fixture
test/           Vitest (workerd + local D1); test/fixtures/contract_vectors.json is shared with the Python tests
```

## Commands

`npm test` (51 tests), `npm run typecheck`, `npm run e2e`, `node scripts/screenshots.mjs` (needs `wrangler dev` + seed).

## Honest limits

- Rate-limit counters live in D1 (fixed windows), so they are approximate under heavy concurrency.
- A retried heartbeat can double-count usage deltas for that day.
- Country comes from Cloudflare's `cf-ipcountry` header; no IP address is stored (only a truncated keyed hash for correlation).
- Successful heartbeats are not written to the activation log, to save D1 writes.
