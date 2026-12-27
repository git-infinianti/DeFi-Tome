# The official Evrmore 1.1.0 release, checked against its published checksum.
FROM --platform=$BUILDPLATFORM buildpack-deps:bookworm-curl AS download
ARG TARGETARCH
RUN set -eu; \
    case "$TARGETARCH" in \
        amd64) cpu=x86_64; sum=4599cf034968e4d62aefd98efd23907c265cd267a192590a5ed707cf9361dae6 ;; \
        arm64) cpu=aarch64; sum=52d15d810b4627cc73e6b38ba1f81639fb294fc4464552354dca7d94b6effee9 ;; \
        *) echo "Evrmore has no release for $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o /tmp/evrmore.tar.gz "https://github.com/EvrmoreOrg/Evrmore/releases/download/v1.1/evrmore-1.1.0-0a7ba5aed-$cpu-linux-gnu.tar.gz"; \
    echo "$sum  /tmp/evrmore.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/evrmore.tar.gz -C /usr/local --strip-components=1 --wildcards '*/bin/evrmored' '*/bin/evrmore-cli'

FROM debian:bookworm-slim
COPY --from=download /usr/local/bin/evrmored /usr/local/bin/evrmore-cli /usr/local/bin/
COPY entrypoint.sh /entrypoint.sh
RUN useradd --uid 1000 --create-home evrmore && mkdir /data && chown evrmore /data \
    && ln -s /data /home/evrmore/.evrmore
USER evrmore
ENTRYPOINT ["sh", "/entrypoint.sh"]
