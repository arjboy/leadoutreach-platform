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
| Landing | `/` | ✅ Rebuilt to the 12-section homepage plan (nav, hero, Find/Reach/Market/Grow, AI assistant, lead→customer, workflows canvas, content+ads, analytics, why, pricing, final CTA, footer). Hero is a **real screenshot of our own dashboard** (`public/app-preview.jpg` + `app-preview-mobile.jpg`) of a seeded sample workspace ("John Doe"), floating and tilting with the cursor (reduced-motion/touch respected). Every mock is labelled sample/illustrative; unbuilt capabilities carry a "Soon"/"Drafts" tag; pricing is pulled live from `/api/plans`. Original notes: | Hero (headline, subhead, dual CTA), bento feature grid (6 cards: Lead discovery, CRM, Outreach, AI assistant, Content studio, Analytics), 4-step "how it works", final CTA, footer |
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

## Billing / Payment (Razorpay)

Provider chosen: **Razorpay** (Stripe may be added later). Built, but **cannot charge anyone until you configure it** — with no keys, checkout reports "not available" and nothing else changes.

- Amounts live in Razorpay's own plans. In the admin panel each plan gets a **Razorpay plan id** and **billing cycles** (Razorpay's `total_count`); a plan without both isn't checkout-ready (`checkout_ready` on `GET /api/plans`). No prices are hardcoded anywhere.
- `POST /api/workspaces/:id/billing/checkout` (owner/admin) creates a Razorpay *subscription* and stores its id; it never activates anything. `/confirm` verifies Razorpay's checkout-callback signature for UX only.
- **Only `POST /api/webhooks/razorpay` activates a plan**: HMAC-SHA256 signature over the raw body, idempotent on event id, matched strictly on the stored subscription id (client-supplied notes are ignored). Events map to `active` / `past_due` / `cancelled` / `expired`.
- Secrets to set (`wrangler secret put`): `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`; point a Razorpay webhook at `https://<api>/api/webhooks/razorpay` for the `subscription.*` events. **Not yet exercised against real Razorpay** (test-mode run still needed) — the signature/activation logic is covered by unit tests only.
- Pricing page opens Razorpay Checkout for a checkout-ready plan and polls until the webhook has activated the workspace. Billing tab in Settings shows plan/usage and cancel-at-cycle-end.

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

## Layer B — The app (the "OS"), behind login + onboarding + subscription

Functional pages exist for every area below; **visual design is intentionally minimal** (owner is designing the UI). Every workspace route is membership-gated; features an admin has *defined* are enforced via plan/override, undefined ones are open (`featureAllowed` / `meterIfConfigured` — the admin panel is the only place that turns enforcement on).

| Page | Route | Status | What's real |
|---|---|---|---|
| Home | `/dashboard` | ✅ | AI hero input is still a preview (not wired — use AI Assistant) |
| AI Assistant | `/assistant` | ✅ | Chat over the workspace's **own** provider key (Anthropic/OpenAI); persisted per user; business profile + brand tone in the system prompt; metered on `ai_requests` if the admin defined it (refunded on provider failure). Advises/drafts only — takes no actions |
| Leads / Lead detail | `/leads`, `/leads/:id` | ✅ | |
| CRM | `/crm` | ✅ | Pipeline board with stage moves |
| Outreach | `/outreach` | ✅ | Email sequences (steps, delays, `{{name}}` etc.), enrollment, message log, run-now + 15‑min cron. **Sends nothing unless `RESEND_API_KEY`+`FROM_EMAIL` are set** — otherwise reports "not configured" and logs/advances nothing. Stops on reply/engagement. No unsubscribe/compliance footer yet — needed before real cold-email volume |
| Workflows | `/workflows`, `/workflows/:id` | ✅ | React Flow editor; nodes: trigger, create task, set pipeline, add note, enroll in sequence, condition (yes/no), AI note. Manual run on a lead + `lead_created` trigger (manual create only, not CSV import). "Build with AI" drafts a validated graph from a description (your AI key); run history |
| Campaigns | `/campaigns` | ✅ | Records (name/objective/status/notes); not yet linked to sequences in the UI (API supports `sequence_id`) |
| Content | `/content` | ✅ | Library + AI copy generator (your key) |
| Media | `/media` | ✅ | Link library only — direct upload needs an R2 bucket (not provisioned) |
| Social / Ads | `/social`, `/ads` | ✅ drafts | Planning/drafts only. **No publishing** — needs each network's developer approval |
| Analytics / Attribution | `/analytics`, `/attribution` | ✅ | Real queries only: pipeline, sources, niches, cities, leads/day, tasks, outreach outcomes, per-sequence enrolled→engaged→won |
| Integrations | `/integrations` | ✅ | Honest status: email, AI key; WhatsApp/social/ads shown as unavailable with reasons |
| Desktop App | `/desktop` | ✅ | Link out to the desktop product's own site (licensing untouched) |
| Settings | `/settings` | ✅ | Account (name/password), Business profile, Brand, AI keys (encrypted), Notifications (stored only — nothing is sent), Team (add *existing* users; no invite emails), Billing/usage |
| Forgot / reset / verify email | `/forgot-password`, `/reset-password`, `/verify-email` | ✅ | Emails can't actually be delivered until an email provider is configured |

### Server configuration checklist (nothing below is set by the code)

| Secret / var | Effect if unset |
|---|---|
| `KEY_ENCRYPTION_SECRET` | AI keys can't be stored (refused, never plaintext) |
| `RESEND_API_KEY` + `FROM_EMAIL` | No emails: outreach, verification, password reset |
| `RAZORPAY_KEY_ID/_SECRET/_WEBHOOK_SECRET` | No online checkout |
| `BOOTSTRAP_ADMIN_TOKEN` | (already set) first-admin promotion |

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
| Overview | `/admin/overview` | ✅ | User/workspace/lead counts, workspaces by subscription status |
| Users | `/admin/users` | ✅ | Search; super_admin can change roles (never their own) |
| AI providers / Integrations health / Feature flags / Support tickets / System settings | — | ⬜ | Not started |

**Access control:** `users.role` (`user`/`admin`/`super_admin`); one-time token-gated bootstrap promotes the first admin (`platform-api/src/rbac.ts`).

---

## What's already decided (don't relitigate while designing)

- **Design tokens** (`platform-web/src/index.css`): near-black `#08090b` / `#0d0f12` / `#12151a` dark base, warm off-white `#f8f9fb` light base (not an inversion), one accent gold `#e8a33d` (`#b9791f` in light mode), Hanken Grotesk typeface, thin 1px borders (no shadows), restrained glow only on the AI input.
- **Two visual layers**: marketing (Landing/Pricing/etc.) can be bold/bento/cinematic; the app itself stays dense and functional.
- **Sidebar nav structure** (`AppShell.tsx`) already reflects the intended full nav — Overview, AI Assistant, Leads/CRM/Outreach, Campaigns/Ads/Social/Content, Analytics/Attribution, Desktop App/Integrations/Settings. Unbuilt items show as visibly disabled ("Not built yet"), never as dead or fake links.
- **Multi-tenancy**: every workspace-scoped API route requires `requireWorkspaceMember` — this is load-bearing security, not something to route around from the frontend.

---

## Responsive

Landing, auth, onboarding, pricing, the app and the admin panel were checked at 320 / 390 / 768px on ~30 routes with no horizontal overflow. On ≤860px the sidebar becomes a slide-in drawer (menu button in a top bar), tables scroll horizontally inside their container, and grids stack. The hero uses the mobile dashboard screenshot on ≤700px.

Regenerating the hero screenshots: seed a demo workspace locally, then screenshot `/dashboard` at 1360×860 (desktop) and 390×780 @3x (mobile). The dashboard numbers come from the real `/analytics` endpoint over the seeded rows.
