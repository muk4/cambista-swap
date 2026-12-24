ALTER TABLE chain_state ADD COLUMN silent_since timestamptz;
ALTER TABLE chain_state ADD COLUMN down_since timestamptz;
