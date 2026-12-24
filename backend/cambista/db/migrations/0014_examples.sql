ALTER TABLE swaps ADD COLUMN is_example boolean NOT NULL DEFAULT false;

CREATE INDEX examples_by_day ON swaps (created_at) WHERE is_example;
