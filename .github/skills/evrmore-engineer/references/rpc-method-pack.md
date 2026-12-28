# EVRMore RPC Method Pack

Use these methods as a practical baseline for market-research and DEX architecture workflows.

## Health And Chain Liveness
- getblockchaininfo
- getbestblockhash
- getblockcount
- getmempoolinfo
- decodeblock
- getblock
- getblockcount
- getblockhash
- getblockheader
- getchaintips
- getchaintxstats
- getdifficulty
- getmempoolancestors
- getmempooldescendants
- getmempoolentry
- getmempoolinfo
- getrawmempool
- getspentinfo
- gettxout
- gettxoutproof

## Asset Discovery And Validation
- listassets
- getassetdata
- getburnaddresses
- listassetbalancesbyaddress
- listaddressesbyasset

## Address And UTXO Introspection
- getaddressbalance
- getaddressutxos
- getaddresstxids
- getaddressdeltas
- getaddressmempool

## Transaction And Settlement Support
- createrawtransaction
- fundrawtransaction
- signrawtransaction
- sendrawtransaction
- decoderawtransaction
- getrawtransaction

## Reliability Notes
- Always verify chain field in getblockchaininfo:
  - mainnet endpoint should return chain=main
  - testnet endpoint should return chain=test
