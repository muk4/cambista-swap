CREATE TABLE health_events (
    code text NOT NULL,
    detail text NOT NULL,
    last_seen timestamptz NOT NULL,
    PRIMARY KEY (code, detail)
);
