# Milestone L report - Licensing

Status: complete for client + reference server + docs + build scripts. Production server (Cloudflare Worker + D1) is
a separate agent's work from `docs/LICENSE_API.md`.

Delivered
- `docs/LICENSE_API.md` (contract, test vectors for key checksum/HMAC and a signed token), `docs/LICENSING.md` (honest limits,
  layer table, privacy wording), `build/compile_notes.md`, SPEC "Milestone L" section.
- `leadgen/licensing/`: fingerprint, token, dpapi, store (DPAPI + clock guard + meta), client, guard, integrity, payload,
  refresher, usage, updates, keyformat, errors, pubkey (empty = fail closed).
- `licensing_reference/` (FastAPI + SQLite test double, admin CLI incl. announce/release), `build/prepare_protected_engine.py`,
  `build/make_manifest.py`.
- Tests: test_licensing_server (30), test_licensing_client (44), test_licensing_e2e (1, real uvicorn + admin CLI subprocesses).

Full suite: 392 passed, 1 skipped, 1 failed: tests/test_wa_baileys.py::test_panel_renders_accounts_qr_and_test_send
(WhatsApp panel files are being edited concurrently by milestone O; not licensing).

Remaining: wire guard/refresher/usage at app startup (UI), embed PUBLIC_KEY_B64/MANIFEST_PUBKEY_B64/SERVER_URL, hosting decision,
Nuitka build, per-release engine-key map on the server.
Concerns: revocation not instant offline (7-day grace); engine_key is one secret per release; email_accounts usage count
returns 0 until an `email_accounts` table exists.
