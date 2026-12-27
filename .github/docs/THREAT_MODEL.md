# Threat model

Written by Claude from a reading of the code on 2026-12-27. It is a
starting point for a security review, not a substitute for an independent audit.

## The main fact

**DeFi Tome is custodial.** The server stores each user's wallet seed, passphrase
and private keys, and signs for them. Encryption at rest protects a stolen database
or backup. It does not protect against someone who controls the running server,
because the server holds the decryption key too. "No off-chain custody" in the
README refers to swap settlement, not to key storage.

## Assets

1. Wallet seeds, passphrases and private keys, including the `system` account's,
   whose wallet backs poker vaults
2. `WALLET_ENCRYPTION_KEYS`, `DJANGO_SECRET_KEY`, the JWT secret, node credentials
3. SafeTrade API keys and secrets
4. Correct settlement state: offers, orders, locks, poker ledger
5. The poker server seed before a hand is played
6. Accounts and sessions

## Trust boundaries and actors

| Boundary | Trust |
| --- | --- |
| Browser to app | Untrusted input |
| App to local node | Trusted; receives private keys for signing |
| App to public RPC | Untrusted for secrets; can lie about chain state |
| App to IPFS and on-chain metadata | Untrusted content, written by anyone |
| App to SafeTrade | Third party; receives API credentials |
| Staff and operators | Trusted; operators can reach every key |

Actors: anonymous visitor, registered user, malicious trading partner or player,
holder of a stolen session, holder of a stolen backup, dishonest RPC provider,
compromised staff account, dishonest operator.

## Threats, highest risk first

| # | Threat | Mitigation now | Remaining gap | Risk |
| --- | --- | --- | --- | --- |
| 1 | Server compromise exposes every wallet | Encryption at rest | Key and data are on the same host. Needs an external signer or user-held keys | Critical |
| 2 | Seeds and keys leaked by earlier versions, to node labels and possibly the public RPC server | Newer code keeps keys away from the public endpoint and seeds out of labels | Old wallets stay exposed until funds move ([runbook](OPERATOR_RUNBOOK.md#nodes-used-with-older-versions)) | Critical for old wallets |
| 3 | Rigged poker hand. A hand whose payment fails still stores and shows its server seed, and the seed is replaced only after success (`play_dec_poker_hand`). A player who makes their own payment fail can read the seed, then choose a winning client seed for the next hand | One hand at a time, with a cooldown | Retire the seed as soon as a hand is dealt | High |
| 4 | Stolen session reveals the recovery phrase (`backup_wallet`) or sends funds (`send_funds`) | Login and CSRF protection | No password re-entry, second factor or limits | High |
| 5 | Price manipulation. Any user can register, disable or submit prices as any price source (`submit_price`, `manage_oracle`) | None | Do not use these prices for anything of value; restrict to staff | High if used |
| 6 | Settlement outcome unknown after a network failure, causing double sale or lost record | Mempool check first, locks, recovery command | Needs testnet drills; poker has no automatic recovery | High |
| 7 | Password guessing and username discovery (the login page says whether a user exists) | Django password rules | No rate limit or lockout | Medium |
| 8 | Poker takes the wager but fails to pay the reward, since these are two transactions | Reserve check; hand flagged for reconciliation | Manual payout | Medium |
| 9 | Staff account takeover opens the admin | Django permissions | No second factor. Staff also skip feature gates | Medium |
| 10 | API users send private keys: `signrawtransaction` and `signmessagewithprivkey` are offered to key holders | API key required | Remove both from the catalog | Medium |
| 11 | Public RPC returns false balances or confirmations | Users can pick a local node | Settlement should always use the operator's node | Medium |
| 12 | Unauthenticated API reads flood the node (`assets_list` has no upper limit on `count`) | None | Rate limits and caps | Medium |
| 13 | Hostile metadata or uploads | Templates escape output, schema checks, 2 MB preview cap | Uploads are public on IPFS for good; tell users | Low |
| 14 | Internal details in error messages shown to users | None | Many views show the raw exception; log it instead | Low |

## Out of scope

Lending, bonds, savings and liquidity pools are database simulations: lending does
not move or check real collateral. They must stay experimental and never be
presented as holding real value.

## Review triggers

Review again before any release, and when key handling, signing, settlement, the
RPC catalog, login or poker changes.
