# Privacy and network audit

This file is the audited list of everything LeadGen can send over a network. It is enforced by
`tests/test_privacy_audit.py`: the test scans the source for network client code and fails if a new, undisclosed call
appears, or if this file stops describing one that exists. **If you add a network call, add a row here first.**

## What LeadGen promises (shown in the app: Outreach page and Settings > About)

> Everything is stored locally on this computer (leads, messages, projects, accounts, settings) in the LeadGen data
> folder, and everything stays on this computer except the license check and anonymous usage data (counts only,
> never lead or message content). You can turn off usage data sharing in Settings. LeadGen has no user account and no
> ads, and we never see, keep or sell your leads or messages. Data also leaves your computer when YOU search Google
> Maps or send messages through your own WhatsApp/email accounts. Email passwords/tokens are kept in Windows
> Credential Manager. WhatsApp login sessions are saved inside the data folder - never share or zip that folder.

"Honest limits" (also shown in the app and the README): WhatsApp automation can get numbers restricted and can break
when WhatsApp changes; email providers cap sending; LeadGen is engineered to fail safe, not to guarantee delivery.

## Where data is stored

| What | Where |
|---|---|
| Leads, messages, queue, contact history, schedules, projects, templates, settings | `data/leadgen.db` (SQLite) |
| WhatsApp login per account | `data/wa_accounts/<account id>/` (Baileys auth files - treat like a password) |
| Email passwords / OAuth tokens | Windows Credential Manager (`keyring`, service `LeadGen`); never the DB or a file |
| Email account list (address, provider, display name - no secrets) | `data/leadgen.db`, setting `email_accounts` |
| Logs (no message text; phone numbers reduced to the last 4 digits in the engine log) | `data/logs/` |
| Exports / backups | `data/exports/`, `data/backups/` |

Nothing is written to AppData or the registry, with two opt-in exceptions the user switches on: "Start with Windows"
(one value under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`) and "Keep running in system tray" (a setting).

## Every outbound network call

Only rows 1-10 can ever leave the computer. Each one is triggered by something the user does (or an opt-in setting).

| # | What | Where in the code | When it happens | What is sent, to whom |
|---|---|---|---|---|
| 1 | **Google Maps, through Chrome** | `leadgen/services/scraper.py` (`create_driver`, `search_url`) | Only when the user runs a search (Find leads), or the opt-in "background watch" reruns saved searches | Chrome (installed on the PC) opens `https://www.google.com/maps/search/<query>` and the listing pages. Google sees the query and your IP like any browser visit. Chrome's own reporting follows your Chrome settings. |
| 2 | **Selenium Manager: chromedriver download** | `leadgen/services/scraper.py` (`webdriver.Chrome`) | The first search, or after Chrome updates, when no matching `chromedriver` is cached | Selenium Manager asks Google's Chrome-for-Testing endpoints (`googlechromelabs.github.io`, `storage.googleapis.com`) for a driver matching your Chrome version and downloads it. Its **anonymous usage statistics to plausible.io are switched off** (`SE_AVOID_STATS=true`, set in `leadgen/__init__.py`). |
| 3 | **WhatsApp servers, through the Baileys sidecar** | `leadgen/wa_engine/bridge.js` (Baileys), `leadgen/services/wa_baileys.py` | While an account is connected: linking (QR / pairing code), "is this number on WhatsApp?" checks, sending, receiving replies | The sidecar talks to WhatsApp's servers (`web.whatsapp.com` websocket) exactly like a linked phone/computer would. Nothing goes anywhere else. |
| 4 | **WhatsApp Web version lookup (only when WhatsApp rejects the pinned version)** | `leadgen/wa_engine/bridge.js` (`versionFor`, `resolveVersion`, `fetchWaWebVersion`) | **Never up front.** LeadOutreach presents a version number pinned in `leadgen/wa_engine/wa_version.json`. A lookup happens only if (a) WhatsApp rejects the pinned version (connection code 405) and the automatic fix is on (the default; Settings > WhatsApp; setting `wa.version_fetch`), or (b) the user presses "Look up and retry" | One HTTPS GET to `https://web.whatsapp.com/sw.js`, WhatsApp's own site and the same host the engine already talks to (row 3), read only for its public `client_revision` number. Nothing about you or your leads is sent. The number found is remembered in `data/wa_version_cache.json`. Only if that site cannot be read does it fall back to one GET of the public Baileys file on `raw.githubusercontent.com` (GitHub sees your IP). A lookup never lowers the version below the pin. |
| 5 | **Gmail API / Google sign-in** | `leadgen/services/email_auth.py`, `leadgen/services/email_sender.py` | "Sign in with Google" (opens your browser to Google's consent page, listens on `localhost`), token refresh (`oauth2.googleapis.com`), the userinfo call that reads your address (`www.googleapis.com/oauth2/v3/userinfo`), and every Gmail send (`gmail.googleapis.com`) | Your OAuth token to Google, and the message you are sending. Scope: `gmail.send` + your email address only. |
| 6 | **SMTP** | `leadgen/services/email_auth.py` (`open_smtp`), `leadgen/services/email_sender.py` | "Test connection" and every send through an SMTP account | Your SMTP username/app password and the message, to the host **you typed** (for example `smtp.gmail.com`). |
| 7 | **Website enrichment** | `leadgen/services/enrichment.py` (`find_emails`, `enrich_leads`), `leadgen/services/netguard.py` (SSRF guard) | Implemented, but **no screen or background job calls it in this build**. When a screen is added it must run only on the user's request ("find emails") | An HTTPS GET of a lead's own website (home / contact pages) and its `robots.txt`, honouring robots.txt. Nothing about you or the lead is sent besides a normal browser-like request. Because the address comes from scraped/imported data it can only reach public internet hosts: localhost, private/link-local/metadata addresses, non-http(s) schemes and redirects into them are refused, and responses are size-limited. |
| 8 | **Opening links in your browser** | `leadgen/ui/pages/lead_detail.py`, `leadgen/ui/announcements.py` (`QDesktopServices.openUrl`) | Only when the user clicks a website / Maps / Instagram / WhatsApp link, or an announcement's "Learn more" / the update "Download" link (http(s) only) | Your default browser opens the address. LeadGen itself does not fetch it. |
| 9 | **License server** (release channel only) | `leadgen/licensing/` (started once by `leadgen/ui/app.py`) | At startup, then about every 60 minutes (the server can change this, 5 minutes to 24 hours), when you open the notification bell, and - while the app is open and the setting is on (setting `live_announcements`, default on) - over one live connection (`leadgen/services/live_announcements.py`, see below) in a **release** build. Dev builds (`LEADGEN_CHANNEL=dev`) never import or call it | Activation: your license key, a hashed hardware fingerprint (salted SHA-256 of machine GUID / CPU / disk / board serial - never the raw values) and the app version. Refresh: the signed license token, the fingerprint hashes and the app version. **Unless you turn it off in Settings > General > Privacy**, the refresh also carries anonymous usage counts: launches since the last check, active days in the last 30, total leads, leads added, messages sent / failed, number of projects / WhatsApp accounts / email accounts, Windows version, app version. **Never** lead names, phone numbers, email addresses, message text or any other content. The server also sees the IP address of the request (it stores only the country and a keyed hash of the IP, not the address). The reply carries announcements and the latest-release notice. The live connection sends only the signed license token (once, when it opens) and a bare keep-alive "ping"; the server pushes announcements back. It sees the IP address and that this license is online, nothing more. If it cannot connect, the app silently falls back to the periodic check. Sent over https only, no redirects followed. |
| 10 | **BYOK AI provider calls** (bring-your-own-key) | `leadgen/ai_keystore.py` (encrypted local key storage), `leadgen/services/ai_providers.py` (`OpenAIProvider`, `AnthropicProvider`, `GeminiProvider`, `OpenRouterProvider`, `CustomOpenAIProvider`), `leadgen/ui/pages/settings_ai_providers.py` (Settings > AI Providers: add/replace/test a provider) | Only when the user has added their own API key for a provider on the Settings > AI Providers screen (feature `ai_byok`) and either presses "Test Connection"/"Test", or a feature they explicitly trigger calls `complete()` for the provider they chose as default or for that task | The prompt text for that one request (for a test: a fixed one-line "Say OK." probe, never lead/message content), and the user's own API key (as the provider's normal auth header/param), to the provider the user chose: OpenAI (`api.openai.com`), Anthropic (`api.anthropic.com`), Google Gemini (`generativelanguage.googleapis.com`), OpenRouter (`openrouter.ai`, adds a harmless `HTTP-Referer: leadoutreach.app` / `X-Title` header), or a "custom" OpenAI-compatible endpoint the user types themselves (must be `https://`, or `http://localhost` / `127.0.0.1` for a local server such as Ollama/LM Studio - any other plain-`http://` host is refused). The key is encrypted at rest the same way the license token is (Windows DPAPI, falling back to AES-GCM keyed off the OS username), never logged, never shown again (only a masked `sk-••••••••1234`-style tail), and never sent anywhere except in that request's own auth header. |

### Local-only network use (never leaves the computer)

| What | Where | Notes |
|---|---|---|
| WhatsApp sidecar HTTP API | `leadgen/services/wa_baileys.py` <-> `leadgen/wa_engine/bridge.js`, `127.0.0.1` on a random port | Bound to loopback only, protected by a per-launch bearer token; the process exits when LeadGen closes. |
| Google sign-in redirect | `leadgen/services/email_auth.py` (`run_local_server`) | A short-lived listener on `localhost` receives Google's redirect, then closes. |
| Local test SMTP / fake engines | `tests/` only | Not part of the app. |

## Confirmed absent

LeadGen contains **no** telemetry beyond what row 9 discloses, no analytics SDK, crash-report upload, advertising or
remote configuration. The only LeadGen server is the license server (row 9), used by release builds. Verified by
`tests/test_privacy_audit.py`, which fails on any network client (requests / urllib / http.client / sockets / SMTP /
Selenium / Google clients / QtNetwork / node `fetch` / `https`) outside the files listed above, on any hard-coded host
outside the allow-list, and on analytics / crash-reporting vocabulary (Sentry, PostHog, Mixpanel, Segment, Amplitude,
Google Analytics, ...).

Things that were checked and closed:

* **Selenium Manager statistics.** Selenium Manager (bundled with Selenium 4.49) sends anonymous usage statistics to
  `plausible.io` unless told not to. LeadGen sets `SE_AVOID_STATS=true` for every entry point.
* **Baileys version lookup.** The upstream library asks GitHub for the newest WhatsApp Web version on every connect.
  LeadOutreach no longer does: the version is pinned (row 4) and refreshed from WhatsApp's own site only when WhatsApp rejects it.

## `leadgen/licensing/` - the license check (release channel only)

Release builds (`LEADGEN_CHANNEL` unset or `release`; a shipped build decides by its own executable name, not by the
environment) run the license guard once at startup (`leadgen/ui/app.py` -> `leadgen/licensing/guard.py`). This is
**the one network call to a LeadGen server** (row 9): activation, then a refresh about every 60 minutes with optional
anonymous usage data (counts only) and release notices. The server URL is set at release build time (the source placeholder is
`https://license.leadgen.invalid`; the release build script refuses to build while it is a placeholder). **Dev-channel
builds never import or call it**, so nothing goes to a LeadGen server from a dev build.

**Live announcements.** While the app is open, a licensed release build keeps one WebSocket connection to the same license
server (`leadgen/services/live_announcements.py`, opened by the startup gate's caller, never by the licensing package) so
new announcements arrive within seconds instead of at the next check. The app sends only the signed license token in the
opening handshake and a content-free "ping" keep-alive every ~45 seconds; the server sees your IP address and that this
license is online (it does not store the IP, only a keyed hash and the country, as for every license request). Turning the
`live_announcements` setting off closes it and leaves only the periodic check. The connection stops on sign-out,
revocation or deregistration, and any failure falls back silently to the periodic check.

The usage data (counts only; the switch reads "Share anonymous usage data to help improve the app" and has a collapsed "What's shared?" line) is **on by default** and are disclosed in the privacy panel, in the activation screen, Settings > General > Privacy (the
switch, stored as setting `share_usage_stats`) and here. Turning the switch off stops the counts immediately (the next
refresh carries none and the server discards the last snapshot); the license check itself cannot be turned off because
it is what makes the license work. `tests/test_privacy_audit.py` fails if anything other than the startup gate imports
the licensing package.

## Third-party programs LeadGen starts

* **Google Chrome** (yours) is driven for Maps searches. It reports to Google according to your own Chrome settings.
* **Node.js + Baileys** (bundled, `leadgen/wa_engine/`) is the WhatsApp engine: rows 3 and 4 above.
* Python libraries used for the calls above: `selenium`, `requests`, `google-api-python-client`,
  `google-auth-oauthlib`, `keyring`. See `THIRD_PARTY_NOTICES.md`.

## Changing this file

Add or edit a row, then run `python -m pytest tests/test_privacy_audit.py`. The test lists every source file that
contains network code and requires each one to be named in this document.
