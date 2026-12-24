ALTER TABLE swaps ADD COLUMN reserved_amount numeric;
ALTER TABLE swaps ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();

UPDATE swaps SET created_at = events.created_at FROM events WHERE events.swap_id = swaps.id AND events.type = 'swap_created';

CREATE INDEX events_swap_completed ON events (created_at) WHERE type = 'swap_completed';
