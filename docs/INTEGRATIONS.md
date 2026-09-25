# Connecting your store to LeadOutreach licensing

When a customer buys, your store calls the license server. The server maps the purchased SKU to a
plan, creates the license key(s), and e-mails them to the customer. Refunds and cancellations revoke
the keys. Nothing is enabled until you set a secret, so you can set this up at your own pace.

Base URL used below: `https://<your-worker>.workers.dev` (your license server; the dashboard's
**Integrations** page shows the exact URL for every provider with a Copy button).

## 0. One-time setup (all providers)

1. **Plans.** Dashboard, **Plans**: edit or create the plan templates (term, limits, features).
2. **SKUs.** Dashboard, **Integrations**, "SKU to plan mapping": add the SKU exactly as your store
   shows it (case-insensitive) and pick the plan. "Keys per unit" is for bundles (a 3-pack SKU with 3
   keys per unit). An order with two units of that SKU issues 2 x 3 keys. An unknown SKU is stored as
   **unmapped** (visible on the Orders page, no key issued, the store still gets a 200) so nothing is lost:
   add the mapping and handle that order by hand.
3. **E-mail.** Keys are e-mailed through Resend when `RESEND_API_KEY` and `FROM_EMAIL` are set (see
   `docs/EMAIL_SETUP.md`); `SUPPORT_EMAIL` and `DOWNLOAD_URL` appear in the e-mail. Without a provider the
   order is stored with "not sent: no provider" and the **Orders** page has **Copy email** (shows the
   ready e-mail with the key) and **Mark sent**. The key is held (encrypted) only until you mark it sent
   or it is e-mailed, and is purged after 30 days.
4. **Secret.** Set the secret for the provider you use (from the `license-worker` folder):
   ```
   npx wrangler secret put SHOPIFY_WEBHOOK_SECRET
   ```
   Names: `WEBHOOK_SECRET` (generic), `SHOPIFY_WEBHOOK_SECRET`, `WOOCOMMERCE_WEBHOOK_SECRET`,
   `STRIPE_WEBHOOK_SECRET`, `RAZORPAY_WEBHOOK_SECRET`. The dashboard shows **enabled** once it exists.
5. **Test.** Dashboard, Integrations, **Send test order**: runs a signed test purchase through the real
   pipeline (marked test, no e-mail, test keys deleted right after) and tells you what would be issued.
   Then do one real (or the store's own test-mode) purchase and check the Orders page.

Setting `AUTO_REVOKE_ON_REFUND` to `false` (a plain variable in `wrangler.jsonc`) keeps keys active on
refund/cancel; the order is still marked refunded. Default: keys are revoked.

Guarantees: each order is processed once (retries and duplicate deliveries never issue extra keys);
signatures are checked in constant time; bodies are limited to 256 KB and requests are rate limited; raw
bodies and keys are never logged or stored (only a SHA-256 of the body). Return codes: `200` handled
(including duplicates, unmapped and ignored events), `401` bad signature or stale timestamp,
`404` provider not enabled, `413` too large, `429` rate limited, `500` internal error (the store retries).

## Shopify

1. Shopify admin, **Settings, Notifications, Webhooks, Create webhook**.
2. Event **Order payment** (`orders/paid`), format **JSON**, URL `https://<worker>/v1/integrations/shopify`.
   Repeat for **Order cancellation** (`orders/cancelled`) and, for refunds, **Order update**
   (`orders/updated`; only a fully refunded order is acted on).
3. Shopify shows a **signing secret** ("Your webhooks will be signed with ...") at the bottom of that page.
   Run `npx wrangler secret put SHOPIFY_WEBHOOK_SECRET` and paste it. (Apps created in the Partner
   dashboard use the app's client secret instead.)
4. Product SKUs: **Products, (variant), SKU** must match the SKUs you mapped.
5. Signature: header `X-Shopify-Hmac-Sha256` (base64 HMAC-SHA256 of the raw body). Used fields: `id`,
   `email`, `customer.first_name/last_name`, `line_items[].sku/quantity`, `total_price`, `currency`.

## WooCommerce

1. WordPress admin, **WooCommerce, Settings, Advanced, Webhooks, Add webhook**.
2. Name "LeadOutreach license", status **Active**, topic **Order updated**, delivery URL
   `https://<worker>/v1/integrations/woocommerce`, and a **Secret** (any long random string).
3. Run `npx wrangler secret put WOOCOMMERCE_WEBHOOK_SECRET` and paste the same secret.
4. Save. Woo sends a test ping (answered with 200 and ignored). Orders in **Processing** or **Completed**
   issue keys; **Refunded** or **Cancelled** revoke them; other statuses are ignored. Set each product's
   **SKU** (Inventory tab) to the mapped SKU.
5. Signature: header `X-WC-Webhook-Signature` (base64 HMAC-SHA256 of the raw body).

## Stripe

1. Stripe dashboard, **Developers, Webhooks, Add endpoint**, URL `https://<worker>/v1/integrations/stripe`.
2. Events: `checkout.session.completed` (also `checkout.session.async_payment_succeeded` if you accept
   delayed methods) and `charge.refunded`.
3. Copy the endpoint's **Signing secret** (`whsec_...`) and run `npx wrangler secret put STRIPE_WEBHOOK_SECRET`.
4. Tell the server which SKU was bought. Stripe does not include line items in the webhook, so set
   **metadata** on the Payment Link or Checkout Session: `sku` = your SKU (and optionally `quantity`).
   (In a Payment Link: **Advanced options, Metadata**.)
5. Signature: header `Stripe-Signature` (`t=...,v1=...`; HMAC-SHA256 of `t.body`, 5-minute tolerance).
   Refunds are matched through the payment intent; only full refunds revoke.

## Razorpay

1. Razorpay dashboard, **Settings, Webhooks, Add new webhook**, URL `https://<worker>/v1/integrations/razorpay`,
   set a **Secret**.
2. Events: `order.paid` (or `payment.captured`; both are handled and de-duplicated on the order id) and
   `payment.refunded`.
3. `npx wrangler secret put RAZORPAY_WEBHOOK_SECRET` with the same secret.
4. Put the SKU in the order's **notes** when creating the order/payment link: `{"sku": "PRO-1Y", "quantity": "1", "name": "Customer name"}`.
5. Signature: header `X-Razorpay-Signature` (hex HMAC-SHA256 of the raw body). Only full refunds revoke.

## Generic signed endpoint (Gumroad, Lemon Squeezy, Paddle, your own backend, Zapier/Make)

`POST https://<worker>/v1/integrations/order`, `Content-Type: application/json`.

Headers: `X-Timestamp` = current Unix time in seconds (must be within 5 minutes), `X-Signature` =
lowercase hex HMAC-SHA256 of the **raw request body** keyed with `WEBHOOK_SECRET`.
Set the secret with `npx wrangler secret put WEBHOOK_SECRET`.

```json
{
  "order_id": "1042",
  "event": "paid",
  "customer": { "name": "Ann Buyer", "email": "ann@example.com" },
  "items": [ { "sku": "PRO-1Y", "quantity": 1 } ],
  "amount": "49.00",
  "currency": "USD"
}
```

`event` is `paid` (default), `refunded` or `cancelled` (send the same `order_id`). Shortcut for one item:
`"sku": "PRO-1Y", "quantity": 1` at the top level. Example (Node):

```js
import { createHmac } from "node:crypto";
const raw = JSON.stringify(payload);
await fetch(url, { method: "POST", headers: { "content-type": "application/json",
  "x-timestamp": String(Math.floor(Date.now() / 1000)),
  "x-signature": createHmac("sha256", secret).update(raw).digest("hex") }, body: raw });
```

Gumroad has no HMAC signature on its pings, so it cannot call the endpoint directly: point Gumroad's
"Ping" at a Zapier/Make/Cloudflare relay that builds and signs the payload above.

## Testing checklist

* Dashboard Integrations shows the provider **enabled** and the exact URL.
* **Send test order** reports "Would issue N key(s)" with "Signature: verified".
* A store test purchase shows up on **Orders** as `paid` with the e-mail status; the customer mail arrives
  (or use Copy email).
* Sending the same order twice issues nothing new; a refund turns the order to `refunded` and its keys
  to `revoked`.
