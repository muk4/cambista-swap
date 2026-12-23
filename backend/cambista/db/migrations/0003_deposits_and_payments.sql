ALTER TABLE swaps ADD COLUMN fee numeric;

CREATE TABLE chain_state (
    asset text PRIMARY KEY,
    cursor text
);

INSERT INTO chain_state (asset) VALUES ('BTC'), ('ETH'), ('SOL');

CREATE TABLE deposits (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    swap_id uuid NOT NULL REFERENCES swaps (id),
    tx_hash text NOT NULL,
    amount numeric NOT NULL CHECK (amount > 0),
    is_main boolean NOT NULL,
    state text NOT NULL,
    confirmations integer NOT NULL,
    detected_at timestamptz NOT NULL,
    UNIQUE (swap_id, tx_hash)
);

CREATE UNIQUE INDEX one_main_deposit_of_a_swap ON deposits (swap_id) WHERE is_main;

CREATE TABLE payments (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL,
    swap_id uuid REFERENCES swaps (id),
    deposit_id bigint REFERENCES deposits (id),
    asset text NOT NULL,
    to_address text NOT NULL,
    amount numeric NOT NULL CHECK (amount > 0),
    status text NOT NULL,
    CONSTRAINT a_payout_has_its_swap_and_deposit CHECK (kind <> 'payout' OR (swap_id IS NOT NULL AND deposit_id IS NOT NULL))
);

CREATE UNIQUE INDEX one_payout_or_refund_of_a_deposit ON payments (deposit_id) WHERE kind IN ('payout', 'refund');
CREATE UNIQUE INDEX one_payout_of_a_swap ON payments (swap_id) WHERE kind = 'payout';

CREATE TABLE payment_txs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payment_id bigint NOT NULL UNIQUE REFERENCES payments (id),
    tx_hash text NOT NULL UNIQUE,
    raw_tx bytea NOT NULL,
    chain_data jsonb NOT NULL,
    amount numeric NOT NULL CHECK (amount > 0),
    state text NOT NULL,
    confirmations integer NOT NULL
);
