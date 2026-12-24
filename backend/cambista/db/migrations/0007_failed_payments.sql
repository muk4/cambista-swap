ALTER TABLE payments ADD COLUMN attempts integer NOT NULL DEFAULT 0;
ALTER TABLE payments ADD COLUMN next_attempt_at timestamptz;
ALTER TABLE payments ADD COLUMN confirm_deadline timestamptz;
ALTER TABLE payment_txs ADD COLUMN answered_at timestamptz;
ALTER TABLE payment_txs ADD COLUMN refusals integer NOT NULL DEFAULT 0;
