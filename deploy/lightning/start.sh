#!/bin/sh
# Start LND in its container, and hand the site a key that allows invoices only.
set -eu
umask 077
folder=/root/.lnd

case "${LIGHTNING_NETWORK:-}" in
    signet | testnet4 | testnet) ;;
    *) echo "Set LIGHTNING_NETWORK=signet in deploy/.env. Only Bitcoin test networks can be used."; sleep 30; exit 1 ;;
esac

# The wallet unlocks itself with this. Its 24 words are shown once when it is created.
if [ ! -s "$folder/wallet-password" ]; then
    head -c 32 /dev/urandom | base64 | tr -d '\n' > "$folder/wallet-password.partial"
    mv "$folder/wallet-password.partial" "$folder/wallet-password"
fi

# The site reads /access. The key in it cannot spend, and the node's own files stay here.
(
    until lncli --network="$LIGHTNING_NETWORK" bakemacaroon --save_to "$folder/invoices.macaroon" \
        invoices:read invoices:write info:read >/dev/null 2>&1; do sleep 5; done
    install -m 644 "$folder/invoices.macaroon" "$folder/tls.cert" /access/
    echo "The site can use this Lightning node now."
) &

exec lnd --alias=defitome "--bitcoin.$LIGHTNING_NETWORK" --bitcoin.node=neutrino \
    --nolisten --restlisten=0.0.0.0:8080 --tlsextradomain=lightning \
    --wallet-unlock-password-file="$folder/wallet-password" --wallet-unlock-allow-create
