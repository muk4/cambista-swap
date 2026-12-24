CREATE TABLE collections (
    swap_id uuid PRIMARY KEY REFERENCES swaps (id),
    payment_id bigint UNIQUE REFERENCES payments (id),
    tries integer NOT NULL DEFAULT 1,
    tried_at timestamptz NOT NULL
);
