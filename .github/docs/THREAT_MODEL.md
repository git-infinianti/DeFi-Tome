# Threat model

Written by Claude from a reading of the code on 2026-12-27, and reviewed again on 2027-01-01 (see the end). It is a
starting point for a security review, not a substitute for an independent audit.

## The main fact

**DeFi Tome is custodial.** The server stores each user's wallet seed, passphrase
and private keys, and signs for them. Encryption at rest protects a stolen database
or backup. It does not protect against someone who controls the running server,
because the server holds the decryption key too. "No off-chain custody" in the
README refers to swap settlement, not to key storage.

Items up for swap or for sale for bitcoin, with 1 EVR each, wait at addresses made from the *site's* wallet
words, one for each offer (`DeFi/holds.py`). A user's own recovery words do not reach them there. Back up the
site's wallet and database together, and keep the site running until open offers have ended: only the
background worker sends things back.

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
| App to the operator's nodes | Trusted; receives private keys for signing |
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
| 2 | Seeds and keys leaked by earlier versions, to node labels and possibly the public RPC server | The public server is no longer used, and seeds stay out of labels. Affected users see a notice and can replace their wallet and move everything out | Old wallets stay exposed until their owners do that ([runbook](OPERATOR_RUNBOOK.md#nodes-used-with-older-versions)) | Critical for old wallets |
| 3 | Rigged poker hand, by learning the server seed before play | The seed is replaced in the same step that records a hand, even when payment fails. The seed and hidden cards of an open hand stay out of pages, the hand check, staff admin and channel events until the player has chosen | The operator can read seeds of current and open hands in the database | Medium |
| 4 | Stolen session reveals the recovery phrase or spends | The password is asked for every time for the recovery phrase, sending, replacing the wallet and making API keys, and at most every 15 minutes for trading, minting and poker. Accounts with [two-step sign-in](TWO_STEP_SIGN_IN.md) enter a code with it each time, so a stolen session and password are not enough. Five wrong passwords, or five wrong codes, lock the check for 15 minutes | The 15 minutes belong to the session, so a thief sharing it can trade in that time. Without two-step sign-in, the password alone still spends. No spending limit | Medium |
| 5 | Price manipulation by whoever can submit prices | Only staff, or users given the price permissions, can submit prices or manage sources | Staff can still set any price | Medium if used |
| 6 | Settlement outcome unknown after a network failure, causing double sale or lost record | Mempool check first, locks, recovery command | Needs testnet drills; poker has no automatic recovery | High |
| 7 | Password guessing and username discovery (the login page says whether a user exists) | Optional [two-step sign-in](TWO_STEP_SIGN_IN.md); Django password rules; the in-app password check and both sign-in pages (site and admin) lock for 15 minutes after five failures per account. Each network address may fail 20 sign-ins in 15 minutes over all accounts, unknown usernames and wrong codes included. Browsers that signed in before are counted apart from both, so a stranger cannot lock the owner out of them | Someone with many addresses can still spread guesses. The address count is per server process and lost on restart | Low |
| 8 | Poker takes the wager but fails to pay the reward, since these are two transactions | Reserve check; hand flagged for reconciliation, and staff get an alert email for every flagged hand | Manual payout | Medium |
| 9 | Staff account takeover opens the admin | Django permissions. Wallet records are read-only there, so they cannot be handed to another account. [Two-step sign-in](TWO_STEP_SIGN_IN.md) is required for staff: a staff session that has not passed a code reaches only the page that sets one up | A superuser can set any password, including their own, without the old one. Staff also skip feature gates. An operator can switch the requirement off with STAFF_TWO_STEP_REQUIRED | Low |
| 10 | API callers sign with keys held by the node, or send private keys | Signing methods are not in the API catalog, and creating a key needs the password | Users should delete API keys they do not recognise | Low |
| 11 | A node returns false balances or confirmations | Only the operator's own nodes are used | Nothing compares them with a second node, so evidence checks trust the same node that settles | Low |
| 12 | Unauthenticated API reads flood the node | Each address may make 60 requests a minute to the open API views and 300 to the keyed one (settings `API_PUBLIC_REQUESTS_PER_MINUTE`, `API_KEYED_REQUESTS_PER_MINUTE`); pages hold at most 100 results and names 100 characters | Counted per server process, and lost on restart | Low |
| 13 | Hostile metadata or uploads | Templates escape output, schema checks, 2 MB preview cap. The upload page says that files are public | Uploads stay on IPFS for good once others have copied them | Low |
| 14 | Internal details in error messages shown to users | The API, send, order, upload, file deletion and balance sync pages log what went wrong and show a plain message. Other pages show the text of errors the code raises on purpose for people | Pages not yet checked one by one may still show an unexpected error's text | Low |
| 15 | Taken-over Google or Discord account opens a DeFi Tome account | Spending and the recovery phrase still need the DeFi Tome password. Connecting or removing a provider needs it too, and a matching email never joins accounts. Two-step sign-in, when on, asks for its code here too | Without two-step sign-in, the thief can see balances and history. Staff always need their two-step code as well | Medium |
| 16 | The site holds bitcoin from sales until sellers move it | Each balance is worked out from finished sales minus payouts. A payout goes only to the seller's own wallet address, is signed and saved before it is sent, and only that transaction is ever repeated, so it cannot be paid twice | Whoever controls the server can use the payout key to empty the node's coins outside channels. Sellers rely on the operator to keep enough there | High, because it is real bitcoin on Mainnet |
| 17 | Pools, loans, savings and games hold people's coins at addresses whose keys the site has | The keys are encrypted, each part has its own address, and what is there is always read from the network | The site alone enforces loan limits and dates, so a taken-over server could empty them all. See [COUNTING_HOUSE.md](COUNTING_HOUSE.md) | Critical |
| 18 | A wrong or hijacked price empties a lending market | Only people given the permission can report prices, and old reports are not used | One reporter is trusted for 24 hours. Lenders bear the loss | High |

## Review of the open items, 2027-01-01

Done by Claude against the code on `main` after pull requests 122 to 134, as part of milestone 4. It checks each
remaining gap above; it is not the independent audit that milestone 4 also asks for.

| # | Status | What was checked, and what is left |
| --- | --- | --- |
| 1, 17 | Open, needs a decision | Keys are decrypted in the app and passed to the node for signing, and also imported into the node's wallet. The write-up "Moving DeFi Tome's wallet keys off the web server" recommends a separate signing service. Nothing changes until the owner chooses |
| 2 | Open, owner's task | Old wallets can only be fixed by their owners; the notice and runbook steps are in place |
| 3 | Accepted | The operator can read seeds of open hands. Inherent while the server deals |
| 4 | Reduced | Accounts with two-step sign-in now enter a code for sending coins, API keys and linking Discord (pull request 131). No spending limit yet |
| 5, 18 | Reduced once pull request 129 lands | It adds a minimum number of price sources, a wait before a loan can be paid off, and an alert when loans lose their price |
| 6 | Open, needs a drill | The recovery commands exist and the regtest scenarios pass. A failure drill on the live testnet is the owner's to run, because it sends transactions |
| 7, 9 | Reduced | Per-address sign-in limit and required staff two-step are on `main` (pull request 127) |
| 8 | Reduced | Staff are emailed for every hand that needs reconciling (pull request 125). Payout stays manual |
| 10 | Accepted | Signing methods are not in the catalog |
| 11 | Open | One node per network. A second node to compare with is a setup choice for the owner |
| 12 | Done | Rate limits and caps on the API (pull request 122) |
| 13 | Done | People are told that uploads are public |
| 14 | Mostly done | Raw errors replaced on the send, order, upload, file and balance pages. The send page keeps the plain reasons people need: not enough coins, sending paused, a payment whose outcome is unknown |
| 15 | Accepted | Spending still needs the DeFi Tome password |
| 16 | Accepted | Inherent while the site's Lightning node receives the bitcoin |

## Review triggers

Review again before any release, and when key handling, signing, settlement, the
RPC catalog, login or poker changes.
