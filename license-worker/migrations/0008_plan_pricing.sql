-- Admin-editable price shown on the public Pricing page. NULL = no price set yet ("Contact us").
ALTER TABLE plans ADD COLUMN price_display TEXT;
