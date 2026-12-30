# Use the testnet-only v2 release for testnet and the stable v1.1 release for mainnet.
# Every downloaded binary is checked against its published checksum.
FROM --platform=$BUILDPLATFORM buildpack-deps:bookworm-curl AS download
ARG TARGETARCH
ARG EVRMORE_NETWORK=testnet
RUN set -eu; \
    case "$EVRMORE_NETWORK:$TARGETARCH" in \
        testnet:amd64) release=v2.0.0test; asset=evrmore-2.0.0test1-88fc8c74c-x86_64-linux-gnu.tar.gz; sum=a71ffead53f3efb0b0f4ff889061f382b3d584d34b001e095c0e84239c548585 ;; \
        mainnet:amd64) release=v1.1; asset=evrmore-1.1.0-0a7ba5aed-x86_64-linux-gnu.tar.gz; sum=4599cf034968e4d62aefd98efd23907c265cd267a192590a5ed707cf9361dae6 ;; \
        mainnet:arm64) release=v1.1; asset=evrmore-1.1.0-0a7ba5aed-aarch64-linux-gnu.tar.gz; sum=52d15d810b4627cc73e6b38ba1f81639fb294fc4464552354dca7d94b6effee9 ;; \
        *) echo "No Evrmore Linux release for network=$EVRMORE_NETWORK architecture=$TARGETARCH" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o /tmp/evrmore.tar.gz "https://github.com/EvrmoreOrg/Evrmore/releases/download/$release/$asset"; \
    echo "$sum  /tmp/evrmore.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/evrmore.tar.gz -C /usr/local --strip-components=1 --wildcards '*/bin/evrmored' '*/bin/evrmore-cli'

FROM debian:bookworm-slim
COPY --from=download /usr/local/bin/evrmored /usr/local/bin/evrmore-cli /usr/local/bin/
COPY entrypoint.sh /entrypoint.sh
RUN useradd --uid 1000 --create-home evrmore && mkdir /data && chown evrmore /data \
    && ln -s /data /home/evrmore/.evrmore
USER evrmore
ENTRYPOINT ["sh", "/entrypoint.sh"]
