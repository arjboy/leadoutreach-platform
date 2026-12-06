# WhatsApp engine

LeadGen sends WhatsApp messages through a small Node.js sidecar built on **Baileys** (an unofficial, open-source
WhatsApp Web protocol client) instead of driving a browser. It is much faster and does not depend on WhatsApp Web's
page layout.

## How it works
- `leadgen/wa_engine/bridge.js` is ONE process holding one WhatsApp socket per account. It listens on
  `127.0.0.1` on a random port; every request needs a bearer token generated per launch (passed by environment).
- `leadgen/services/wa_baileys.py` (no Qt) locates Node, starts/monitors/restarts the sidecar, and is the HTTP client
  (`connect`, `status`, `pair_code`, `logout`, `check`, `send`, `receipt`, `inbox`, `verify_numbers`).
- `leadgen/services/whatsapp.py` is the Qt facade: `WhatsAppSession` (accounts, status signals, async test sends) and
  `WhatsAppSender.send_fn(item, lead)` for the outreach runner. The runner still owns daily caps, delays, quiet
  hours and warm-up.
- Send flow: connected? -> is the number on WhatsApp (`check`; skipped instantly with `not_on_whatsapp` if not) ->
  human-like "typing..." delay (about 35-60 ms per character, 0.7-8 s, randomized) -> send (serialized per account)
  -> server answer. `ack` means the WhatsApp server accepted the message; delivery/read receipts are kept in memory
  and can be polled.
- Reconnect: backoff on connection loss, quick restart on code 515 (normal right after linking), no retry on 401
  (logged out) / 440 (replaced) / 403 (refused). The sidecar exits when LeadGen's pipe closes; LeadGen also kills the
  process tree on exit and (Windows) puts it in a kill-on-close job object, so no orphan `node.exe` is left.
- Node lookup order: `<app>/engine/node/node.exe` (packaged), `leadgen/wa_engine/node/node.exe`, `LEADGEN_NODE`,
  `node` on PATH. Build the portable folder with `build/prepare_engine.ps1` (about 120 MB, mostly `node.exe`).

## What is stored where
| What | Where |
|---|---|
| WhatsApp login per account (Baileys auth files) | `data/wa_accounts/<account id>/` |
| Account list (label, phone, status, daily cap) | SQLite table `whatsapp_accounts` |
| Engine log (no message text; phone numbers reduced to last 4 digits) | `data/logs/wa_engine.log` |
| Incoming replies (short text + metadata) | sidecar memory only, never written to disk by the engine |

Removing/logging out an account deletes only that account's auth folder. The engine talks only to WhatsApp's servers
(it presents a pinned WhatsApp Web version number; if WhatsApp rejects it, the engine reads the current number from WhatsApp's own site, web.whatsapp.com, remembers it in `data/wa_version_cache.json`, and reconnects by itself).

## Honest risk
This is an **unofficial** connection. WhatsApp can restrict or ban numbers that send many unsolicited messages, and
automation makes that more likely. Keep volume low (default 30/day, 45-120 s gaps), warm new numbers up (the warm-up
ramp), message only likely-interested businesses, honour every opt-out, and use a number you can afford to lose.

## Unverified until a real number is linked
Everything up to WhatsApp's QR code is verified against WhatsApp's real servers. NOT yet verified (needs the owner to
scan a QR with a real phone and send a real message): scanning/pairing itself (QR and phone-number code), that the
paired session survives an app restart, real message delivery and receipts, the `onWhatsApp` number check on real
numbers (notably Indian numbers and LID/PN mapping), reply detection (`/inbox`), rate-limit/restriction behaviour,
and multi-account use with two real numbers.
