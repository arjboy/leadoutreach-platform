# LeadOutreach entitlements contract (v1)

This is the exact contract the desktop app consumes. The server (Cloudflare Worker) and the
reference server (`licensing_reference/`) produce it; `docs/LICENSE_API.md` wins on transport
details, this document wins on entitlement semantics.

## 1. Where it appears

* In the SIGNED token payload (key `ent`), so an offline app can trust it without a server call.
* In every `/v1/activate` and `/v1/validate` success response as `license.entitlements`,
  next to `license.plan_name` (string or null; the human plan/template name, e.g. "Pro").
* The response copy and the token copy are identical. The app must prefer the token (signed) and
  may use the response copy only for display.

## 2. Shape

```json
{
  "v": 1,
  "limits": {
    "leads_per_day": null, "leads_per_month": null, "searches_per_day": null,
    "messages_per_day": null, "whatsapp_accounts": null, "email_accounts": null, "projects": null,
    "ai_generations_per_day": null
  },
  "features": {
    "schedules": true, "rotation": true, "enrichment": true, "import": true,
    "export": true, "google_signin": true, "live_announcements": true, "campaigns": true, "ai_byok": true
  },
  "policy": { "min_app_version": null, "offline_grace_days": null, "expiry_grace_days": 0 }
}
```

### limits
Each value is an integer `>= 0` or `null`.
* `null` = UNLIMITED. `0` = the feature is BLOCKED (e.g. `email_accounts: 0` = no email accounts).
* `leads_per_day` / `leads_per_month`: new leads added (search + import + manual). Day = local
  calendar day of the app; month = local calendar month.
* `searches_per_day`: lead searches started.
* `messages_per_day`: ALL outbound messages, WhatsApp and email combined.
* `whatsapp_accounts`, `email_accounts`: connected accounts (concurrent). `projects`: total projects.
* `ai_generations_per_day`: AI (BYOK) generations run through the app's own AI providers.
The server clamps values to `0..1_000_000_000`; unknown keys never appear.

### features
Booleans. `false` = hidden/disabled in the UI and refused in the engine.
`schedules`, `rotation` (account rotation), `enrichment`, `import`, `export`, `google_signin`,
`live_announcements` (notification bell push), `campaigns`, `ai_byok` (bring your own AI key).

### policy
* `min_app_version` (string `x.y.z` or null): app versions below this are BLOCKED (update screen).
* `offline_grace_days` (int or null): how long the app may run without a successful check.
  `null` = use the server default (`OFFLINE_GRACE_DAYS`, 7).
* `expiry_grace_days` (int >= 0, default 0): days after `expires_at` the app keeps working
  (read-only warning banner) before it locks.

## 3. Legacy keys (no entitlements)

Keys issued before this feature carry no entitlements. The server backfills them to
"everything unlimited / true, policy all null/0" so behaviour is unchanged. A client that receives a
token or response WITHOUT `ent`/`entitlements` (older server) must apply the same defaults:
all limits `null`, all features `true`, `min_app_version` null, `offline_grace_days` null,
`expiry_grace_days` 0. Unknown feature/limit names must be ignored; missing ones use the default.

## 4. Release info and enforced updates

`release` gains `enforce_after` next to `latest_version`, `min_supported`, `download_url`,
`notes`, `mandatory`:

```json
"release": { "latest_version": "1.4.0", "min_supported": "1.2.0", "download_url": "https://...",
             "notes": "...", "mandatory": true, "enforce_after": 1790000000 }
```

`enforce_after` is Unix epoch seconds (UTC) or `null`. (Clients should also tolerate an ISO-8601
string.) Semantics, evaluated by the app with the server's `server_time` as the clock reference:

1. `app_version < min_supported` OR `app_version < policy.min_app_version` -> BLOCKED now: full-screen
   update screen (download button = `download_url`), no other UI.
2. Else if `mandatory` and `app_version < latest_version`:
   * `enforce_after` null -> BLOCKED now (legacy behaviour of `mandatory`).
   * `now < enforce_after` -> WARNING banner with a live countdown ("Update required in 3d 4h").
   * `now >= enforce_after` -> BLOCKED with the update screen.
3. Else if `app_version < latest_version` -> optional "update available" banner.
`min_supported`/`policy.min_app_version` are never softened by `enforce_after`.

The server does not enforce this for running apps; it returns the data. It does refuse NEW
activations from an app version below `min_supported` (or below the license's
`policy.min_app_version`): HTTP 426, error code `update_required`, message "Please update the app
to activate a license." (`/v1/validate` is never refused so the app can still receive the update info.)
Requests without `app_version` are not refused.

## 5. Refresh

When an admin edits a license's entitlements (or its plan is applied), the server sends
`{"type":"refresh"}` on that license's live socket (best effort); the app should immediately call
`/v1/validate`. Otherwise changes take effect at the next scheduled check.
