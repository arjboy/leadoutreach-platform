# Milestone O - Outreach hardening (report)

## What shipped
- **Safety core** (`services/outreach.py`, `accounts.py`, `preflight.py`, migration v4): durable `sending` marker (attempt id + account)
  before every send; startup crash recovery `sending -> needs_review` (never retried, counts toward caps, blocks duplicates);
  `contact_history` (by phone/email, any project/account, survives lead deletion), window default 30 days enforced at enqueue AND
  in the runner (explicit per-item override); per-account caps + warm-up; round-robin rotation (skips capped/paused/disconnected);
  auto-pause with reason codes (consecutive failures, rate limit/quota, ack timeout -> needs_review, logged out, auth, bounce streak,
  no usable account, unexpected exception / DB error) persisted in `runner.state.<channel>`; "send next N"; pre-flight report;
  CSV send log; email per-account caps + rotation. `SendError(str)` carries machine code + "may have been delivered".
- **Lead sources** (`lead_sources.py`): selected / fresh / random_fresh (seedable) / from_campaign, `verify_leads` (`wa_verified`).
- **Scheduler** (`cron.py`, `scheduler.py`, `schedule_exec.py`): 5-field cron (lists, ranges, steps, names, macros, Vixie dom/dow),
  weekly / one-off / cron schedules, at-most-once, missed-run policy (run late within grace / skip), history, run now, same guarded runner.
- **UI**: privacy panel + honest limits (Outreach, Settings > About), messaging status panel (+ Dashboard widget), needs-review and
  paused banners (one-click resume via pre-flight), pre-flight dialog, already-outreached warning dialog, account chips
  (switch/log out/remove/rotate), Schedules section (editor, cron preview, history), tray + Start-with-Windows opt-ins, contact-history
  window setting, typing mode selector (off/fast/natural) + test-send timing breakdown.
- **Privacy**: pinned WhatsApp Web version (`wa_version.json`); GitHub lookup only as explicit fallback (button) or opt-in auto
  fallback on 405; Selenium Manager's plausible.io stats disabled (`SE_AVOID_STATS`); `docs/PRIVACY.md` + `tests/test_privacy_audit.py`.
- **App**: `LEADGEN_CHANNEL=dev` skips the license gate; release channel runs `licensing.guard.require_license()` at startup (fails closed).

## Findings
- Real WhatsApp rejected the previously bundled version (405); the pinned value was refreshed (1043857760) and verified to reach the QR state
  with no GitHub request. The fallback path also verified live.
- `leadgen/licensing` (heartbeat, usage counters, `SHARE_USAGE_DEFAULT = True`) contradicts the "no servers / no tracking" panel text once
  wired for release. PRIVACY.md now discloses it; the panel wording needs an owner decision before a release build.
- `enrichment.py` is not called by any screen (documented).

## Unverified against real services
WhatsApp: QR/pairing, real delivery + ack, `onWhatsApp` on real numbers, 405 auto-fallback in the wild, restriction behaviour, two real
numbers. Google: OAuth sign-in, Gmail API sends/quota/bounce codes, token refresh. Licensing server round-trip. Tray notifications and the
HKCU Run key on a real desktop (logic tested with a fake registry / offscreen).
