# Privacy and network audit

This file is the audited list of everything LeadGen can send over a network. It is enforced by
`tests/test_privacy_audit.py`: the test scans the source for network client code and fails if a new, undisclosed call
appears, or if this file stops describing one that exists. **If you add a network call, add a row here first.**

## What LeadGen promises (shown in the app: Outreach page and Settings > About)

> Everything is stored locally on this computer (leads, messages, projects, accounts, settings) in the LeadGen data
> folder. LeadGen has no servers, no user account, no analytics or tracking, and we never receive, keep or sell your
> data. Data leaves your computer only when YOU search Google Maps or send messages through your own WhatsApp/email
> accounts. Email passwords/tokens are kept in Windows Credential Manager. WhatsApp login sessions are saved inside
> the data folder - never share or zip that folder.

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

Only rows 1-8 can ever leave the computer. Each one is triggered by something the user does (or an opt-in setting).

| # | What | Where in the code | When it happens | What is sent, to whom |
|---|---|---|---|---|
| 1 | **Google Maps, through Chrome** | `leadgen/services/scraper.py` (`create_driver`, `search_url`) | Only when the user runs a search (Find leads), or the opt-in "background watch" reruns saved searches | Chrome (installed on the PC) opens `https://www.google.com/maps/search/<query>` and the listing pages. Google sees the query and your IP like any browser visit. Chrome's own reporting follows your Chrome settings. |
| 2 | **Selenium Manager: chromedriver download** | `leadgen/services/scraper.py` (`webdriver.Chrome`) | The first search, or after Chrome updates, when no matching `chromedriver` is cached | Selenium Manager asks Google's Chrome-for-Testing endpoints (`googlechromelabs.github.io`, `storage.googleapis.com`) for a driver matching your Chrome version and downloads it. Its **anonymous usage statistics to plausible.io are switched off** (`SE_AVOID_STATS=true`, set in `leadgen/__init__.py`). |
| 3 | **WhatsApp servers, through the Baileys sidecar** | `leadgen/wa_engine/bridge.js` (Baileys), `leadgen/services/wa_baileys.py` | While an account is connected: linking (QR / pairing code), "is this number on WhatsApp?" checks, sending, receiving replies | The sidecar talks to WhatsApp's servers (`web.whatsapp.com` websocket) exactly like a linked phone/computer would. Nothing goes anywhere else. |
| 4 | **WhatsApp Web version lookup on GitHub (explicit fallback only)** | `leadgen/wa_engine/bridge.js` (`versionFor`, `resolveVersion`) | **Never by default.** LeadGen presents a version number pinned in `leadgen/wa_engine/wa_version.json`. The lookup happens only if (a) WhatsApp rejects the pinned version (connection code 405) AND the user presses "Look up and retry", or (b) the user turned on "look it up on GitHub automatically" (Settings > WhatsApp; setting `wa.version_fetch=auto`) and (a) occurs | One HTTPS GET to `raw.githubusercontent.com/WhiskeySockets/Baileys/master/src/Defaults/index.ts` (public file, no data about you; GitHub sees your IP). |
| 5 | **Gmail API / Google sign-in** | `leadgen/services/email_auth.py`, `leadgen/services/email_sender.py` | "Sign in with Google" (opens your browser to Google's consent page, listens on `localhost`), token refresh (`oauth2.googleapis.com`), the userinfo call that reads your address (`www.googleapis.com/oauth2/v3/userinfo`), and every Gmail send (`gmail.googleapis.com`) | Your OAuth token to Google, and the message you are sending. Scope: `gmail.send` + your email address only. |
| 6 | **SMTP** | `leadgen/services/email_auth.py` (`open_smtp`), `leadgen/services/email_sender.py` | "Test connection" and every send through an SMTP account | Your SMTP username/app password and the message, to the host **you typed** (for example `smtp.gmail.com`). |
| 7 | **Website enrichment** | `leadgen/services/enrichment.py` (`find_emails`, `enrich_leads`) | Implemented, but **no screen or background job calls it in this build**. When a screen is added it must run only on the user's request ("find emails") | An HTTPS GET of a lead's own website (home / contact pages) and its `robots.txt`, honouring robots.txt. Nothing about you or the lead is sent besides a normal browser-like request. |
| 8 | **Opening links in your browser** | `leadgen/ui/pages/lead_detail.py` (`QDesktopServices.openUrl`) | Only when the user clicks a website / Maps / Instagram / WhatsApp link | Your default browser opens the address. LeadGen itself does not fetch it. |

### Local-only network use (never leaves the computer)

| What | Where | Notes |
|---|---|---|
| WhatsApp sidecar HTTP API | `leadgen/services/wa_baileys.py` <-> `leadgen/wa_engine/bridge.js`, `127.0.0.1` on a random port | Bound to loopback only, protected by a per-launch bearer token; the process exits when LeadGen closes. |
| Google sign-in redirect | `leadgen/services/email_auth.py` (`run_local_server`) | A short-lived listener on `localhost` receives Google's redirect, then closes. |
| Local test SMTP / fake engines | `tests/` only | Not part of the app. |

## Confirmed absent

LeadGen contains **no** telemetry, analytics, crash-report upload, update check, "phone home", advertising or remote
configuration. There is no LeadGen server to send anything to. Verified by `tests/test_privacy_audit.py`, which
fails on any network client (requests / urllib / http.client / sockets / SMTP / Selenium / Google clients / QtNetwork /
node `fetch` / `https`) outside the files listed above, on any hard-coded host outside the allow-list, and on
analytics / crash-reporting vocabulary (Sentry, PostHog, Mixpanel, Segment, Amplitude, Google Analytics, ...).

Things that were checked and closed:

* **Selenium Manager statistics.** Selenium Manager (bundled with Selenium 4.49) sends anonymous usage statistics to
  `plausible.io` unless told not to. LeadGen sets `SE_AVOID_STATS=true` for every entry point.
* **Baileys version lookup.** The upstream library asks GitHub for the newest WhatsApp Web version on every connect.
  LeadGen no longer does: the version is pinned (row 4) and the lookup is an explicit, user-approved fallback.

## `leadgen/licensing/` - license check in the release channel only

Release builds (`LEADGEN_CHANNEL` unset or `release`) run the license guard once at startup
(`leadgen/ui/app.py` -> `leadgen/licensing/guard.py`). **This is a network call to a license server** (activation,
then a refresh about every 6 hours, optional aggregate usage counters, release notices; the server URL is set at
release build time - the source placeholder is `https://license.leadgen.invalid`). It sends a hashed hardware
fingerprint and the license key, never leads, messages or contact data. **Dev-channel builds
(`LEADGEN_CHANNEL=dev`) never import or call it**, so the "no servers" wording in the app describes the dev build; a
release build has one server: the license server. The privacy panel wording must be revisited before a release ships
(the client's `SHARE_USAGE_DEFAULT = True` would also have to become opt-in). `tests/test_privacy_audit.py` fails if
anything other than the startup gate imports the licensing package.

## Third-party programs LeadGen starts

* **Google Chrome** (yours) is driven for Maps searches. It reports to Google according to your own Chrome settings.
* **Node.js + Baileys** (bundled, `leadgen/wa_engine/`) is the WhatsApp engine: rows 3 and 4 above.
* Python libraries used for the calls above: `selenium`, `requests`, `google-api-python-client`,
  `google-auth-oauthlib`, `keyring`. See `THIRD_PARTY_NOTICES.md`.

## Changing this file

Add or edit a row, then run `python -m pytest tests/test_privacy_audit.py`. The test lists every source file that
contains network code and requires each one to be named in this document.
