#!/bin/sh
# Write the node's settings from the environment, then run it.
set -eu
umask 077
case "${EVRMORE_NETWORK:-testnet}" in
    testnet)
        network_setting=testnet=1
        rpc_port=18819
        peer_setting=addnode=host.docker.internal:18820
        ;;
    mainnet)
        network_setting=
        rpc_port=8819
        peer_setting=
        ;;
    *)
        echo "EVRMORE_NETWORK must be testnet or mainnet" >&2
        exit 64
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
${peer_setting}
CONF
exec evrmored -datadir=/data -printtoconsole "$@"
