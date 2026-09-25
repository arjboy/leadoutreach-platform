# LeadGen licensing (Milestone L)

Owner requirement: license keys that are **unique, non-reusable, hardware-bound, tracked on a
server, and that expire**, in an app that should be as hard to crack as reasonably possible.

## 0. Honest security statement

**Nothing that runs on the customer's computer can be made uncrackable.** A determined attacker
controls the machine, the memory, the clock and the network, and can debug or patch any code we
ship. This design does not pretend otherwise. What it does:

- moves every decision that matters **to the server** (single redemption, term, revocation, engine key),
- makes the client fail closed and verify only what the server *signed*,
- spreads checks across several independent places, and gates a real piece of the product (the
  WhatsApp engine bundle) behind a key that exists only in a server-signed token,
- raises the cost from "edit one `if`" to "reverse-engineer, patch several places, defeat integrity
  checks and still lack a valid activation for the engine". Casual sharing of keys is stopped
  completely; a skilled reverse engineer with time can still produce a cracked build.

Implementation map: contract `docs/LICENSE_API.md`; client `leadgen/licensing/`; production
server = Cloudflare Worker + D1 (separate work item); reference/test double `licensing_reference/`
(FastAPI + SQLite, not for production); build scripts `build/`.

## 1. Keys

`LGEN-XXXX-XXXX-XXXX-XXXX-CCCC`. 16 Crockford-base32 characters (80 random bits from a CSPRNG) plus a
4-char checksum. The checksum only catches typos client-side (before any network call); it adds no
security. The server stores **only** `HMAC-SHA256(server_secret, key)`; the raw key is printed once at
generation. A database leak does not reveal usable keys, and without the server secret the hashes
cannot even be brute-forced offline.

## 2. Life of a license

| step | what happens |
|---|---|
| generate | admin creates N keys with a plan (`week` 7 d, `year` 365 d, `lifetime`) and optional `redeem_by`; CSV shown once |
| activate | first machine to redeem binds the key; the term clock starts now; server returns a signed token |
| use | app verifies the token locally (Ed25519, embedded public key), checks it matches this machine |
| heartbeat | `/v1/validate` at launch and every `check_interval_seconds` (server setting, default 60 min, 5 min to 24 h) refreshes the token, delivers announcements and release info |
| offline | the token is valid for 7 days (grace) after the last successful heartbeat, then the app asks to go online |
| second machine | 403 `key_already_used` until the first machine deregisters (below) |
| deregister | customer-initiated `POST /v1/deactivate`: releases the binding, spends one transfer, keeps the term clock |
| support case | admin **reset-device** frees the binding; audit-logged; the term clock is NOT restarted |
| revoke | takes effect at the next heartbeat (max one check interval online, default 60 min; immediately when the app has the live connection open); offline it lasts until the token's 7-day grace ends |

### Transfers (moving a key to another computer)

- Keys stay single-device. Every key has a number of **transfers**: 1 for year and lifetime keys, 0 for
  week (trial) keys by default; you can set it when generating keys and change it later per license in the
  dashboard ("Adjust transfers"). Each deregistration spends one.
- **Sign out** (`LicenseClient.sign_out()`) only forgets the license on this PC. The key stays bound to this PC and can
  be entered here again. It uses no transfer and does no network call.
- **Deregister** (`LicenseClient.deregister()`) tells the server to release the key, then signs out locally and returns
  the transfers left. Then the key can be activated on another computer. The term clock is NOT restarted: the new
  computer gets whatever time is left. The old computer is refused from then on.
- Errors are plain-language: `no_transfers_left`, `network`, `revoked`, `expired`. On any error the local license is
  kept. Neither call touches the user's leads or other data; only the license, cached announcements and dismissals are removed.
- Honest caveat: once released, the key is not tied to anyone. Whoever has the key text can activate it first, until
  it is bound again. Customers should therefore deregister only when they are actually moving to another computer, and
  should keep the key private. Revoked or expired licenses cannot be transferred.

"The key expires once used" is implemented as **single redemption**: after first activation the key can
never bind a second machine; it then lives out its term.

## 3. Hardware binding

`fingerprint.py` reads MachineGuid (registry), CPU ProcessorId, first physical disk serial and
baseboard serial + system UUID (PowerShell `Get-CimInstance`, hidden window, 10 s timeout; no `wmic`).
Junk values (`To be filled by O.E.M.` etc.) are discarded, unreadable parts are omitted. Each value is
hashed with an app salt before use; **no raw hardware identifier ever leaves the machine**. The combined
`id_hash` plus the four component hashes are sent. Same machine = `id_hash` equal or at least 2
components equal, so replacing a disk or motherboard does not lock out the customer.

Limits: identical cloned VMs share identifiers; a user who can read a victim's four hashes can send them,
but the hashes only exist on the victim's machine.

## 4. Anti-tamper layers and what each does NOT stop

| layer | stops | does not stop |
|---|---|---|
| Server-side single redemption + signed tokens | key sharing, reselling, copying `license.dat` to another PC, forging/extending a term | a cracked build that never asks the server |
| Ed25519 verification with embedded public key (fails closed when empty) | fake license servers, hand-edited tokens | replacing the embedded key with the attacker's (needs patching the app) |
| `license.dat` encrypted with Windows DPAPI (user scope, app entropy) | copying the file to another PC/user; casual editing | the same logged-in user running our code or calling DPAPI themselves |
| Obfuscated fallback (AES-GCM, key from public constants + OS user) used **only** if DPAPI is unavailable | casual editing | anyone who reads this source. It is obfuscation, not protection |
| Monotonic last-seen clock guard (file + HKCU mirror, 15 min tolerance) | setting the clock back to extend a term or grace period | deleting the registry mirror and the file (then a fresh online activation is required anyway) |
| Multi-place checks (`guard.require_license/is_licensed/feature_enabled/checkpoint/@licensed`) | a one-line patch of a single check | an attacker who finds and patches all of them |
| Integrity self-check (signed manifest of critical files; at startup and randomly during use) | edited `.py` files, swapped licensing modules | patching the checker/manifest/key together, or memory patching |
| Protected engine payload (AES-256-GCM, key from server token) | running the WhatsApp engine without a valid activation; extracting it from the installer | a paying user extracting the decrypted engine or `engine_key` (one key per release) |
| Rate limits, uniform errors, hashed keys, redacted logs | key guessing/enumeration, DB-leak key theft | nothing on the client side |

Recommended (planned, see `build/compile_notes.md`): compile the licensing and integrity code with
Nuitka (native code, no `.pyc`), keep the manifest over the compiled artifacts, and rotate the engine key
per release.

## 5. Protected engine payload

`build/prepare_protected_engine.py` packs `leadgen/wa_engine` (without tests) into
`engine/wa_engine.lgp`, AES-256-GCM encrypted under a key derived (HKDF-SHA256) from a 32-byte engine key.
The **same** key is configured on the license server (`ENGINE_KEY`) and delivered inside every
signed token. At runtime `payload.unlock_engine()` demands a valid activation, decrypts to
`<data>/.engine_run/<pid>-<rand>/wa_engine`, registers an exit hook that wipes it, and removes leftovers
of crashed instances. While the app runs, the plaintext engine is on disk in that folder; a licensed
user can copy it. The point is that a build without a valid activation cannot start the engine.

## 6. Client API for the app (wiring comes later; no UI here)

```python
from leadgen.licensing import guard, client, payload, usage, updates
guard.require_license()                    # startup; LicenseError has a plain-language .message
guard.is_licensed(); guard.feature_enabled("scheduler"); guard.checkpoint("send-run")
st = client.get_client().status()          # LicenseStatus: valid, reason, plan, expires_at, days_left,
                                           #   offline_grace_left, needs_online_check, features, summary()
client.get_client().sign_out()                # local only: forget this license on this PC
client.get_client().deregister()             # release the key on the server (spends a transfer), then sign out;
                                           #   returns transfers left; LicenseError: no_transfers_left, network, revoked, expired
client.get_client().activate("LGEN-...")   # raises LicenseError(code) : bad_key_format, key_not_found,
                                           #   key_already_used, revoked, expired, network, rate_limited, ...
BackgroundRefresher(client.get_client(), on_status=cb).start()   # heartbeat thread, no Qt
client.get_client().get_announcements(); client.get_client().update_info()
payload.unlock_engine()                    # path of the decrypted wa_engine folder
```

Suggested wiring: `require_license()` before the main window; `checkpoint()` in the outreach runner,
scheduler tick, import/export and lead search; `feature_enabled()` for gated features;
`usage.note_launch()` at startup. Embed `PUBLIC_KEY_B64`, `MANIFEST_PUBKEY_B64` and `SERVER_URL` in
`leadgen/licensing/pubkey.py` at release time. Dev overrides (`LEADGEN_LICENSE_PUBKEY`,
`LEADGEN_MANIFEST_PUBKEY`) are ignored in a frozen build; `LEADGEN_LICENSE_URL` may point at a dev server.

## 7. Privacy wording

What activation and heartbeats send: the license key (activation only), **hashed** hardware
components and a combined hash, the app version, and (when enabled) usage counters. The server also
sees the IP address of the request and records it with timestamps in an activation log. **No lead,
message, contact, account, template or file data is ever sent.** The optional usage counters
(`share_usage_stats`, default ON via `usage.SHARE_USAGE_DEFAULT`, clearly disclosed, one toggle) are
counts only: launches since last check, active days in 30 days, total leads, leads added, messages sent
and failed, number of projects/WhatsApp accounts/email accounts, OS name and app version. They never
include names, phone numbers, e-mail addresses, message text or any other content. The heartbeat also
downloads announcements and release info.

**Detailed disclosure** (the shipped panel text is shorter: "everything stays on this computer except the license check and anonymous usage data (counts only, never lead or message content)... you can turn off usage data sharing in Settings"; the switch is labelled "Share anonymous usage data to help improve the app" with a collapsed "What's shared?" line that lists the counts and says no lead names, phone numbers, emails or message text are sent, and that turning it off sends only the license check; the switch is Settings > General > Privacy, setting `share_usage_stats`):

> LeadGen talks to one server of ours, only for licensing: when you activate and periodically afterwards it
> sends your license key (at activation), a scrambled hardware fingerprint, the app version and, unless you
> turn it off in Settings, simple usage data (counts only, such as how many leads you have); the server
> also sees your IP address. Your leads, messages, contacts and accounts never leave your computer.

Also note on the privacy panel that WhatsApp/e-mail traffic goes directly to WhatsApp/your mail provider,
not through us, and that the app checks the license server for updates and announcements.

## Activation screen

There is no pop-up dialog. In a release build with no valid license, activation is the first step of the first-run
wizard (before Welcome / About you); a copy that is already set up but whose license is missing, expired, revoked or
failed the integrity check shows the same page full-window (`LockedWindow`, no app pages exist behind it) with the
reason banner. The dev channel skips it. Code: `leadgen/ui/pages/activation.py`; the licensing package is only
reached through `LicenseBackend` in `leadgen/ui/app.py`. The product name comes from `leadgen/branding.py` (`APP_NAME`).

## 8. Known limitations

- A cracked build that never contacts the server (and patches the guards + integrity check) will run,
  but not the encrypted engine without `engine_key`.
- Revocation is not instant for an offline machine (up to 7 days grace).
- Users behind a captive network see `network` errors, not license errors; the offline grace covers them.
- Reference-server rate limits are in-memory; production must use its platform's limits plus the
  persisted failure counters.
- Hardware replacement of 3+ components at once needs a support reset.


## Release build: integrity manifest and verification

A frozen (PyInstaller) build has no loose `.py` files: our modules are bytecode inside `LeadGen.exe`. The source-tree
manifest (`leadgen/licensing/*.py`, ...) would therefore report every file `missing`. For frozen builds the manifest
instead hashes what does exist on disk: `LeadGen.exe` (which contains all our bytecode, including the licensing
modules and the embedded keys), `_internal/python*.dll` and `_internal/base_library.zip`. It sits next to the exe as
`integrity_manifest.json`, signed with the private key `build/release_manifest.key` (Ed25519; public half embedded as
`MANIFEST_PUBKEY_B64`). A frozen build with no/invalid/mismatching manifest fails closed.

Trade-offs, stated plainly: this detects a modified exe or runtime (any byte), not which module changed, and
it is not a defence against an attacker who patches the exe AND replaces the embedded manifest public key with their own
plus re-signs (the exe is unsigned unless Authenticode signing is used). Any change to the exe after
`build_portable.ps1` writes the manifest (including Authenticode signing done later by hand) invalidates it: sign inside
the build (`LEADGEN_SIGN_THUMBPRINT`) and the manifest is generated after that. Back up `build/release_manifest.key`
offline (it is gitignored); if lost, generate a new key (`make_manifest.py --new-key`), embed the new public key and
rebuild; already-installed copies keep working, they carry their own key.

`builderify_release.ps1` repeats the release checks (metadata, bundled OAuth client, manifest, secret scan, activation
prompt, garbage key, env-var switch attempts, tamper, missing manifest). A live activation with a real key is done by
hand: generate a throwaway key in the admin dashboard, activate in a copy of the folder, restart, then try the same key
with a different computer fingerprint (expect `key_already_used`), and revoke the key afterwards.

## Announcement delivery (v2)

Announcements reach the app three ways, fastest first: (1) **live push** - while the app is open and the setting
`live_announcements` (default on) is enabled, `leadgen/services/live_announcements.py` keeps one WebSocket to `/v1/live`
(signed token in the handshake header, sharded Durable Objects on the server) and the server pushes new announcements
within seconds; (2) **on demand** - `client.refresh_announcements(force=True)` (reuses `/v1/validate`, at most once per
30 s) is meant for the notification bell; (3) **periodic check** - the background refresher runs every
`check_interval_seconds` (server-set, default 3600, clamped 300..86400, jittered +-10%). The offline-grace logic is
unchanged. The live client reconnects with exponential backoff plus jitter, falls back silently to polling, dedupes by
announcement id, and stops on sign-out, revocation, deregistration or when the setting is turned off. It never sends
anything but the token and a bare `ping` keep-alive; the server sees the IP address and that the license is online
(see docs/PRIVACY.md, row 9). Admins can also e-mail customers a service notice from the composer (docs/LICENSE_API.md
section 8). New keys start with `LOUT-`; older `LGEN-` keys keep working.
