# syntax=docker/dockerfile:1.19
FROM debian:trixie-20261218-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS release
ADD --unpack=true --checksum=sha256:57705a1dc97306cdf5c43026c0b4baaa99c3b4601fc07c40dd42abc0f38a3933 https://github.com/anza-xyz/agave/releases/download/v4.5.2/solana-release-x86_64-unknown-linux-gnu.tar.bz2 /

FROM debian:trixie-20261218-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
COPY --from=release /solana-release/bin/solana-test-validator /usr/local/bin/
