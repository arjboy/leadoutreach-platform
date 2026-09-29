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
| Pricing | `/pricing` | ✅ | Plan cards from public `GET /api/plans` (visible+active plans only; price, features, limits exactly as the admin configured them — nothing defaulted; empty state when none). CTA: signup when logged out; for a logged-in unsubscribed user the checkout button is disabled with an honest "not available yet" until a payment provider is chosen |
| Privacy | external | ✅ | Currently reused from the desktop app's site (`leadgen-license...workers.dev/privacy`) — written for the desktop product specifically ("Windows desktop software"), needs a platform-specific rewrite eventually |
| Terms | external | ✅ | Same caveat as Privacy |
| About | — | ⬜ | Not built. Optional — only add if there's real content (no fake team photos/bios) |
| Docs / Help | — | ⬜ | Not started. Listed in the original spec (getting-started, leads, CRM, outreach, AI assistant, billing, etc.) |
| Contact / Support | — | ⬜ | Not started |

---

## Layer B — Auth

| Page | Route | Status | Purpose / key elements |
|---|---|---|---|
| Sign up | `/signup` | ✅ | Name, email, password. Creates user + a workspace + session, then goes to `/onboarding`. |
| Log in | `/login` | ✅ | Email, password. Routes by state (see Routing logic): onboarding → pricing → dashboard. |
| Forgot password | — | 🔧 | Backend exists (`POST /api/auth/forgot-password`), no frontend page |
| Reset password | — | 🔧 | Backend exists (`POST /api/auth/reset-password`), no frontend page (needs a `?token=` landing page with a new-password form) |
| Verify email | — | 🔧 | Backend exists (`POST /api/auth/verify-email/request` + `/confirm`), no frontend page. Also: email *sending* isn't configured yet (no Resend key set) — verification currently can't actually reach a user's inbox |

---

## Onboarding

Runs once, right after signup, before pricing or the app. **Built and browser-verified.**

| Step | Status | Notes |
|---|---|---|
| Business name + industry | ✅ | `/onboarding` step 1; saved per step so a user can resume |
| Location + what they offer | ✅ | Step 2 |
| Goals | ✅ | Step 3, multi-select from a fixed UI vocabulary (leads/sales/bookings/brand awareness/retention/other). At least one required to finish |
| (Skippable) integrations/AI setup | ⬜ | Not built — nothing to connect yet |

Backend: `workspace_profiles` table (migration 0005); `GET/PUT /api/workspaces/:id/onboarding` (member-gated; only owner/admin may write); `onboarding_completed_at` is the single completion signal, surfaced as `onboardingCompleted` on each workspace in `/api/auth/me`. Finishing renames the workspace to the business name.

---

## Billing / Payment (new — not started)

Only shown to users who are logged in but **not subscribed** (see Routing logic).

| Page | Status | Notes |
|---|---|---|
| Choose plan / checkout | ⬜ | **Blocked on a decision: payment provider (Stripe vs Razorpay vs both).** Not built on purpose — nothing that charges real money until that's decided |
| Payment success | ⬜ | Confirms subscription activated, routes into onboarding or the app |
| Payment failed/cancelled | ⬜ | Clear reason, retry path |
| Billing settings | ⬜ | Part of Settings (below) — current plan, change plan, cancel, invoices |

**Backend needed:** checkout session creation, webhook receiver to verify payment and flip `workspace_subscriptions.status`, the payment provider's SDK. Nothing here should ever activate a plan from a frontend-reported "success" alone — only a verified server-side webhook.

---

## Routing logic (ties login/signup/onboarding/pricing/app together)

**Built and browser-verified.** `/api/auth/me` and `/login` return `role` on the user and, per workspace, `onboardingCompleted`, `subscription {status, planId}` and `subscribed` (true only for `trial`/`active`). Frontend guards live in `RequireAuth.tsx` (`RequireApp`, `RequireAdmin`) and `routing.ts`. Admins are exempt from the subscription gate (they operate the platform). Until a payment provider exists, the only way a workspace becomes subscribed is an admin assigning a plan + status in the admin panel.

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

## Admin panel

UI built over the existing tested `/api/admin/*` API (browser-verified end to end: create feature/metric/plan → grant → public pricing reflects it → assign to a workspace → user is routed into the app → audit entry recorded). Route guard `RequireAdmin` (server enforces `requireAdmin` independently). Entry point: "Admin panel" in the app sidebar, admins only.

| Page | Route | Status | Notes |
|---|---|---|---|
| Plans | `/admin/plans`, `/admin/plans/:id` | ✅ | Create/edit/delete; price is free text (blank = "Contact us"); per-plan feature grants (not granted / enabled / disabled) and limits (not granted / unlimited / N) |
| Features | `/admin/features` | ✅ | Define/deactivate/delete feature keys |
| Usage metrics | `/admin/usage-metrics` | ✅ | Define metered quantities, unit, reset period |
| Workspaces | `/admin/workspaces`, `/admin/workspaces/:id` | ✅ | List; per-workspace subscription (plan + status), feature/limit overrides, effective entitlements |
| Audit log | `/admin/audit` | ✅ | Paginated |
| Overview / dashboard | — | ⬜ | Needs new summary queries |
| Users | — | ⬜ | Needs a new `GET /api/admin/users` |
| AI providers / Integrations health / Feature flags / Support tickets / System settings | — | ⬜ | Not started |

**Access control:** `users.role` (`user`/`admin`/`super_admin`); one-time token-gated bootstrap promotes the first admin (`platform-api/src/rbac.ts`).

---

## What's already decided (don't relitigate while designing)

- **Design tokens** (`platform-web/src/index.css`): near-black `#08090b` / `#0d0f12` / `#12151a` dark base, warm off-white `#f8f9fb` light base (not an inversion), one accent gold `#e8a33d` (`#b9791f` in light mode), Hanken Grotesk typeface, thin 1px borders (no shadows), restrained glow only on the AI input.
- **Two visual layers**: marketing (Landing/Pricing/etc.) can be bold/bento/cinematic; the app itself stays dense and functional.
- **Sidebar nav structure** (`AppShell.tsx`) already reflects the intended full nav — Overview, AI Assistant, Leads/CRM/Outreach, Campaigns/Ads/Social/Content, Analytics/Attribution, Desktop App/Integrations/Settings. Unbuilt items show as visibly disabled ("Not built yet"), never as dead or fake links.
- **Multi-tenancy**: every workspace-scoped API route requires `requireWorkspaceMember` — this is load-bearing security, not something to route around from the frontend.
