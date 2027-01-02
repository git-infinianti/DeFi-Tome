#!/bin/sh
# Write the node's settings from the environment, then run it.
set -eu
umask 077
case "${EVRMORE_NETWORK:-testnet}" in
    testnet)
        network_setting=testnet=1
        rpc_port=18819
        peer_port=18820
        seed=seed-testnet-evr.evrmorecoin.org
        # The only public testnet node found that accepts connections.
        known_peers="74.208.127.203"
        ;;
    mainnet)
        network_setting=
        rpc_port=8819
        peer_port=8820
        seed=seed-mainnet-evr.evrmorecoin.org
        known_peers="86.107.103.192 156.67.100.207 185.32.162.191 206.74.190.155 188.243.98.30
            208.69.79.37 208.69.79.201 91.219.63.20 208.113.135.64"
        ;;
    *)
        echo "EVRMORE_NETWORK must be testnet or mainnet" >&2
        exit 64
        ;;
esac
# Evrmore's own seed servers did not answer on 2026-12-30, and the node knows no other way in. So it also gets
# public nodes that did answer that day; one is enough, because it tells the node about the others.
# "addnode" is tried again every minute, while the node by itself asks the seed servers only once, when it starts.
# At most 12 are connected at a time, so your own (EXTRA_PEERS) come first.
# A node on this computer, outside Docker, is an extra source of blocks; the sync does not depend on it.
peers=
for peer in $(echo "${EXTRA_PEERS:-}" | tr ',' ' ') $known_peers "$seed" "host.docker.internal:${peer_port}"; do
    peers="${peers}addnode=${peer}
"
done
# Both checksum-pinned node binaries support these read-only PUB topics.
# They are reachable on the Compose network only; no host port is published.
# If an operator substitutes a build without ZMQ, keep ordinary RPC available.
zmq_settings=
case "$(printf '%s' "${CHAIN_ZMQ_ENABLED:-False}" | tr '[:upper:]' '[:lower:]')" in
    true|1|yes|on)
        if evrmored -help 2>&1 | grep -q -- '-zmqpubhashblock=' && evrmored -help 2>&1 | grep -q -- '-zmqpubhashtx='; then
            zmq_settings='zmqpubhashblock=tcp://0.0.0.0:28332
zmqpubhashtx=tcp://0.0.0.0:28332'
        else
            echo "Evrmore binary has no ZMQ support; scheduled RPC checks remain enabled." >&2
        fi
        ;;
esac
cat > /data/evrmore.conf <<CONF
${network_setting}
server=1
listen=0
upnp=0
txindex=1
addressindex=1
assetindex=1
spentindex=1
timestampindex=1
dbcache=300
maxmempool=100
maxconnections=16
rpcuser=${RPC_USER}
rpcpassword=${RPC_PASSWORD}
rpcport=${rpc_port}
rpcbind=0.0.0.0
rpcallowip=127.0.0.1
rpcallowip=10.0.0.0/8
rpcallowip=172.16.0.0/12
rpcallowip=192.168.0.0/16
${peers}
${zmq_settings}
CONF
exec evrmored -datadir=/data -printtoconsole "$@"
