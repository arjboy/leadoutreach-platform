# LeadOutreach web platform — full site architecture

Every page and feature area of the platform, organized by layer. Status legend:

- ✅ Built and live
- 🚧 Route exists, placeholder content only
- ⬜ Not started (design + build both needed)
- 🔧 Backend/API exists, no frontend yet

This is the reference to design against — routes and data are what they are; visuals are yours to do.

---

## Layer A — Public / Marketing site

No login required. This is the "cinematic, bento, expressive" layer — go bold here; the app itself (Layer B) stays restrained.

| Page | Route | Status | Purpose / key elements |
|---|---|---|---|
| Landing | `/` | ✅ | Hero (headline, subhead, dual CTA), bento feature grid (6 cards: Lead discovery, CRM, Outreach, AI assistant, Content studio, Analytics), 4-step "how it works", final CTA, footer |
| Pricing | `/pricing` | 🚧 | Needs: plan cards pulled from a new public `GET /api/plans` endpoint (doesn't exist yet — current `/api/admin/plans` is admin-only), price/features/limits per plan, CTA into signup or checkout depending on login state |
| Privacy | external | ✅ | Currently reused from the desktop app's site (`leadgen-license...workers.dev/privacy`) — written for the desktop product specifically ("Windows desktop software"), needs a platform-specific rewrite eventually |
| Terms | external | ✅ | Same caveat as Privacy |
| About | — | ⬜ | Not built. Optional — only add if there's real content (no fake team photos/bios) |
| Docs / Help | — | ⬜ | Not started. Listed in the original spec (getting-started, leads, CRM, outreach, AI assistant, billing, etc.) |
| Contact / Support | — | ⬜ | Not started |

---

## Layer B — Auth

| Page | Route | Status | Purpose / key elements |
|---|---|---|---|
| Sign up | `/signup` | ✅ | Name, email, password. Creates user + a workspace + session. |
| Log in | `/login` | ✅ | Email, password. Routes to `/dashboard` on success today — **needs the subscribed-vs-not branch you asked for** (see Routing logic below). |
| Forgot password | — | 🔧 | Backend exists (`POST /api/auth/forgot-password`), no frontend page |
| Reset password | — | 🔧 | Backend exists (`POST /api/auth/reset-password`), no frontend page (needs a `?token=` landing page with a new-password form) |
| Verify email | — | 🔧 | Backend exists (`POST /api/auth/verify-email/request` + `/confirm`), no frontend page. Also: email *sending* isn't configured yet (no Resend key set) — verification currently can't actually reach a user's inbox |

---

## Onboarding (new — not started)

Per your instruction: ask about the user/business before dropping them into the app. Runs once, right after signup, before the app or pricing.

| Step | Status | Notes |
|---|---|---|
| Business profile | ⬜ | Business name, industry, location, what they sell/offer — needs new backend fields (likely on `workspaces`, or a new `workspace_profile` table) |
| Goals | ⬜ | What they're trying to achieve (leads, sales, bookings — matches the "marketing goals" concept from the spec) |
| (Skippable) integrations/AI setup | ⬜ | Spec allows skipping — don't force every step |

**Backend needed:** new table or columns to store the answers, plus an `onboarding_completed_at` flag on the workspace so the routing logic (below) knows whether to show onboarding again.

---

## Billing / Payment (new — not started)

Only shown to users who are logged in but **not subscribed** (see Routing logic).

| Page | Status | Notes |
|---|---|---|
| Choose plan / checkout | ⬜ | Needs a real payment provider decision (Stripe vs Razorpay vs both — not decided yet) before this can charge anyone for real |
| Payment success | ⬜ | Confirms subscription activated, routes into onboarding or the app |
| Payment failed/cancelled | ⬜ | Clear reason, retry path |
| Billing settings | ⬜ | Part of Settings (below) — current plan, change plan, cancel, invoices |

**Backend needed:** checkout session creation, webhook receiver to verify payment and flip `workspace_subscriptions.status`, the payment provider's SDK. Nothing here should ever activate a plan from a frontend-reported "success" alone — only a verified server-side webhook.

---

## Routing logic (ties login/signup/onboarding/pricing/app together)

This is the exact behavior you described — not built yet, needs both backend (a "subscribed" signal on `/api/auth/me`) and frontend (redirect logic):

```
Sign up / Log in
      ↓
Onboarding completed?
   NO → Onboarding wizard
  YES ↓
Workspace subscription active or trialing?
  NO  → Pricing → Checkout → Payment success → (back to this check)
  YES → straight into the app (/dashboard)
```

---

## Layer B — The app (the "OS"), behind login + subscription

Restrained, functional, high information density — per your earlier "UI later" instruction, most of these are backend-first when built.

| Page | Route | Status | Purpose |
|---|---|---|---|
| Home / AI hero | `/dashboard` | ✅ | Greeting, AI command input (not yet wired to a real AI backend), quick actions, usage stat row (currently honest zeros) |
| Leads | `/leads` | ✅ | List, filter, search, CSV import, add lead |
| Lead detail | `/leads/:id` | ✅ | Full fields, pipeline, notes, tasks, activity feed |
| AI Assistant | — | ⬜ | Dedicated full-page chat/command surface (the home hero is a preview of this, not a replacement) — depends on AI infra existing first |
| Outreach / Sequences | — | ⬜ | Next planned phase — email/WhatsApp automation on top of Leads |
| Campaigns | — | ⬜ | Not started |
| Content Studio | — | ⬜ | Not started |
| Media Library | — | ⬜ | Not started |
| Social | — | ⬜ | Not started — remember: real publishing needs each platform's developer approval, which needs a live domain + privacy policy first |
| Ads | — | ⬜ | Not started — same external-approval caveat |
| Analytics | — | ⬜ | Not started. Must show real numbers only — the CRM/Leads data already gives a real starting point (lead counts, pipeline stages) |
| Integrations | — | ⬜ | Not started (connect email/WhatsApp/social/ad accounts) |
| Desktop App | — | ⬜ | Not started — license status, download links (the desktop app already has a real download page at the license-worker site, this would surface that inside the platform instead) |
| Usage | — | ⬜ | Not started — would render `resolveEntitlements()` + usage against limits, once a real plan defines any |

### Settings (sub-area of the app)

| Section | Status | Notes |
|---|---|---|
| Account (name, email, password) | ⬜ | Not started |
| Workspace (business info, from onboarding) | ⬜ | Not started |
| Brand (logo, colors, tone — for future AI content generation) | ⬜ | Not started |
| AI / BYOK | ⬜ | Not started. The **desktop app already has a full BYOK implementation** (`leadgen/ai_keystore.py`, `leadgen/services/ai_providers.py`) — same design, needs its own TypeScript implementation for the web platform since it's a different runtime |
| Notifications | ⬜ | Not started |
| Billing | ⬜ | Not started (see Billing section above) |
| Team / members | ⬜ | `workspace_members` table already supports roles (owner/admin/member); no UI yet |

---

## Admin panel (full control — not started as UI; the API already exists)

Everything below already has a working, tested backend at `/api/admin/*` (Phase 6, commit history has the details) — **this entire section is UI work over an existing API**, not new backend, except where noted.

| Page | Status | Backend endpoint(s) | Notes |
|---|---|---|---|
| Overview / dashboard | ⬜ | — | New: needs summary queries (user count, workspace count, active subscriptions) — not built yet |
| Users | ⬜ | 🔧 none dedicated yet | Would need a `GET /api/admin/users` list endpoint — doesn't exist yet |
| Workspaces | ⬜ | 🔧 `GET /api/admin/workspaces` | List + `GET /:id/entitlements` for a support/debug view |
| Plans | ⬜ | 🔧 full CRUD exists | Create/edit plans, set features (on/off) and limits (number/unlimited/blocked) per plan |
| Features | ⬜ | 🔧 full CRUD exists | Admin defines feature keys here — nothing is hardcoded, this literally creates the rows other screens gate on |
| Usage metrics | ⬜ | 🔧 full CRUD exists | Same idea — admin defines metered quantities (e.g. `leads`, `ai_requests`) here |
| Workspace subscriptions | ⬜ | 🔧 `PUT /api/admin/workspaces/:id/subscription` | Assign/change a workspace's plan and status |
| Per-workspace overrides | ⬜ | 🔧 full CRUD exists | Support/exception handling — grant or block a specific feature/limit for one workspace without touching its plan |
| Audit log | ⬜ | 🔧 `GET /api/admin/audit` | Every admin mutation is already logged server-side — just needs a table UI |
| AI providers | — | ⬜ | Not started — platform-wide AI config (default provider/model), separate from per-user BYOK |
| Integrations health | — | ⬜ | Not started |
| Feature flags | — | ⬜ | Not started (distinct from per-plan features — these would be global kill-switches) |
| Support tickets | — | ⬜ | Not started |
| System settings | — | ⬜ | Not started |

**Access control:** already built — `users.role` (`user`/`admin`/`super_admin`), enforced server-side via `requireAdmin` middleware on every `/api/admin/*` route. A one-time bootstrap mechanism exists to promote the first admin (token-gated, dies the instant any admin exists) — details in `platform-api/src/rbac.ts`.

---

## What's already decided (don't relitigate while designing)

- **Design tokens** (`platform-web/src/index.css`): near-black `#08090b` / `#0d0f12` / `#12151a` dark base, warm off-white `#f8f9fb` light base (not an inversion), one accent gold `#e8a33d` (`#b9791f` in light mode), Hanken Grotesk typeface, thin 1px borders (no shadows), restrained glow only on the AI input.
- **Two visual layers**: marketing (Landing/Pricing/etc.) can be bold/bento/cinematic; the app itself stays dense and functional.
- **Sidebar nav structure** (`AppShell.tsx`) already reflects the intended full nav — Overview, AI Assistant, Leads/CRM/Outreach, Campaigns/Ads/Social/Content, Analytics/Attribution, Desktop App/Integrations/Settings. Unbuilt items show as visibly disabled ("Not built yet"), never as dead or fake links.
- **Multi-tenancy**: every workspace-scoped API route requires `requireWorkspaceMember` — this is load-bearing security, not something to route around from the frontend.

<!-- Workers Builds Git integration test marker: 2026-09-29T10:18:09Z -->
<!-- Workers Builds live-test: 2026-09-29T10:45:51Z -->
