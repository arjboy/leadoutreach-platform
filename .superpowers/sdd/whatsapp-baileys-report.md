# WhatsApp Baileys engine - report

Replaced the QtWebEngine WhatsApp Web sender with a Node/Baileys sidecar (leadgen/wa_engine), Python manager
(services/wa_baileys.py), Qt facade (services/whatsapp.py), migration v3 (`whatsapp_accounts`), native multi-account panel.
QtWebEngine and all legacy code/tests removed.

Commits: 86e9bd0 (sidecar), 1fc3ee6 (manager, registry, migration), a716d00 (facade, panel, tests, QtWebEngine removal),
plus a final docs/packaging commit.

Real smoke (network, no pairing): bridge started in 1.3 s, /health median 2.5 ms (max 26 ms), connect -> QR in 1.6 s
(277-char QR string, rendered PNG checked visually), idle RSS about 115 MB (Node 24), process gone after stop().

Behaviour changes: `not_on_whatsapp` added to the runner's NON_FATAL_ERRORS (does not count toward stop-after-failures;
the lead is not marked bad). Old browser login cannot migrate: re-link by QR once.

Unverified: real pairing, session persistence across restart, real delivery/receipts, onWhatsApp on real numbers,
inbox/reply detection, restriction behaviour, two real accounts. See docs/WHATSAPP_ENGINE.md.
