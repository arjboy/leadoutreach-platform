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
3. WHATSAPP: in-app login. Embedded QtWebEngine view of https://web.whatsapp.com with a persistent profile stored
   in `data/wa_profile/`. User scans QR once; session persists. Outreach sends via the logged-in session
   (open chat by wa.me-style deep link inside the web view, insert text, click send), with: per-day cap (default 30),
   randomized delay 45-120s between messages, quiet hours, warm-up ramp option, stop on 3 consecutive failures,
   suppression-list check before every send, and a visible "session status" indicator (Not logged in / Connected).
   Show one-time honest notice: automating WhatsApp Web can get numbers restricted; use low volume.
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
whatsapp.py (QtWebEngine session+sender), email_auth.py (google oauth + smtp accounts), email_sender.py, scheduler.py},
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
