ALTER TABLE deposits ADD COLUMN confirm_deadline timestamptz;
ALTER TABLE deposits ADD COLUMN answered_at timestamptz;
