CREATE TABLE prices (
    asset text PRIMARY KEY,
    price_usd numeric NOT NULL CHECK (price_usd > 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO prices (asset, price_usd) VALUES ('BTC', 47000), ('ETH', 1500), ('SOL', 60);
