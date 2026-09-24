# Email setup

LeadGen sends email two ways. Secrets (Google refresh token, SMTP app password) are stored only in the OS
keyring (service `LeadGen`). If the keyring is unavailable they are kept in memory for the session and you are
asked to sign in again next launch. They are never written to the data folder, the database or logs.

## Option A: SMTP with an app password (zero setup)

Works immediately, no Google Cloud project needed. In Settings > Email accounts > "Add SMTP account", pick a
preset and enter your address and an **app password** (not your normal password):

| Provider | Host | Port | Security |
|---|---|---|---|
| Gmail | smtp.gmail.com | 465 | SSL (needs 2-Step Verification + App password) |
| Outlook / Office 365 | smtp.office365.com | 587 | STARTTLS |
| Zoho | smtp.zoho.com | 465 | SSL |
| Yahoo | smtp.mail.yahoo.com | 465 | SSL |

"Test connection" logs in without sending anything. "Send test email to myself" sends one real message.

## Option B: Sign in with Google (Gmail API, `gmail.send` scope)

Needs an OAuth client. The app looks for `<data dir>/oauth_client.json`, then the bundled
`leadgen/resources/oauth_client.json`. See `leadgen/resources/oauth_client.example.json` for the shape.

Creating a client:
1. console.cloud.google.com > create/select a project.
2. APIs & Services > Library > enable **Gmail API**.
3. OAuth consent screen > External > add scopes `gmail.send`, `openid`, `userinfo.email` > add test users.
4. Credentials > Create credentials > OAuth client ID > **Desktop app** > download JSON.

### Two distribution paths

`gmail.send` is a **sensitive** scope. An OAuth app that Google has not verified is limited to 100 test users
and shows an "unverified app" warning screen at sign-in (users click Advanced > continue).

1. **Owner-provided client (public distribution):** the owner creates one OAuth client, bundles it as
   `leadgen/resources/oauth_client.json`, and submits the app to Google for verification (privacy policy,
   homepage, scope justification, demo video). After verification everyone can use "Sign in with Google" with
   no warning. Until then, only added test users (max 100) can sign in.
2. **Bring your own client / SMTP:** each user creates their own client (steps above) and drops the JSON in the
   data folder, or simply uses Option A. Both need no verification from the owner.

Test-mode refresh tokens for External apps in "Testing" status expire after 7 days; the app then marks the
account "Needs sign-in" and the user signs in again.

## Sending behaviour

- Defaults: 40 emails/day, random 20-60 s delay (constants in `services/email_sender.py`, applied by the runner).
- Every message has a plain-text opt-out line, a `List-Unsubscribe: <mailto:...>` header, Message-ID and Date.
- Refuses invalid addresses and addresses on the suppression list (fails closed if the check errors).
- Failures are classified into short messages: auth, quota/rate limit, recipient/bounce, network, TLS.

## Verification status

Automated tests use a local fake SMTP server and faked Google objects. A real Google sign-in and a real Gmail API
send have **not** been verified until an OAuth client JSON is supplied and someone signs in.
