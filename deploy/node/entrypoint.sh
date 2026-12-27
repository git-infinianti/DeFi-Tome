#!/bin/sh
# Write the node's settings from the environment, then run it.
set -eu
umask 077
cat > /data/evrmore.conf <<CONF
testnet=1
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
rpcport=18819
rpcbind=0.0.0.0
rpcallowip=127.0.0.1
rpcallowip=10.0.0.0/8
rpcallowip=172.16.0.0/12
rpcallowip=192.168.0.0/16
CONF
exec evrmored -datadir=/data -printtoconsole "$@"
