-- Customer-initiated deregistration with a limited number of transfers per key.
ALTER TABLE licenses ADD COLUMN transfers_remaining INTEGER NOT NULL DEFAULT 1;
ALTER TABLE licenses ADD COLUMN transfers_used INTEGER NOT NULL DEFAULT 0;
-- Week keys are single-machine trials: no transfers.
UPDATE licenses SET transfers_remaining = 0 WHERE plan = 'week';
