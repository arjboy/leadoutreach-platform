# Deploying the LeadOutreach license server (Cloudflare Workers + D1, free tier)

Nothing here has been deployed. Every step is run by the owner, from `license-worker/`.
Prerequisites: Node 20+ and npm. Run `npm install` once.

## 1. Cloudflare account and login

1. Create a free account at <https://dash.cloudflare.com/sign-up> (no card needed for Workers/D1 free).
2. `npx wrangler login` (opens the browser, approve access).

## 2. Create the database

```
npx wrangler d1 create leadgen-license
```

Copy the printed `database_id` into `wrangler.jsonc` (`d1_databases[0].database_id`).
Then create the tables on the remote database:

```
npx wrangler d1 migrations apply leadgen-license --remote
```

## 3. Generate keys and secrets

```
node scripts/keygen.mjs
```

It prints one PUBLIC key and four SECRETS. Save the output in your password manager.

| Name | What it is |
|---|---|
| `SIGNING_PRIVATE_KEY` | Ed25519 seed (base64, 32 bytes). Signs license tokens. |
| `KEY_HMAC_SECRET` | 32 bytes. Keyed hash of license keys. Changing it invalidates every issued key. |
| `ENGINE_KEY` | 32 bytes. Delivered inside tokens to unlock the protected engine bundle. |
| `ADMIN_TOKEN` | Bearer token for the dashboard. Long and random. |

Upload each one (you are prompted for the value):

```
npx wrangler secret put SIGNING_PRIVATE_KEY
npx wrangler secret put KEY_HMAC_SECRET
npx wrangler secret put ENGINE_KEY
npx wrangler secret put ADMIN_TOKEN
```

The first `wrangler secret put` may offer to create the Worker; answer yes.

## 4. Configure public settings

Edit the `vars` block of `wrangler.jsonc`:

- `SUPPORT_EMAIL`: the address shown in the "need help" line of key e-mails (leave empty to omit the line).
- `DOWNLOAD_URL`: where customers download the app (shown in key e-mails).
- `PUBLISHER_NAME`, `PRODUCT_NAME`: wording used in e-mails.
- `OFFLINE_GRACE_DAYS` (default 7): how long a token works offline.
- Rate limits: `RATE_IP_PER_MIN`, `RATE_KEY_PER_MIN`, `FAIL_LOCK_PER_HOUR`, `ADMIN_RATE_PER_MIN`.

Optional automatic e-mailing (otherwise the dashboard gives you a template + "Open in mail app"):

```
npx wrangler secret put RESEND_API_KEY
```

and set `FROM_EMAIL` (a sender verified in your Resend account, for example `LeadOutreach <keys@yourdomain.com>`).

## 5. Deploy

```
npx wrangler deploy
```

Wrangler prints the URL, e.g. `https://leadgen-license.<your-subdomain>.workers.dev`.
Open `https://<that-url>/admin/`, paste the `ADMIN_TOKEN`, and generate your first keys.

Sanity check: `curl https://<url>/healthz` returns `{"ok":true,...}`.

## 6. Point the desktop client at the server

In the client repo (`leadgen/licensing/pubkey.py`; described here, not edited by this project):

- `PUBLIC_KEY_B64` = the PUBLIC key printed by `keygen.mjs` (also: `node scripts/keygen.mjs --public` with `SIGNING_PRIVATE_KEY` in the environment).
- `SERVER_URL` = the Worker URL (no trailing slash).
- Optionally `MANIFEST_PUBKEY_B64` if you sign release manifests separately.

Rebuild the app after changing these. During development, `LEADGEN_LICENSE_URL` and
`LEADGEN_LICENSE_PUBKEY` override them for source runs.

## 7. Optional custom domain

Add a domain to Cloudflare (free plan), then in `wrangler.jsonc`:

```
"routes": [{ "pattern": "license.yourdomain.com", "custom_domain": true }]
```

and `npx wrangler deploy`. Update `SERVER_URL` in the client to match. To hide the `workers.dev` URL set `"workers_dev": false`.
Consider Cloudflare Access (free for up to 50 users) in front of `/admin/*` as a second factor.

## 8. Backups

```
npx wrangler d1 export leadgen-license --remote --output backup-$(date +%F).sql
```

Run it regularly and store the file privately (it contains customer names/e-mails and key hashes, no raw keys).
D1 Time Travel also allows point-in-time restore (about 7 days on the free plan; verify current terms).
Restore: `npx wrangler d1 execute leadgen-license --remote --file backup.sql` into a fresh database.

Back up the four secrets separately. Losing `KEY_HMAC_SECRET` means every issued key stops working.

## 9. Rotating the signing key

Tokens are verified offline by the client with the embedded public key, so a rotation is a client release:

1. Generate a new pair (`node scripts/keygen.mjs`), keep the old secret until step 5.
2. Ship a client release that trusts the NEW public key (ideally both, if the client supports a list).
3. `npx wrangler secret put SIGNING_PRIVATE_KEY` with the new seed. Existing tokens signed by the old key stop verifying in new clients; each install fetches a fresh token on its next heartbeat (needs internet within the grace period).
4. Old clients keep working only until their last token expires (default 7 days), then must update.
5. Destroy the old secret.

Rotating `ADMIN_TOKEN`: `wrangler secret put ADMIN_TOKEN`; old sessions stop working immediately
(unless a dashboard-rotated token exists, see below: then the secret is ignored).
Do not rotate `KEY_HMAC_SECRET` unless you intend to re-issue every key.

### Rotating the admin token from the dashboard

Dashboard -> Settings -> "Rotate admin token" generates a new random token, shows it exactly once, and stores only a
salted hash (HMAC-SHA256 with `KEY_HMAC_SECRET`) in the `admin_credentials` table. While that row exists, ONLY the
rotated token is accepted; the `ADMIN_TOKEN` secret is ignored. The request is rate limited (5 per hour), audit-logged
(`rotate_admin_token`) and the token is never logged. Save it in a password manager.

**Recovery if the token is lost** (needs only your Cloudflare login, not the admin token):

```
npx wrangler d1 execute leadgen-license --remote --command "DELETE FROM admin_credentials"
```

The `ADMIN_TOKEN` secret works again. If you no longer know it, set a new secret FIRST, then clear the table:

```
npx wrangler secret put ADMIN_TOKEN
npx wrangler d1 execute leadgen-license --remote --command "DELETE FROM admin_credentials"
```

Rotating `KEY_HMAC_SECRET` also invalidates the stored admin credential hash; use the recovery command above.

## 10. Free-tier headroom (verify current limits at deploy time)

Cloudflare's published free limits at the time of writing: Workers about 100,000 requests/day; D1 5 GB storage,
about 5 million rows read/day and 100,000 rows written/day. These change; check
<https://developers.cloudflare.com/workers/platform/limits/> and <https://developers.cloudflare.com/d1/platform/limits/>.

Expected load per activated device (heartbeat at launch and about every 6 h, roughly 4 per day):

| Item | Requests | D1 row writes |
|---|---|---|
| Heartbeat | 1 | about 5 (rate counter, license, device, daily rollup, usage report if opted in) |
| Activation (once) | 1 | about 10 |

So one device costs about 4 requests and about 20 writes per day. Writes are the tighter limit: around 5,000
devices per day fit inside 100k writes, far below the request limit. Reads are light (a few indexed lookups per
request; dashboard views read rollups). Storage is tiny (usage reports are pruned after 90 days, rollups and logs after 400).
If you outgrow this, raise the heartbeat interval in the client, or move to the paid plan (Workers Paid is low-cost).

## Local development

```
node scripts/keygen.mjs --dev                 # writes .dev.vars (gitignored)
npx wrangler d1 migrations apply leadgen-license --local
node scripts/seed-demo.mjs                    # optional fake data
npx wrangler dev                              # http://127.0.0.1:8787/admin/
npm test                                      # unit/integration tests
npm run e2e                                   # wrangler dev + real Python client
```

## Live push (Durable Objects)

`wrangler deploy` also creates the SQLite-backed `LiveHub` Durable Object (free-tier compatible) from the `migrations`
entry in `wrangler.jsonc` (`new_sqlite_classes`); nothing else to configure. Optional vars: `LIVE_SHARDS` (default 4;
changing it re-shards connections, apps simply reconnect), `LIVE_MAX_SOCKETS_PER_HUB` (1000), `LIVE_CONNECT_PER_MIN` (20
handshakes per IP per minute). Apply the D1 migration first: `npx wrangler d1 migrations apply leadgen-license --remote`
(adds `settings` and `email_optout`). The dashboard Settings page sets the check interval and shows connected apps.

## Store integrations (optional, off by default)

Migration `0006` adds plans, SKUs, orders and entitlements. Every `/v1/integrations/*` endpoint answers 404
until its secret is set: `WEBHOOK_SECRET`, `SHOPIFY_WEBHOOK_SECRET`, `WOOCOMMERCE_WEBHOOK_SECRET`,
`STRIPE_WEBHOOK_SECRET`, `RAZORPAY_WEBHOOK_SECRET` (`npx wrangler secret put NAME`). For automatic key e-mails
also set `RESEND_API_KEY` and the `FROM_EMAIL` / `SUPPORT_EMAIL` / `DOWNLOAD_URL` vars. Step-by-step store
setup: `docs/INTEGRATIONS.md`. Entitlement contract for the app: `docs/ENTITLEMENTS.md`.
