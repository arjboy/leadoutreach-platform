# LeadGen License API contract (v1)

This is the exact contract implemented by BOTH sides:

- the **client** in `leadgen/licensing/` (Python, in the desktop app), and
- the **production server** (Cloudflare Worker + D1), plus the **reference/test double**
  in `licensing_reference/` (FastAPI + SQLite, NOT for production, used by the offline e2e tests).

If code and this document disagree, this document wins; fix the code. Design rationale and
honest limits are in `docs/LICENSING.md`.

All bodies are JSON (`Content-Type: application/json`), UTF-8. All times are **integer Unix
epoch seconds (UTC)**. All endpoints live under `/v1`. Transport is HTTPS only in production.

## 1. License keys

Format: `LOUT-XXXX-XXXX-XXXX-XXXX-CCCC` (new keys). Keys issued before the rename start with `LGEN` and stay valid: servers and clients accept both prefixes (the checksum covers only the 16-character body, so it is prefix independent) and keep the prefix the key was issued with

- Alphabet: Crockford base32 `0123456789ABCDEFGHJKMNPQRSTVWXYZ` (no I, L, O, U).
- Body: 16 random characters (80 bits) from a CSPRNG (`crypto.getRandomValues` on the Worker).
- Checksum `CCCC` (4 chars, 20 bits), computed from the 16-char body (no dashes):
  `h = SHA-256(ASCII("lgen-key-v1:" + body))`; `n = big-endian uint32 of h[0..4]`;
  `C[i] = ALPHABET[(n >> (5*i)) & 31]` for `i = 0..3`.
- Canonicalization of user input: upper-case; drop `-`, space, tab, CR, LF; must start with
  `LOUT` or `LGEN`; in the remainder map `O->0`, `I->1`, `L->1`; remainder must be exactly 20
  characters, all in the alphabet; the last 4 must equal the checksum of the first 16.
  The canonical string is the prefix + `-` + four 4-char groups + `-` + checksum.
- Failing any canonicalization/checksum rule => `bad_key_format` (HTTP 400). The checksum is
  public and reveals nothing about which keys exist.
- **Storage**: the server stores ONLY `key_hash = hex(HMAC-SHA256(KEY_HMAC_SECRET, canonical_key))`
  (64 lowercase hex, `KEY_HMAC_SECRET` = 32 secret bytes held only by the server). The raw
  key is shown once at generation and never stored or logged.

Test vector (secret bytes = `00 01 02 ... 1f`):

```
key      = LGEN-0123-4567-89AB-CDEF-SHS4
key_hash = b437257b41c56dfc38e68a16a06c7b48d9b943468c1c4c499cab900004ac6b2b
```

## 2. Plans, terms, states

| plan       | term                                  |
|------------|----------------------------------------|
| `week`     | 7 days (604800 s)                      |
| `year`     | 365 days (31536000 s)                  |
| `lifetime` | never expires (`expires_at = null`)    |
| `custom`   | per-key `term_seconds`, 3600 (1 hour) to 315360000 (10 years), chosen when the key is generated |

- `custom` keys: the admin generate request carries `term_seconds` (or `term_value` + `term_unit` in
  `hours|days|months`, a month being 30 days). Activation and validation responses return
  `license.plan = "custom"` plus `license.term_seconds`. `custom` is a plan like the others: the term clock starts at
  first activation, `expires_at = activated_at + term_seconds`, and the term clock survives transfers/reset-device.
  Clients show it as "Custom license, N days left" (hours when under 24 hours remain).

- The term clock **starts at first activation** (`activated_at`), not at key creation.
- A key may carry an optional `redeem_by` (epoch). An `unused` key past `redeem_by` behaves
  as `expired` on activation.
- `status` is one of `unused | active | revoked | expired`. `expired` may be materialized lazily:
  whenever a license is loaded, `active` with `expires_at <= now` becomes `expired`.
- **Single redemption**: the first machine to activate binds the key. Any other machine gets
  `key_already_used`. The binding is released only by a customer **deactivate** (section 4.4, limited
  by `transfers_remaining`) or an admin **reset-device** (support case, audit-logged). Both clear the binding: machine fields are nulled and `status`
  returns to `unused` but `activated_at`/`expires_at` are KEPT, so a re-bind does NOT restart the
  term clock (bind logic: if `activated_at` is already set, keep the existing `expires_at`).
- **Transfers**: each license has `transfers_remaining` (default 1 for `year`/`lifetime`, 0 for `week`, and for `custom` 0 when the term is 30 days or less, else 1;
  settable at generation and editable later by an admin) and `transfers_used`. A successful customer
  deactivate spends one; admin reset-device does not.
- Admin `extend` adds days to `expires_at` (from `now` if already expired) and revives an
  expired license (`active` if bound, else `unused`). Admin `revoke` sets `revoked`.
- Features: every plan returns the same feature list by default
  `["core","whatsapp","email","scheduler","multi_account"]`; the server may vary per plan.

## 3. Machine identity

`machine = { "id_hash": <64 hex>, "parts": { "guid": <64 hex>, "cpu": ..., "disk": ..., "board": ... } }`

Every value is already SHA-256 hashed on the client with an app-specific salt; the server never
sees raw hardware identifiers. `parts` may omit components that could not be read (1..4
entries allowed, keys `[a-z_]{1,16}`, at most 8 keys). `id_hash` is the combined hash.

**Same machine** iff `id_hash` equals the stored `machine_hash` (constant-time compare), OR at
least **2** components present on both sides are equal (fuzzy match; missing components are never
counted as equal). On a successful *fuzzy* match the server updates the stored parts/`machine_hash`
to the new values (so gradual hardware drift is followed).

## 4. Endpoints

### 4.1 `POST /v1/activate`

```json
{ "key": "LGEN-....", "machine": {"id_hash": "...", "parts": {"guid":"..","cpu":"..","disk":"..","board":".."}},
  "app_version": "1.2.3", "stats_opt_in": true }
```

Behaviour: canonicalize key (else `bad_key_format`); lookup by `key_hash` (else `key_not_found`);
lazily expire; then
1. `revoked` -> 403 `revoked`; `expired` -> 403 `expired`.
2. `unused` -> atomically bind (conditional update `WHERE status='unused'`; the loser of a race
   falls through to step 3): set `status=active`, `machine_*`, `activated_at=now` (if not already set),
   `expires_at` (by plan, unless already set), `activation_count += 1`.
3. `active` and same machine -> re-issue a token (`activation_count += 1`).
4. `active` and different machine -> 403 `key_already_used`.

Always updates `last_seen_at`, `last_ip`; writes an `activation_log` row (event, machine_hash, ip,
app_version, result). `stats_opt_in` is recorded (may be stored on the license) so the dashboard can
show which installs share usage counters.

### 4.2 `POST /v1/validate` (heartbeat)

```json
{ "token": "LGT1....", "machine": {...as above...}, "app_version": "1.2.3",
  "usage": { ...optional, see 6... } }
```

The server verifies its own token signature (ignoring token expiry: an expired token can be
refreshed while the LICENSE is still valid), loads the license by `license_id`, lazily expires, then:
`revoked`->403 `revoked`; `expired`->403 `expired`; not `active` (e.g. admin-reset to `unused`) or
machine differs -> 403 `machine_mismatch`; else issue a fresh token. Invalid/forged token -> 400 `bad_token`.
The client calls this at launch and every `check_interval_seconds` (see 4.3; default 3600, jittered +-10% by the client) while running, and on demand when the user opens the notification bell (client-side rate limit: at most once per 30 s).

### 4.2b `POST /v1/deactivate` (customer deregistration)

```json
{ "token": "LGT1....", "machine": {...as above...}, "app_version": "1.2.3" }
```

Token signature verified as in validate (expiry ignored). Checks in order: `revoked`->403 `revoked`;
`expired`->403 `expired`; not `active` or machine differs -> 403 `machine_mismatch`;
`transfers_remaining <= 0` -> 403 `no_transfers_left`. Otherwise, atomically: decrement
`transfers_remaining`, increment `transfers_used`, null the machine binding, set `status` back to `unused`,
mark the device released, KEEP `activated_at`/`expires_at` (no term reset), write an `activation_log`
event `deactivate`, and return `200 { "ok": true, "transfers_remaining": <n> }`. Rate-limited like validate
(per IP and per license). Afterwards the same key can be activated on any machine through `/v1/activate`
(the first activation re-binds; the term clock is not restarted), and the old machine's token stops
validating (`machine_mismatch`).

### 4.3 Success response (both activate and validate, HTTP 200)

```json
{
  "token": "LGT1.<b64url payload>.<b64url sig>",
  "license": { "plan": "week|year|lifetime|custom", "status": "active", "activated_at": 1700000000, "expires_at": 1700604800, "transfers_remaining": 1 },
  "announcements": [ { "id": "a1", "title": "...", "body": "...", "level": "info|warning|critical",
                        "url": "https://..." , "starts_at": 1700000000, "expires_at": null,
                        "min_version": "1.0.0", "max_version": null, "plan": null } ],
  "release": { "latest_version": "1.3.0", "min_supported": "1.1.0", "download_url": "https://...",
               "notes": "...", "mandatory": false, "enforce_after": null },
  "check_interval_seconds": 3600,
  "server_time": 1700000123
}
```

`license` also carries `plan_name` (string or `null`) and `entitlements` (limits, features, policy; see `docs/ENTITLEMENTS.md`, which defines them and the `release.enforce_after` update semantics). Legacy keys return unlimited entitlements. `transfers_remaining` (integer >= 0) is always present. `check_interval_seconds` is the server-configured period between background checks (dashboard Settings; clamped to 300..86400 by the server and again by the client; default 3600). The offline grace period is unaffected.

`expires_at` is `null` for `lifetime`. `term_seconds` is present only for `custom`. `announcements` may be empty; the server should already
filter by `starts_at <= now < expires_at`, plan and `app_version` (client filters again). `url`,
`expires_at`, `min_version`, `max_version`, `plan` may be `null`/absent. `release` may be `null`.
`mandatory` = the client must update (also implied when `app_version < min_supported`).
Versions are dotted integers compared numerically.

### 4.4 Errors

HTTP status + uniform body `{ "error": { "code": "<code>", "message": "<plain language>" } }`.

| code                | HTTP | meaning                                                        |
|---------------------|------|----------------------------------------------------------------|
| `bad_key_format`    | 400  | key fails format/checksum                                      |
| `bad_request`       | 400  | malformed body / validation failure (uniform message)          |
| `bad_token`         | 400  | token unparsable or bad signature (validate)                   |
| `key_not_found`     | 404  | well-formed but unknown key (do not distinguish from any other lookup miss) |
| `key_already_used`  | 403  | key bound to a different machine                               |
| `revoked`           | 403  | license revoked                                                |
| `expired`           | 403  | term ended (or `redeem_by` passed)                             |
| `machine_mismatch`  | 403  | validate/deactivate from a machine that is not the bound one   |
| `no_transfers_left` | 403  | deactivate with `transfers_remaining` = 0                      |
| `update_required`   | 426  | NEW activation from an `app_version` below `release.min_supported` or the license's `policy.min_app_version` (never returned by validate) |
| `rate_limited`      | 429  | too many requests (also `Retry-After` header, seconds)         |
| `server_error`      | 500  | unexpected server fault                                        |

Errors never include the key, hashes or internal detail. `Retry-After` on 429.

## 5. Token

`LGT1.` + `b64url(payload_json)` + `.` + `b64url(signature)` (base64url, no padding).
The signature is Ed25519 over the ASCII bytes `LGT1.<b64url(payload_json)>` (the transmitted string;
the verifier NEVER re-serializes JSON). The Worker can use WebCrypto Ed25519. The client embeds the
32-byte raw public key (base64). Payload:

```json
{ "v": 1, "license_id": "lic_1", "plan": "week", "machine_hash": "<64 hex>",
  "parts": {"guid":"..","cpu":".."},
  "issued_at": 1700000000, "token_expires_at": 1700604800, "license_expires_at": null,
  "features": ["core"], "engine_key": "<base64 of 32 bytes>", "offline_grace_days": 7,
  "plan_name": "Trial", "ent": { "v": 1, "limits": {"..": null}, "features": {"..": true}, "policy": {"..": null} } }
```

`plan_name` and `ent` (the entitlements object of `docs/ENTITLEMENTS.md`) are present on tokens issued by servers that support entitlements; a token without `ent` means "everything unlimited". `offline_grace_days` follows `ent.policy.offline_grace_days` when that is set. A second vector with `ent` is in `license-worker/test/fixtures/contract_vectors.json` (`entitlements_token_vector`); the Worker and the reference server both reproduce it byte for byte.

- `token_expires_at = issued_at + offline_grace_days * 86400` (default 7 days). The client treats
  `token_expires_at` as the end of the offline grace period.
- `license_expires_at` is `null` for `lifetime`.
- For `custom` licenses the server caps `token_expires_at` at `license_expires_at`, so the offline grace period never
  extends a custom license past its own expiry (the client independently treats `now >= license_expires_at` as expired).
- `engine_key` decrypts the protected engine bundle (see LICENSING.md section 5). It is one secret
  per release channel (`ENGINE_KEY`, 32 bytes) held by the server.

Test vector (test-only Ed25519 seed = 32 bytes of `0x07`; public key base64
`6kpsY+KcUgq+9VB7Ey7F+ZVHdq6+vnuSQh7qaRRG0iw=`), payload
`{"v":1,"license_id":"lic_1","plan":"week","machine_hash":"aaaa...(64 a)","parts":{"guid":"bbbb...(64 b)"},"issued_at":1700000000,"token_expires_at":1700604800,"license_expires_at":null,"features":["core"],"engine_key":"CQkJ...(base64 of 32 bytes 0x09)","offline_grace_days":7}`
signs (payload JSON serialized with sorted keys, no spaces) to:

```
LGT1.eyJlbmdpbmVfa2V5IjoiQ1FrSkNRa0pDUWtKQ1FrSkNRa0pDUWtKQ1FrSkNRa0pDUWtKQ1FrSkNRaz0iLCJmZWF0dXJlcyI6WyJjb3JlIl0sImlzc3VlZF9hdCI6MTcwMDAwMDAwMCwibGljZW5zZV9leHBpcmVzX2F0IjpudWxsLCJsaWNlbnNlX2lkIjoibGljXzEiLCJtYWNoaW5lX2hhc2giOiJhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhIiwib2ZmbGluZV9ncmFjZV9kYXlzIjo3LCJwYXJ0cyI6eyJndWlkIjoiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYiJ9LCJwbGFuIjoid2VlayIsInRva2VuX2V4cGlyZXNfYXQiOjE3MDA2MDQ4MDAsInYiOjF9.gy2yX767Bjx6I09ncoGYwPTSFkG0Rug_O_P-hOVeOWuc590TtxTgEcoY6rD1547vuELu1tJ9KRn75K5h8--OBw
```

(Ed25519 is deterministic, so a correct implementation reproduces this exactly.)

## 6. Usage counters (`usage`, optional)

Sent in `/validate` ONLY when the user's `share_usage_stats` setting is on. **Counts only, never any
lead/message content, names, phone numbers, e-mails or free text.** Fields (all integers unless noted,
unknown extra fields ignored, each validated 0..10^9, strings <= 32 chars):

```json
{ "launches_since_last": 3, "active_days_30": 12, "leads_total": 1500, "leads_added_since_last": 40,
  "messages_sent_since_last": 25, "messages_failed_since_last": 1, "projects_count": 4,
  "whatsapp_accounts": 2, "email_accounts": 1, "os": "Windows 11", "app_version": "1.2.3" }
```

The server stores the latest snapshot per license for the dashboard. It must treat the values as
untrusted, render them escaped, and never store more than these fields.

## 7. Server-side requirements (both implementations)

- Uniform errors (no key enumeration): unknown key, bad checksum and other lookup misses must not be
  distinguishable by timing beyond the documented codes; compare secrets/hashes in constant time.
- Rate limiting: per IP (default 30 req/min) and per presented-key hash (default 10 req/min) plus
  persisted failure counters (default lock after 20 `key_not_found`/`bad_key_format` per IP per hour).
- Input validation with strict limits (body <= 16 KiB; key <= 64 chars; hex fields exactly 64 hex).
- Logs are structured and never contain raw keys (redact `LOUT-...` and `LGEN-...`).
- Tables (logical): `licenses(id, key_hash unique, plan, status, redeem_by, created_at, activated_at,
  expires_at, machine_hash, machine_parts_json, activation_count, last_seen_at, last_ip,
  stats_opt_in, usage_json, notes, transfers_remaining, transfers_used)`, `activation_log(id, license_id, ts, event, machine_hash, ip,
  app_version, result)`, `announcements(...)`, `release(...)`.
- Admin (dashboard/CLI, out of contract for the client): generate keys (raw shown once), list/search,
  show, revoke, reset-device (audit-logged), set transfers (audit-logged), extend, stats, manage announcements and the release record.
- **Delete licenses** (admin, audit-logged as one `license_delete` entry per request): `DELETE /admin/api/licenses/:id` (body or query `confirm=true`, optional `include_active`) and `POST /admin/api/licenses/bulk-delete` with `{"ids":[...]}` or `{"filter":{"status":"revoked|unused|expired","older_than_days":N}}`, plus `"confirm":true`. Max 500 licenses per request. ACTIVE licenses are skipped (`skipped_active`) unless `"include_active":true`. Removes the license and its devices, usage rows, activation log and e-mail log in one batch. Returns `{"deleted","skipped_active","not_found"}`; repeating the call is harmless. `"dry_run":true` returns `would_delete` and `by_status` without changing anything. A deleted key answers `404 key_not_found` on activate, like any unknown key; a live app is told to refresh.

## 8. Live announcements: `GET /v1/live` (WebSocket, Cloudflare Worker only)

Optional real-time channel; `/v1/validate` remains the source of truth (it returns every announcement), so a missed push is recovered at the next check.

- Request: `GET /v1/live` with `Upgrade: websocket` and `Authorization: Bearer <signed license token>` (the same token `/v1/validate` takes). Nothing else is read from the client (no version header: targeting uses the version last reported by `/v1/validate`).
- Refused before the upgrade: `426` no upgrade, `401 bad_token` (missing/garbled/foreign signature), `401 token_expired` (past the token's offline grace), `403 revoked`, `403 expired`, `403 machine_mismatch` (released/other computer), `429 rate_limited`.
- Sharding: `hash(license_id) % LIVE_SHARDS` selects a SQLite-backed Durable Object hub (default 4 hubs, at most `LIVE_MAX_SOCKETS_PER_HUB`=1000 sockets each, `503` beyond). One socket per license: a new connection closes the older one with code 4000. Hubs use the WebSocket Hibernation API (no timers), so idle sockets cost nothing; the text frame `ping` is answered `pong` by the runtime without waking the hub.
- Server messages (JSON text): `{"type":"hello"}` after accept; `{"type":"announcement","id","level","title","body","url"?,"min_version"?,"max_version"?,"plan"?}` when an admin publishes a live announcement (only to sockets whose plan/version match); `{"type":"refresh"}` after an announcement is edited/deleted, a release notice is published, or (followed by close code 4003) the license is revoked or its device reset.
- Client messages: none except `ping`. Frames over 256 bytes close the socket (1009); more than 12 frames per minute close it (1008).
- Admin: `GET /admin/api/live` (connected estimate per shard), `GET|PUT /admin/api/settings` (`check_interval_seconds`), `POST /admin/api/email-customers/preview|send` and `GET|POST /admin/api/email-optouts` (service-notice e-mail; recipients are customers with a stored e-mail on an active/unredeemed license, deduplicated, opted-out addresses excluded; `send` needs `confirm_count` equal to the current recipient count and uses Resend's batch API when `RESEND_API_KEY` and `FROM_EMAIL` are set, otherwise `preview` returns a BCC list, CSV and ready subject/body).

## 9. Store integrations and plan templates (Cloudflare Worker only)

`POST /v1/integrations/{order|shopify|woocommerce|stripe|razorpay}` receive signed purchase webhooks and issue/e-mail keys; each answers `404` until its secret exists. Admin: `/admin/api/plans`, `/skus`, `/orders`, `/integrations`, `PATCH /licenses/:id/entitlements`, `POST /licenses/bulk-entitlements`, and `plan_id` (+ per-key `entitlements` overrides, `quantity`) on `POST /licenses/generate`. Details, payloads and setup steps: `docs/INTEGRATIONS.md`; the entitlement fields: `docs/ENTITLEMENTS.md`. The reference server implements only the client-facing part (entitlements in token/responses, `update_required`, `enforce_after`).
