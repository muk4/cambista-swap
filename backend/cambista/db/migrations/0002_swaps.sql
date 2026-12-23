CREATE SEQUENCE deposit_indexes AS integer START WITH 1;

CREATE TABLE swaps (
    id uuid PRIMARY KEY,
    deposit_asset text NOT NULL,
    payout_asset text NOT NULL,
    rate_type text NOT NULL,
    status text NOT NULL,
    deposit_amount numeric NOT NULL CHECK (deposit_amount > 0),
    payout_amount numeric,
    rate numeric,
    payout_address text NOT NULL,
    refund_address text NOT NULL,
    deposit_index integer NOT NULL UNIQUE CHECK (deposit_index > 0),
    deposit_address text NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL
);

CREATE TABLE events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    swap_id uuid NOT NULL REFERENCES swaps (id),
    type text NOT NULL,
    data jsonb NOT NULL,
    created_at timestamptz NOT NULL
);

CREATE INDEX events_of_a_swap ON events (swap_id, id);
