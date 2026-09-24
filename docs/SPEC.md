# LeadGen — Portable Desktop Lead Generation App (Spec + Build Plan)

Goal: a polished, PORTABLE Windows desktop app that finds local business leads from Google Maps (using the
existing SoClose scraper logic, in-process, Selenium/Chrome), manages them in a pipeline, and does outreach
via WhatsApp (embedded WhatsApp Web login) and Email (Google OAuth / SMTP). Sold/shared to other people.

Owner decisions (final, do not re-ask): use Google Maps scraper approach (owner accepts IP-block/ToS risk);
PySide6 UI; portable; fresh empty data for every new user; owner's legacy DB used ONLY for dev testing.

## Hard requirements
1. PORTABLE: no installer required. `LeadGen/LeadGen.exe` + `LeadGen/data/` (created on first run next to exe).
   `paths.py` resolves data dir: env `LEADGEN_DATA_DIR` > `<exe dir>/data` when frozen > `<repo>/data` in dev.
   Nothing written to AppData/registry. Zip the folder and it runs on another PC (Chrome must be installed for scraping).
2. FRESH START for other users: brand-new empty DB, first-run wizard (name/signature, default phone country code,
   theme). NEVER ship or auto-import the owner's DB. Dev-only import: `python -m leadgen --import-legacy <path>` or
   Settings > Advanced > "Import legacy lead-gen DB" (visible only when env `LEADGEN_DEV=1`).
   Legacy DB: `C:/Users/arjbo/lead-gen/leads.db`, table `leads(phone PK, name, city, source, rating, website,
   instagram, status, variant, first_seen, last_sent)`, plus `optouts(phone, reason, optout_at)`,
   `sends_log`. ~5166 rows. Legacy may have extra cols score/tags/notes/pipeline/email (added by old prototype).
3. WHATSAPP: direct-protocol engine (no browser). A bundled Node.js sidecar (`leadgen/wa_engine/`, Baileys) runs ONE process
   managing one WhatsApp socket per account, on 127.0.0.1 with a per-launch bearer token; logins persist in
   `data/wa_accounts/<id>/`. User links a number once via a native QR code (or a phone-number pairing code). Outreach sends
   through the engine (check the number is on WhatsApp -> human-like typing delay -> send -> wait for server ack), with: per-day cap
   (default 30), randomized delay 45-120s between messages, quiet hours, warm-up ramp option, stop on 3 consecutive failures,
   suppression-list check before every send, and a visible per-account status pill (Connected / Scan QR / Connecting / Logged out /
   Error). Show one-time honest notice: automating an unofficial WhatsApp connection can get numbers restricted; use low volume.
   See docs/WHATSAPP_ENGINE.md. QtWebEngine has been removed from the project.
4. EMAIL: "Sign in with Google" (OAuth installed-app loopback flow, scope gmail.send + userinfo.email) AND "Sign in with
   Microsoft" is optional/skip; PLUS generic SMTP (host/port/user/app-password) as fallback that works with zero cloud
   setup. Tokens stored via `keyring` (fallback: file in data/ with obfuscation is NOT acceptable — use keyring; if
   keyring unavailable, keep in memory and ask again). OAuth client id/secret are read from `data/oauth_client.json`
   or bundled `resources/oauth_client.json` if present; if absent the Google button explains how to add one and
   SMTP still works. Email sending: rate limit (default 40/day), random 20-60s delay, unsubscribe line appended, {name}
   merge fields, HTML + plain, suppression check, bounce/failed logged.
5. UI must look like a modern product (Linear/Notion feel), NOT default Qt. Left sidebar, top bar, dark+light theme
   via one design-token module + QSS, Inter/Segoe UI Variable, 8px grid, rounded 10px cards, semantic colors,
   toasts, empty states, skeleton/progress, no native message boxes for routine flow, keyboard shortcuts
   (Ctrl+K palette, Ctrl+F, Ctrl+E export), remembers window/theme/columns. 100k-row leads table via QAbstractTableModel
   with paged SQL (never load all rows), debounced search.
6. Never freeze UI: all scraping/sending on worker QThreads with signals; cancel/pause/resume everywhere.
7. Compliance features: suppression (do-not-contact) list, consent/source fields, contact log per lead, data export
   of one lead + delete-lead (GDPR/DPDP), opt-out keywords ("stop", "unsubscribe") noted for manual marking.

## Data model (new schema, migrations table `schema_version`)
leads(id INTEGER PK, place_url TEXT UNIQUE NULL, name, phone TEXT, phone_norm TEXT, email, website, instagram, address,
 city, niche, rating REAL NULL, reviews INTEGER NULL, score TEXT ('High'|'Medium'|'Low'), pipeline TEXT default 'New'
 ('New','Contacted','Replied','Won','Lost'), status TEXT default 'new' ('new','queued','sent','replied','optout','bad'),
 tags TEXT default '', notes TEXT default '', source TEXT, consent TEXT default '', created_at, updated_at, last_contacted)
 UNIQUE index on phone_norm WHERE phone_norm != ''  (dedupe key: phone_norm, else place_url, else name+city).
activity(id, lead_id, ts, kind, detail)   templates(id, name, channel('whatsapp'|'email'), subject, body)
suppression(id, phone_norm, email, reason, added_at)   searches(id, niche, city, started_at, finished_at, found, new_count, status)
outreach_queue(id, lead_id, channel, template_id, body, subject, scheduled_at, status('pending','sending','sent','failed','skipped'),
 error, sent_at, campaign_id)   campaigns(id, name, channel, template_id, created_at, status)
settings(key PRIMARY KEY, value)  saved_views(id, name, filters_json)

Rules: phone_norm = digits with country code (default country from settings, strip leading 0, handle spaces like
"089828 40562"). rating/reviews NULL when unknown (scoring must NOT treat NULL as 0). Scoring (configurable):
High = (no website) AND (rating IS NULL OR rating < threshold[default 4.0]) — with reviews>=N optional; Low = rating>=4.5
AND has website; else Medium.

## Module layout (package `leadgen/`, entry `python -m leadgen` and `leadgen/__main__.py`)
paths.py, config.py(settings kv wrapper), db/{connection.py,migrations.py,repo.py}, services/{phone.py, scoring.py,
importer.py (csv/xlsx/legacy), exporter.py (csv/xlsx), scraper.py (engine, no Qt), enrichment.py (site email finder,
robots-respecting), outreach.py (templates merge, suppression, limiter, queue runner logic, no Qt),
whatsapp.py (Qt facade + sender) + wa_baileys.py (engine manager, no Qt) + wa_engine/ (Node sidecar), email_auth.py (google oauth + smtp accounts), email_sender.py, scheduler.py},
ui/{theme.py, widgets/*, main_window.py, pages/{dashboard,search,leads,outreach,campaigns,settings,wizard}.py},
workers.py (QThread wrappers), resources/(icons svg, fonts), tests/, build/{LeadGen.spec, build.ps1}.

## Scraper engine (services/scraper.py) — reuse logic from C:/Users/arjbo/GoogleMapScraper/main.py
Port `create_driver`, `collect_links`, `extract_details` (selectors: div[role=feed]; h1; div.F7nice rating aria-labels
"stars"/"reviews"; div[aria-label*="Information for"] with button[data-item-id=address], a[data-item-id=authority],
button[aria-label*=Phone]). Refactor to a class `MapsScraper(callbacks)` with: progress/log/lead callbacks, cancel/pause
events, headless option, per-search dedupe against DB (skip place_urls already stored), random delays (2-4s),
resume-safe (insert each lead into DB immediately), grid/area splitting is NOT required for Maps scrolling.
Auto-detect Chrome; Selenium Manager fetches chromedriver; friendly error if Chrome missing.
Search input: niche list x city list => queries "niche in city" URL `https://www.google.com/maps/search/<query>`.

## Milestones (each: implement -> tests -> review)
A Foundation: paths, db+migrations, repo, phone, scoring, importer/exporter, legacy import, tests.
B Scraper engine + enrichment + tests (unit for parsing with saved HTML fixtures; live smoke optional).
C UI shell+theme+Leads+Dashboard+Search+Settings+wizard (works with A/B through repo/services; use offscreen render tests).
D WhatsApp session + sender + queue runner.   E Email auth (Google OAuth + SMTP) + sender.
F Outreach page (templates editor, compose, queue view, limits) + Campaigns kanban + scheduler.
G Packaging (PyInstaller onedir), portable verification (clean-data run), README, final QA with screenshots.

## Milestone O — Outreach hardening, multi-account, privacy (owner priority: "crucial, no fault")
Owner request: outreach sends a SET NUMBER of messages automatically via WhatsApp and Email; there must be no fault; users can
switch between accounts, log out, and even save MULTIPLE WhatsApp sessions and multiple email accounts; the outreach section must
state that all data is stored locally and nothing is kept by us.

1. Run control: "Send next N messages" (batch size) plus the daily cap; a pre-flight check dialog before every run (account connected,
   N, per-account caps, estimated duration with delays, first 3 merged messages, skip counts) needing an explicit "Start".
2. NEVER double-send. Mark queue item 'sending' (durable, with attempt id) BEFORE the send call; on a crash/restart an item found in
   'sending' becomes 'needs_review' (never auto-retried) and is shown to the user. Global contact history: don't message the same
   phone/email again within a configurable window (default 30 days) across ALL projects and accounts unless the user overrides.
3. Fail safe and loud: verify each WhatsApp send (outgoing bubble confirmed) and each email (provider accepted); classify errors;
   auto-pause on consecutive failures, on session logout/QR reappearing, on send-confirm timeouts, on rate-limit/bounce signals;
   desktop notification + persistent banner explaining why it paused; one-click resume after fixing. Every send/skip/failure is
   written to the activity log and an exportable send log. Runner survives app restart (state in DB) and resumes only on user action
   (or the opt-in scheduler).
4. Multi-account WhatsApp: accounts registry (`whatsapp_accounts`: id, label, phone if detectable, created_at, last_connected,
   status, daily_cap override); each account has its OWN Baileys auth dir `data/wa_accounts/<id>/` (several sockets can be connected at once). UI: list of
   saved accounts with status pill, "Add account" (new auth dir -> QR / pairing code), "Set active" (used for manual/test sends; others stay connected), "Log out"/"Remove" (deletes only that account's auth dir, with confirm), rename. Campaign option: single account OR rotate
   round-robin across selected accounts with per-account daily caps/warm-up tracked separately. (A WhatsApp Web browser login cannot be migrated to the new engine: re-link once by QR.)
5. Multi-account Email: same pattern on top of email_auth (multiple Google/SMTP accounts, per-account daily caps, default account,
   switch, sign out/remove, needs_reauth state, optional rotation). Secrets stay in Windows Credential Manager (keyring).
6. Privacy panel (top of Outreach section + Settings > About): plain-language notice — "Everything is stored locally on this
   computer (leads, messages, projects, accounts, settings) in the LeadGen data folder. LeadGen has no servers, no user account, no
   analytics or tracking, and we never receive, keep or sell your data. Data leaves your computer only when YOU search Google Maps
   or send messages through your own WhatsApp/email accounts. Email passwords/tokens are kept in Windows Credential Manager.
   WhatsApp login sessions are saved inside the data folder — never share or zip that folder." The app must actually match this
   claim: no telemetry, no crash-report uploads, no update pings unless the user opts in (verify by auditing all network calls
   and listing them in docs/PRIVACY.md).
7. Honest limits shown in UI and README: WhatsApp Web automation can be restricted by WhatsApp and can break when WhatsApp changes
   its page; email providers cap sending; the app is engineered to fail safe, not to guarantee delivery.
8. Tests: crash-recovery ('sending' -> needs_review, no resend), contact-history window, rotation and per-account caps with fakes,
   auto-pause triggers, account registry/migration, log-out clears only that profile, privacy audit test (grep for outbound network
   calls in the codebase against an allow-list), pre-flight numbers.

### Milestone O additions (owner request)
9. MESSAGING STATUS PANEL (top of Outreach page, also a compact widget on Dashboard): live counters Sent / Failed / Queued /
   Skipped / Needs review for Today, This week, All time; per channel (WhatsApp/Email), per account, per campaign, per project;
   success rate; today vs daily cap per account; a small sent-per-day chart; the last 10 failures with plain-language reasons and a
   "Retry"/"Review" action; current runner state line. Data comes from outreach_queue + activity (no new tracking).
10. TASK SCHEDULER (cron-like, `leadgen/services/scheduler.py` extended; UI page/section "Schedules" under Outreach): create schedules
   such as "send X messages at HH:MM on these weekdays" for a chosen channel + account(s) (or rotate) + project + campaign + template.
   Friendly UI (time picker, weekday chips, one-off date/time, count X, delay window) PLUS an optional advanced cron-expression field
   (5-field, validated, with a "next 5 runs" preview). Local time zone. Per schedule: enabled toggle, max messages per run, quiet-hours
   respected, missed-run policy (run late within a grace window, or skip), "run now", run history (started, sent, failed, skipped,
   reason). Each run does the same pre-flight safety checks and never-double-send rules as a manual run and pauses loudly on faults.
   Honest limitation shown in UI: schedules only run while LeadGen is open (offer "Keep running in system tray" and optional "Start
   with Windows" toggle, both opt-in).
11. LEAD SOURCE MODES for a manual queue add and for schedules: (a) "Selected leads" (manual), (b) "Only fresh leads" — leads never
   contacted (no sent/failed-after-send record, not currently queued, not opted out, has phone/email for the channel), in
   the chosen project and filters (score/city/tag), ordered by score then newest, (c) "Random fresh leads" — random sample of N
   from the fresh set (seedable for tests), (d) "From campaign/queue". Always excludes suppressed leads.
12. ALREADY-OUTREACHED WARNING DIALOG when adding leads to the queue manually (and for any schedule preview): if any chosen lead was
   already contacted (any channel, any project, any account, within history), show a styled dialog: "We've already reached out to N of
   these M leads. Are you sure you want to proceed again?" with a table of those leads (checkbox, name, phone/email, channel,
   last contacted date, account, campaign) — checkbox means "remove from this queue"; all pre-checked by default (safe default);
   buttons: Select all, Clear all, per-row toggling, plus actions "Remove selected & continue", "Keep all & send again", "Cancel";
   live count of how many will be added. Applies the contact-history window from item 2 as the definition of "already contacted"
   but the dialog lists ALL prior contact regardless of the window, showing how long ago.

## Milestone L - Licensing (owner request)
Design and honest limits: `docs/LICENSING.md`; wire contract: `docs/LICENSE_API.md` (shared by the client, the production
Cloudflare Worker + D1 server and the offline reference server).
1. Keys `LGEN-XXXX-XXXX-XXXX-XXXX-CCCC` (80 random bits + checksum), server stores only HMAC-SHA256 hashes. Plans `week` (7 d),
   `year` (365 d), `lifetime`; the term starts at first activation. Single redemption bound to the first machine; only an admin
   reset frees it (audit-logged, term clock kept). Optional `redeem_by` on unredeemed keys.
2. Machine fingerprint (MachineGuid, CPU id, disk serial, baseboard/UUID; salted SHA-256; fuzzy match >= 2 components).
3. Server returns Ed25519-signed tokens (7-day offline grace) carrying plan, term end, features and the `engine_key`; heartbeat at
   launch and about every 6 h also delivers announcements and release/update info (mandatory-update aware).
4. Client `leadgen/licensing/` (no UI): fingerprint, token verify, DPAPI store + clock-rollback guard, activate/refresh/status,
   background refresher, `guard` (`require_license`, `is_licensed`, `feature_enabled`, `checkpoint`, `@licensed`), integrity
   manifest self-check, protected WhatsApp-engine payload (`unlock_engine`), optional counts-only usage stats
   (`share_usage_stats`, default ON, disclosed), announcements/update info.
5. Build: `build/prepare_protected_engine.py`, `build/make_manifest.py`, `build/compile_notes.md` (Nuitka plan, not run).
6. Privacy: the app is NOT "no servers": licensing traffic is documented with exact wording in `docs/LICENSING.md` section 7.
7. Tests: `tests/test_licensing_server.py`, `tests/test_licensing_client.py`, `tests/test_licensing_e2e.py` (real localhost
   server + admin CLI). UI wiring at app startup, production hosting and the Nuitka build remain to do.
