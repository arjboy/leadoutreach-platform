# license-worker report

Status: complete, not deployed (no Cloudflare account).

- Worker API: /v1/activate, /v1/validate per docs/LICENSE_API.md; Ed25519 via WebCrypto (reproduces the contract token vector byte for byte); HMAC key hashing (matches contract key-hash vector); fuzzy 2-of-3 machine match; uniform errors; D1 rate limits + failure lock; no CORS; redacted logs.
- Admin API + dashboard (admin/): overview, licenses, generate keys (CSV/copy/email), detail, devices, announcements (+preview), releases, audit. Screenshots in license-worker/docs/screens/.
- Email: template mode default (Copy + mailto), Resend provider mode (mocked in tests), email_log, confirm-to-resend.
- Tests: 51 vitest (workerd + local D1). E2E (npm run e2e): wrangler dev + node ed25519 verification + REAL Python client (activate, announcement + update notice, fuzzy drift, second machine refused, revoke).
- Docs: DEPLOY.md, README.md. Shared fixture: license-worker/test/fixtures/contract_vectors.json.

Concerns / notes
- Raw keys are not stored, so per-license "email key" needs the key pasted in (server verifies the hash). Bulk generate+email works at generation time.
- Extend on a never-activated key pushes redeem_by (no term exists yet); errors if there is no redeem_by.
- Rate limits are D1 fixed windows (approximate). Usage deltas can double-count on retried heartbeats.
- Free-tier: ~20 D1 writes per device per day => about 5k devices/day within 100k writes (verify limits at deploy).
- SUPPORT_EMAIL/DOWNLOAD_URL/FROM_EMAIL are empty in wrangler.jsonc; owner must set them.
