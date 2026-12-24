CREATE TABLE faucet_claims (
    ip text NOT NULL UNIQUE,
    address text NOT NULL UNIQUE,
    asset text NOT NULL,
    payment_id bigint NOT NULL UNIQUE REFERENCES payments (id),
    created_at timestamptz NOT NULL
);
