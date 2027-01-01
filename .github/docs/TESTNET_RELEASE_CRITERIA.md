# Testnet release criteria

A controlled testnet release needs every **Required** item met. Record the commit,
date and evidence next to each one. Status as of 2026-12-27.

**Current verdict: not ready.** No run against the live Evrmore testnet has been
recorded, and there has been no independent audit. Eighteen scenarios pass on a
private Evrmore 1.1.0 regtest node (`scripts/e2e_regtest.py`), which shows the
transactions are valid but does not replace a testnet run. On 2026-12-30 the same
scenarios, and those of pools, lending, savings and prices, also passed in real-coin
mode (`--mainnet`) on a private node that uses Mainnet's addresses.

These are advice for whoever runs the site, not a lock: the site can be switched to
Mainnet at any time in Settings.

## Required for testnet

| # | Criterion | How to verify | Status |
| --- | --- | --- | --- |
| 1 | All tests pass on the release commit | Run the commands under Validation in the [README](../../README.md#validation) | Check per release |
| 2 | No missing migrations, no system check errors | Same commands | Check per release |
| 3 | No warnings left unexplained from the deploy check | `manage.py check --deploy` with production settings | Not recorded |
| 4 | No readable seed, passphrase or private key in the database | Inspect the wallet tables of a migrated copy with `sqlite3` | Not recorded |
| 5 | Private keys are sent only to the operator's own node | Automated test, plus a proxy capture while creating a wallet and signing | Not recorded |
| 6 | 20 swaps in a row settle on testnet (10 for EVR, 10 for an asset) | Transaction ids, each with 1 or more confirmations and the agreed amounts | **Unmet** |
| 7 | Every failure drill below ends in the right state | Drill log | Drills 1, 2, 4 and part of 5 pass on regtest; **unmet** on testnet |
| 8 | Order book: 10 full and 5 partial fills match the chain | Compare executions with transactions | **Unmet** |
| 9 | Broadcast pause works | Set it, try a send and a swap, see both refused and nothing in the mempool | Not recorded |
| 10 | Backup restores on a clean machine within 1 hour | Rehearsal log | **Unmet** |
| 11 | Encryption key rotation works on a copy of real data | Runbook steps, then open 3 wallets | Not recorded |
| 12 | 7 days running with no unexplained `settling` swap or poker hand needing reconciliation | Daily check log | **Unmet** |
| 13 | No open critical or high item in the [threat model](THREAT_MODEL.md), other than those accepted in writing | Review | **Unmet** |
| 14 | Users are told that keys are held by the server and that funds are test funds | Visible in the app | Not recorded |

### Failure drills

1. Node stopped just before the broadcast.
2. Node response lost after the broadcast.
3. App killed between signing and recording.
4. One party spends the needed funds first.
5. Offer expires while it is being accepted.
6. Seller cancels while the buyer is accepting.
7. IPFS is unavailable at each stage.

For each: no funds lost, no swap both settled and cancelled, no lock left behind.

## Also required for mainnet

- [ ] Independent audit of key custody and transaction code, with high findings fixed
- [x] Keys held outside the web server's reach, or custody risk accepted in writing (accepted by the owner, 2026-12-29)
- [ ] A production database in place of SQLite
- [ ] Monitoring and alerting on stuck settlements, node sync and failed logins
- [ ] 30 days on testnet meeting the criteria above
- [ ] A pilot with a fixed value limit, named operators and a rehearsed pause
- [ ] Legal review of custody, the paid games, the age of players, lending, and the interest that Quibloom's pets earn

## Recording the testnet run

The regtest scenarios show that the transactions are valid. Criteria 6 to 9 need the same on the live Evrmore
testnet, with real (test) coins and a real network between the site and the node. This sends transactions, so the
owner runs it, on the test site with its own synced testnet node.

1. Two accounts, a seller and a buyer, each with test EVR. Issue one fungible asset and 20 unique items to the seller.
2. Criterion 6: list and accept 10 items for EVR and 10 for the fungible asset, through the pages. After each, note
   the transaction id and run `evrmore-cli -testnet getrawtransaction <txid> true`: it needs 1 or more confirmations
   and the agreed amounts.
3. Criterion 8: on one market, place orders that fill 10 times in full and 5 times in part, and compare each fill in
   "My orders" with its transaction.
4. Criterion 7: for drills 1 and 2, stop the node (`docker compose stop node`) just before pressing Accept, and once
   just after; for drill 3, stop the site container right after pressing Accept. Start them again, wait for the
   reconcile job, and check that nothing was both settled and cancelled and no lock was left. Drills 4 to 7 follow
   their names. The regtest versions are in `scripts/e2e_regtest.py` (`node-stopped`, `reply-lost`, `double-spend`,
   `expired`).
5. Criterion 9: press "Pause sending" in Settings, try a send and a swap, check both are refused and `getrawmempool`
   is empty of them, then start sending again.

Keep a log beside this file, one row per check:

| Date | Commit | Criterion | What was done | Transaction ids | Result |
| --- | --- | --- | --- | --- | --- |
