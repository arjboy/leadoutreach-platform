# Google OAuth setup (owner guide)

This is a one-time job for the owner of LeadGen. It creates the Google "OAuth client" that lets customers use
**Sign in with Google** (Gmail API, send-only). Google's console layout and verification rules change, so treat the
menu names below as a guide and check Google's current documentation
(<https://support.google.com/cloud/answer/13463073> and the "OAuth app verification" pages) before submitting.

Customers who do not want any of this can always add an **SMTP account with an app password** (Gmail, Outlook,
Zoho, Yahoo or custom). It needs no Google Cloud project and no verification; see `docs/EMAIL_SETUP.md`.

## 1. Create the project

1. Go to <https://console.cloud.google.com> and sign in with the Google account that will own the app.
2. Click the project picker at the top > **New project**. Name it `LeadGen`. Click **Create**, then select it.

## 2. Enable the Gmail API

1. Menu > **APIs & Services** > **Library**.
2. Search for **Gmail API** > open it > **Enable**.

## 3. Configure the OAuth consent screen

1. Menu > **APIs & Services** > **OAuth consent screen** (in newer consoles: **Google Auth platform** > **Branding**,
   **Audience**, **Data Access**).
2. User type: **External**. Click **Create** / **Get started**.
3. App name `LeadGen`, user support email (your choice), developer contact email.
4. App homepage `https://<your-domain>/`, privacy policy `https://<your-domain>/privacy`, terms of service
   `https://<your-domain>/terms` (served by `license-worker/`; see step 7). Add the domain under **Authorized domains**.
5. Scopes > **Add or remove scopes**, add exactly:
   - `https://www.googleapis.com/auth/gmail.send`
   - `openid`
   - `https://www.googleapis.com/auth/userinfo.email`

   `gmail.send` is a **sensitive** scope (not a restricted one), so no paid security assessment is required, but it
   does need Google verification for public use.
6. Test users: add your own Gmail address and up to 99 more addresses (used while in Testing).
7. Save.

## 4. Create the OAuth client

1. Menu > **APIs & Services** > **Credentials** > **Create credentials** > **OAuth client ID**.
2. Application type: **Desktop app** (not "Web application"; LeadGen rejects web clients). Name it `LeadGen desktop`.
3. Click **Create**, then **Download JSON**.

## 5. Use the client file

- **Testing on your own machine:** open LeadGen > Email accounts > **Import OAuth client file...** and pick the JSON.
  It is validated and copied to `<data folder>\oauth_client.json`. Then click **Sign in with Google**.
- **Release builds:** save the JSON as `build\oauth_client.json` (it is gitignored and is never committed or put in a
  source zip). `build\build_portable.ps1` validates it (must be a Desktop client) and bundles it as
  `leadgen\resources\oauth_client.json`. Without the file the build still works, it just ships without Google sign-in.
- Desktop client secrets are not truly secret (Google documents this for installed apps), but still do not publish the
  file or paste it in tickets.

## 6. Publishing status: what to expect

| Status | Who can sign in | Notes |
|---|---|---|
| **Testing** | Only listed test users, max 100 | Refresh tokens expire after about 7 days, so accounts show "Needs sign-in" weekly. Fine for you, not for customers. |
| **In production, unverified** | Anyone, but Google caps new users at about 100 in total | Sign-in shows an "unverified app" warning (Advanced > Go to LeadGen). Tokens do not expire weekly. |
| **In production, verified** | Unlimited | No warning. Requires Google's review (step 7). |

Change status under **OAuth consent screen / Audience** > **Publish app**. Google's limits and wording change, so
confirm the current numbers on their page.

## 7. Verification checklist (for public distribution)

- [ ] **A domain you control.** Google requires the homepage and privacy policy to be on a domain you can prove
  ownership of (Search Console). `*.workers.dev` subdomains usually cannot be verified, so attach a custom domain to the
  Worker (Cloudflare: Workers > leadgen-license > Settings > Domains) and add it as an Authorized domain.
- [ ] **Homepage, `/privacy`, `/terms`** live on that domain. `license-worker/` already serves them; set the
  `SUPPORT_EMAIL` var in `wrangler.jsonc` (the pages fill it in at serve time) and deploy. Do not deploy from this doc's
  work alone; do it deliberately.
- [ ] **Scope justification.** Suggested text: "LeadGen is a desktop app that lets a user send outreach emails they
  compose from their own Gmail account. It uses gmail.send only to send those messages. It never reads the mailbox.
  Tokens are stored only on the user's computer in Windows Credential Manager and are never sent to our servers."
- [ ] **Demo video** (YouTube, unlisted is fine) showing: the full consent screen with the app name and scopes, the
  browser URL/client ID, the user signing in, then the send feature in LeadGen and the message arriving. Narrate why
  each scope is needed.
- [ ] **Branding**: app name, logo, and the privacy policy link must match what the video shows.
- [ ] Submit via the consent screen page. Expect email back-and-forth; timelines vary from a few days to several
  weeks. Answer reviewer questions promptly and do not change scopes mid-review.

## 8. If it does not work

Use SMTP app passwords (Option A in `docs/EMAIL_SETUP.md`), or have a technical customer create their own Desktop
client and use Import. Both need nothing from you.
