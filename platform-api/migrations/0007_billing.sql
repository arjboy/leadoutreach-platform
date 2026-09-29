-- Razorpay billing. Amounts live in Razorpay's own plans; we only store the mapping the admin configures.
ALTER TABLE plans ADD COLUMN razorpay_plan_id TEXT;              -- admin-set; NULL = plan can't be checked out online
ALTER TABLE plans ADD COLUMN billing_cycles INTEGER;             -- admin-set total_count for the Razorpay subscription; NULL = not configured
ALTER TABLE workspace_subscriptions ADD COLUMN provider TEXT;    -- 'razorpay' | NULL (manual/admin-assigned)
ALTER TABLE workspace_subscriptions ADD COLUMN provider_subscription_id TEXT;
CREATE UNIQUE INDEX ux_sub_provider_id ON workspace_subscriptions(provider_subscription_id) WHERE provider_subscription_id IS NOT NULL;

-- Idempotency for webhook deliveries.
CREATE TABLE billing_events (
  id TEXT PRIMARY KEY,                  -- Razorpay event id (x-razorpay-event-id)
  event TEXT NOT NULL,
  received_at TEXT NOT NULL
);
