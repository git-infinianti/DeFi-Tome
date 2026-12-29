#!/bin/sh
# Start LND in its container, and hand the site its three keys. Only the last can spend the node's coins.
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

# The site reads /access. The first key allows invoices only. The second watches the bitcoin addresses
# in people's wallets and passes on what they signed: WALLET_CALLS in scripts/setup_lightning.py.
# The third pays sellers: PAYOUT_CALLS there. The node's own files stay here.
bake() {
    name=$1
    shift
    until lncli --network="$LIGHTNING_NETWORK" bakemacaroon --save_to "$folder/$name" "$@" \
        >/dev/null 2>&1; do sleep 5; done
}
(
    bake invoices.macaroon invoices:read invoices:write info:read
    bake wallet.macaroon \
        uri:/walletrpc.WalletKit/ImportPublicKey uri:/walletrpc.WalletKit/ListUnspent \
        uri:/walletrpc.WalletKit/PublishTransaction uri:/lnrpc.Lightning/GetTransactions \
        uri:/lnrpc.Lightning/GetInfo uri:/lnrpc.Lightning/NewAddress \
        uri:/lnrpc.Lightning/WalletBalance uri:/lnrpc.Lightning/ListChannels
    bake payouts.macaroon uri:/walletrpc.WalletKit/FundPsbt uri:/walletrpc.WalletKit/FinalizePsbt
    install -m 644 "$folder/invoices.macaroon" "$folder/wallet.macaroon" "$folder/payouts.macaroon" \
        "$folder/tls.cert" /access/
    echo "The site can use this Lightning node now."
) &

exec lnd --alias=defitome "--bitcoin.$LIGHTNING_NETWORK" --bitcoin.node=neutrino \
    --nolisten --restlisten=0.0.0.0:8080 --tlsextradomain=lightning \
    --wallet-unlock-password-file="$folder/wallet-password" --wallet-unlock-allow-create
