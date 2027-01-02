# Operator runbook

For whoever runs a DeFi Tome server. The server holds its users' wallet keys, so
treat the host, its database, its backups and its environment as secrets. Scope
is testnet; see [release criteria](TESTNET_RELEASE_CRITERIA.md) before going further.

Run every command from `Tome/` with the virtual environment active.

## Setup

The [test site](TEST_SITE.md) does all of this with Docker, including the node, scheduled
jobs and backups. The steps below are for setting it up by hand.

1. Install Python 3.12, then `pip install -r requirements.txt`.
2. Copy `.env.example` to `.env` at the repository root and make it readable
   only by the service account (`chmod 600 .env`).
3. Fill in the required values below.
4. `python manage.py migrate` and `python manage.py collectstatic`, then `python manage.py check --deploy`.
5. `python manage.py createsuperuser`, then
   `python manage.py bootstrap_access_scaffold`.

Do not expose `manage.py runserver`. Use a WSGI server behind an HTTPS proxy.

### Required environment

| Variable | Value |
| --- | --- |
| `DJANGO_SECRET_KEY` | Random, unique to this deployment |
| `DJANGO_DEBUG` | `False` on any shared machine |
| `DJANGO_ALLOWED_HOSTS` | Exact host names, never `*` |
| `WALLET_ENCRYPTION_KEYS` | Comma-separated Fernet keys, newest first |
| `EVRMORE_AUTH_JWT_SECRET` | Random, different from `DJANGO_SECRET_KEY` |
| `RPC_TESTNET_HOST`, `_PORT`, `_USER`, `_PASSWORD` | Your own node. `RPC_MAINNET_...` for Mainnet |
| `CHAIN_BROADCAST_PAUSED` | `False` in normal running |
| `MAINNET_BROADCAST_ENABLED` | `False` keeps real coins from being sent, whatever the site is on |

Generate a Django or JWT secret, then a wallet encryption key:

```bash
python -c "import secrets; print(secrets.token_urlsafe(50))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**Losing every wallet encryption key makes the stored wallets unrecoverable.**
Back the key up before the first wallet is created.

## Node

Run your own Evrmore node on testnet, with these set in `evrmore.conf`:

```ini
testnet=1
server=1
txindex=1
assetindex=1
addressindex=1
spentindex=1
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
rpcuser=<user>
rpcpassword=<long random password>
```

Turning on an index for an existing node needs a reindex. The explorer works without
`spentindex`, only slower, because it then looks up every coin a transaction uses. It needs
the other three, and says on the page which one is missing. Never expose the RPC
port: private keys are sent over it when a transaction is signed. The site
uses only the nodes in the `RPC_MAINNET_` and `RPC_TESTNET_` settings. There is no public
server to fall back on, so a network without a running node shows no live data.

### Nodes used with older versions

Older versions passed the wallet **seed** to the node as the label of an imported
address, and could send private keys to the public RPC server. Upgrading does not
undo that. Treat every wallet created before this release as exposed:

1. Open **Wallet > Replace wallet**, replace the wallet, write down the new recovery
   words, then choose **Move everything**. Repeat on each network you used. Users
   with an affected wallet see a notice on their wallet page. Moving needs
   a running node. If your wallet holds the message channel token, swaps stop
   until the move confirms.
2. Retire the old node wallet file and its backups; both hold the seeds.
3. Do not reuse the old addresses.

## Encryption key rotation

1. Pause broadcasts and take a backup.
2. Put a new key **first** in `WALLET_ENCRYPTION_KEYS`, keep the old one after it,
   and restart.
3. `python manage.py rotate_wallet_encryption`
4. Open a wallet's backup page to confirm it still decrypts.
5. Remove the old key from the environment and restart. Keep it offline for as
   long as you keep any backup taken before the rotation.

## Backups

Back up both, daily and before every upgrade, and **store them separately**.
Either one alone is useless to restore from, and together they give full control
of user funds.

- The database: `sqlite3 db.sqlite3 ".backup '/secure/path/db-$(date +%F).sqlite3'"`
- The environment secrets, above all `WALLET_ENCRYPTION_KEYS`.

### Restore

1. Set `CHAIN_BROADCAST_PAUSED=True` and stop the app.
2. Restore the database and the encryption keys that were in use at that time.
3. `python manage.py migrate`, then `python manage.py check`.
4. Start the app and confirm a wallet page opens.
5. The chain has moved on since the backup. Run
   `python manage.py reconcile_swap_settlements --network testnet` and compare
   recent swaps, orders and poker hands with the chain **before** unpausing.

Rehearse this on a separate machine at least once a quarter.

## Scheduled jobs

| Job | How often |
| --- | --- |
| `run_poker_tables` | 2 minutes |
| `finish_dealer_hands` | 2 minutes |
| `reconcile_swap_settlements` | 5 minutes |
| `reconcile_market_fills` | 5 minutes |
| `refresh_chain` | 5 minutes |
| `pay_welcome_gifts` | 5 minutes |
| `refresh_quibloom` | 5 minutes |
| `refresh_lucky` | 5 minutes |
| `refresh_frontier` | 5 minutes |
| `refresh_exchange` | 5 minutes |
| `reconcile_unique_mint_requests` | 5 minutes |
| `purge_expired_swap_offers` | Hourly |
| `reconcile_channel --channel <key>` | 15 minutes |
| `reconcile_dec_channel` | 15 minutes |
| `check_alerts` | 15 minutes, with or without a node |
| Backups | Daily |

`deploy/jobs.py` runs all of these, each for both networks, as soon as that network's node has caught up.
Docker runs it as a program of its own, and `runserver` and `public_site.py` run it beside the site. If you
start the site in another way, run `python deploy/jobs.py` yourself. Without it, games, refunds and payments
wait until somebody opens their page, and slot machines don't refill. By hand, each job but `refresh_quibloom`,
`refresh_lucky` and `refresh_frontier` takes `--network`.

### Optional private ZeroMQ notifications

The normal RPC scheduler is unchanged by default. To opt in, use a compatible Evrmore
Core node (the pinned mainnet v1.1 and testnet v2.0.0test builds support these options).
For Docker, set `CHAIN_ZMQ_ENABLED=True` in `deploy/.env` and restart/recreate the
services with the usual test-site launcher. The two node services publish on their
own private Compose addresses, `tcp://node:28332` and `tcp://node-mainnet:28332`;
the port is **not** published to the host.

For a hand-run deployment, add the following to the testnet node configuration and
restart it normally. Use a different loopback port for a separate mainnet node.

```ini
zmqpubhashblock=tcp://127.0.0.1:28332
zmqpubhashtx=tcp://127.0.0.1:28332
```

Set these in the site's local `.env` (and export them for a separately launched
`deploy/jobs.py` process); omit the URL for a node you do not use:

```ini
CHAIN_ZMQ_ENABLED=True
CHAIN_ZMQ_TESTNET_URL=tcp://127.0.0.1:28332
CHAIN_ZMQ_MAINNET_URL=tcp://127.0.0.1:28333
```

Do not expose these unauthenticated PUB sockets to the internet, or point both
network URLs to the same endpoint. Use separate trusted private connections;
ZeroMQ is a lossy hint, neither an RPC replacement nor proof of a payment.

The same serial scheduler starts after its normal two-minute warm-up. A transaction
hint can accelerate `refresh_chain`; a block, reconnect or sequence gap can also
accelerate swap, market-fill and unique-mint reconciliation. Hints are coalesced
and limited to a wake per network every 30 seconds, and each wake checks RPC
chain identity, peer/header readiness and initial sync before running commands.
Normal periodic RPC checks continue (scheduler wakes every two minutes) even
when the publisher or subscriber is missing. No hash from ZeroMQ is used for
settlement. Time-based poker, maintenance, welcome gifts and shared game commands
(including `refresh_quibloom`) stay on their usual schedule. A block hint requests
the existing chain reconciliation, including after a tip change; this does not
introduce a new deep-reorg rollback or change confirmation requirements.

Visible wallet/send pages with automatic balance sync enabled poll an inexpensive
authenticated revision from the scheduler every 15 seconds, not the node. Only
synced block/catch-up revisions trigger an early RPC-backed wallet sync; mempool
storms do not refresh all wallets. Those pages still perform an RPC refresh after
two minutes if notifications/status are missing. Hidden pages don't poll the
endpoint. The existing transaction-history polling behavior is unchanged.

To verify after rollout, check both nodes' `evrmored -help` for the two flags,
then run `site_status --synced --network testnet --check-network` and its mainnet
equivalent. After the next normal block, inspect the scheduler log and
`jobs-status.json` beside the database for a changing network-specific
`chain_events` revision and the expected early chain jobs. No transaction is
needed for this check. If the feed is absent, the normal scheduled jobs should
still run. Set `CHAIN_ZMQ_ENABLED=False` and recreate/restart the same services
to return to the original polling-only configuration.

## Alerts

Staff get an email when something needs a person, through the email settings the site already uses:

- payments and trades stuck for more than `ALERT_STUCK_MINUTES` (60 by default): swaps still settling, order
  fills with no outcome, Lightning sales, purchases and payouts that don't finish, asset mints and other
  transactions that aren't confirmed;
- rows that wait for a person whatever their age: Lightning sales in `attention`, poker hands in
  `reconciliation_required`, and open channel reconciliation issues of severity error or critical;
- scheduled jobs that have not reported for 30 minutes, a job that failed 3 times in a row, the site's node not
  ready for an hour (so its jobs don't run), a daily backup that failed or is more than 26 hours old, and a
  background worker (`run_lightning`) that stopped;
- open loans of the Counting House whose coins have too few current price reports, and running Quib Frontier loans secured
  by goods that have no price in their town (see "Prices for lending");
- sending paused by an admin in Settings, for as long as it lasts.

The background worker and `deploy/jobs.py` both check every 15 minutes, so each notices when the other stops. If
both stop, nothing can send an email; the daily checks below still apply. Each problem is emailed once, again every
`ALERT_REPEAT_HOURS` (12 by default) while it lasts, and once more when it has been gone for 30 minutes. Everything
found in one check goes in one email.

- Who gets them: `ALERT_EMAILS` (comma-separated), or every active staff member with an email address.
- `python manage.py check_alerts --dry-run` lists what is wrong now without sending anything.
- The admin lists every alert under Settings > Alerts. `ALERTS_ENABLED=False` switches the emails off.
- The jobs write what they did to `jobs-status.json` beside the database, where the site reads it. If you run
  `deploy/jobs.py` yourself outside Docker, set the same `JOBS_STATUS_FILE` for it and for the site.

## Daily checks

- The node is synced: compare `getblockcount` with a public explorer.
- No swap has been in `settling` for more than 30 minutes.
- No poker hand is in `reconciliation_required`.
- Open channel reconciliation issues in the admin have an owner.
- Last night's backup exists and has a sensible size.
- The log has no burst of `Sign-in attempt limit reached` or `RPC call failed` lines.
  Each sign-in line names an account someone is guessing at. The lock lifts by
  itself after 15 minutes, and signing in with a linked wallet still works.

## Prices for lending

Lending at the Counting House needs a current price for the borrowed and the locked coin. Without one, nobody can
borrow them or pay off an unsafe loan, and lenders lose what its locked coins stop covering.

- When the alert names coins, ask the price sources to report them (`/arcade/frontier/counting-house/prices/`), or add a source.
- `COUNTING_HOUSE_MIN_PRICE_SOURCES` (formerly `PRACTICE_MIN_PRICE_SOURCES`, which still works) sets how many sources a coin needs. Raising it stops borrowing and paying off for
  coins with fewer, so check the price page first.
- `COUNTING_HOUSE_LIQUIDATION_WAIT_MINUTES` (60 by default) is how long a loan must be unsafe at every price before
  someone else may pay it off. Lower it if lenders matter more to you than protection from one wrong report.
- A loan sold for less than it owed shows its shortfall in the admin (Counting House of Quib Frontier > Loans). That is what the lenders
  of that coin lost.

Quib Frontier's loans are separate: a town's goods are priced by its own market and scouts (`Frontier/watch.py`).
While a good has no price, none of the loans it secures can get into trouble, and the town savings may lose what the
goods stop covering. When the alert names a town, check its market: a stall that emptied or scouting rounds that
stopped. It clears by itself once the good has a price again.

## Someone lost their phone

If they also lost their backup codes, make sure the person asking really owns the
account, because this removes a protection. Then run
`python manage.py turn_off_two_step <username>`. They can sign in with their
password alone and set it up again in Settings.

## Pausing all broadcasts

In an emergency, an admin opens **Settings** and presses **Pause sending**, with a
reason if there is time. Every app process and scheduled job follows at once, with
no restart. Reading, browsing and login keep working; nothing new is sent to the
chain. Transactions sent before the pause can still confirm. Every staff member
gets an alert email while it lasts and when it is over. Pausing needs no password,
so it is fast; **Start sending again** asks for the admin's password.

1. Pause, and say why in the reason.
2. Find out what happened: the log, "Stuck swaps" and "Uncertain orders" below, and
   the admin's Transactions > Chain actions.
3. Reconcile what was sent before the pause, then start sending again.

`CHAIN_BROADCAST_PAUSED=True` in `.env` does the same when the site's database is
unreachable or the pages are down, but needs a restart of every app process and
scheduled job, and again to resume.

Real coins have their own emergency switch: with `MAINNET_BROADCAST_ENABLED=False`
nothing is sent on Mainnet, and Testnet goes on. Open games and trades then can't pay
out until you remove it.

## New coins: reissuable or fixed

Every coin the site makes is **reissuable** unless an admin says otherwise: more can be made later and its
metadata can change. That covers town coins and goods, casino and slot machine coins, Quibloom game coins,
pool shares, lending receipts and the Counting House's main asset. Forms that let the creator choose
(Quibloom, creating a coin in the wallet) start from the same setting, and the creator's choice wins.

To fix the supply of new coins, an admin opens **Settings** and presses **Fix the supply of new coins**
(password, recent is fine). It only decides for coins made after the change: Evrmore can fix a reissuable
coin later, but never make a fixed one reissuable again. One-of-a-kind items, channels and badges are never
reissuable. Code that needs a coin to stay reissuable passes `reissuable=True`, and the setting doesn't decide for it.
The code is `Tome/Settings/coin_supply.py`; `AtomicTransaction.issue_asset(reissuable=None)` follows it.

## Switching between Testnet and Mainnet

An admin does this for the whole site in **Settings**. Everything goes live together:
swaps, markets, creating coins, pools, lending, savings, prices,
Hold'em, Quibloom and, with a Bitcoin node for Mainnet, bitcoin. The page that
confirms it lists this and what people still have open.

- Every record stays on the network it was made on. Nothing turns from test coins into
  real ones. Admins set up pools, markets, games and channels again on Mainnet.
- After a switch, jobs still finish games, payments and refunds on the other network, so
  keep both nodes running until nothing is open there.
- What people have in pools, loans, savings and Quibloom on Mainnet is out of their reach
  while the site is on Testnet. Don't switch back for longer than you need to.
- Going to Mainnet asks for the password and needs a Mainnet node that answers. Going back always works.
- Swaps are recorded in a message channel, and each network needs its own. After the first switch to Mainnet, make one
  under Wallet, message channels. Until then nobody can offer or accept a swap here.
- Back up the database and `.env` first.

## Stuck swaps

A swap stays in `settling` when the server could not tell whether its transaction
reached the network. Do not edit the row by hand first.

1. Observe. This never broadcasts:
   `python manage.py reconcile_swap_settlements --network testnet`
   (`--limit` caps the batch and `--min-age-minutes` skips recent swaps).
   It completes swaps found on chain and reopens those that can no longer happen.
2. If a swap is not on the chain, resend its **same** signed transaction, which
   cannot pay twice: add `--rebroadcast`. Swaps older than
   `--max-rebroadcast-age-hours` are skipped.
3. If it still needs an operator, check both parties' addresses in an explorer.
   Only when you are sure the transaction never happened, release it:
   `python manage.py reconcile_swap_settlements --release-offer <ID>`

Releasing a swap that did reach the chain lets the assets be offered twice.

## Uncertain orders

If an order's settlement outcome is unknown, look for the transaction in both
parties' address history before anyone places the order again.

The affected quantity stays reserved, so it cannot be filled twice.

1. `python manage.py reconcile_market_fills --network testnet` records fills found
   on chain and lists the rest. It never broadcasts and never releases on its own.
2. If you found the transaction yourself, record it:
   `python manage.py reconcile_market_fills --settle <ID> --txid <TXID>`
3. Only when you are sure it never happened:
   `python manage.py reconcile_market_fills --release <ID>`
   This refuses if the transaction is on the network. A fill with no recorded
   transaction id cannot be checked, so inspect both addresses first.

## Offers whose item did not come back

The background worker, `run_lightning`, sends back the item and the rest of the EVR when an offer ends, and
tries again until it works. `runserver` starts it by itself. If something is still held after a few
minutes, check that the worker runs and that the node answers. The seller sees the reason under My offers,
and it is saved as `error` on the offer's `OfferHold`. Never delete an `OfferHold` whose status is not
`closed`: it is the site's only record of whose items those are.

## Swap events missing from the message channel

Each event passes on the single channel token. Events in the same block reuse the
token's unconfirmed change, and the network allows a chain of about 25 of those per
block. Beyond that, or when IPFS or the node is down, a swap already sent still
completes and its closing event is saved with status `failed`. A swap that cannot
publish its opening event is refused and can be retried.

## Who pays network fees

People pay the network fees for what they do. The site's own addresses pay none of them.

| Action | Who pays |
|---|---|
| Publishing a step of a swap, or a new market or order | The person who took that step |
| The record that an offer expired | The person who made the offer |
| Settling a swap or a trade | The buyer |
| A dealer bet, the prize, and the public records of the hand | The player |
| Refunds and prizes of a player-against-player table | Taken from the entries |

The channel address and the dealer vaults still sign, but need no EVR for this. A
person without enough EVR is told so before a swap or a hand starts. If a winner
spends their EVR before the prize is sent, the hand stays `settling` until their
wallet has a little EVR again. Nothing is needed from you.

## Hands of the ended dealer game

No new hands are dealt. A hand that was open when the game ended is still played out:
its bet was paid when the cards were dealt, then the player stands, swaps a card or
doubles. Once no hand is open, send what is left in each vault back to the admin who
made the table: Arcade admin, Closed dealer tables.

| Status | Meaning | What to do |
|---|---|---|
| `awaiting_choice` | The bet is paid and the player has 5 minutes to choose | Nothing. The hand then stands by itself |
| `settling` | The choice is made and a payment is moving | Nothing. A prize the node refused is tried again |
| `settled` | Final | Nothing |
| `reconciliation_required` | The outcome of a payment is unknown, or it could not be recorded | Check it by hand, see below |

`finish_dealer_hands` stands for players who ran out of time and sends prizes that
are still due. Opening a table does the same for that table. A payment that was cut
off for more than 10 minutes is held for you, never sent again.

For a hand marked `reconciliation_required`, read `settlement_error`, then look for
its payments on the network:

- `spend_txid` is the bet. If it was never paid, no prize is owed.
- `double_status` `uncertain` means the second bet of a double. `reward_amount` is the
  doubled prize. It is owed in full only if `double_txid`, or a second payment of the
  same size from the player, is confirmed. If the second bet was not paid, the hand
  counts as Stand and a win owes half, rounded down to the asset's smallest unit.
- `reward_txid` is the prize. Check the player's address before paying anything.

Pay by hand what is owed and record the transaction id. The app never pays an
uncertain payment again. A held hand keeps its prize reserved in the vault.

Never show the `server_seed_secret` of an open hand or table to anyone. It reveals
the hidden cards.

## Player-against-player tables

People play Texas Hold'em against each other in the casino, with its chips. These tables send nothing
over the network. Free tables and tables with an entry in EVR can't be opened any more, but the ones that
exist can be finished. Each EVR table that was still open has its own address, which holds every entry until the game ends. The winner gets all of
them, minus the network fee. The entries are real coins on Mainnet.

`run_poker_tables` plays expired turns, checks entry payments, sends refunds and
prizes, and closes tables that nobody started. Open pages do the same work, so
this job matters most when everyone has left. A running game can't be cancelled.

The job never sends a payment again by itself when it isn't sure what happened. It
marks the payment `check`, keeps looking it up, and counts it in `need_a_person`.
Find these in the admin under poker tables and seats. If the payment turns up on
the network, the job clears the mark. If the transaction is still unknown to the
node after an hour:

- **Refund or prize:** run `run_poker_tables --retry-table <table id>`. The new
  payment spends the same entries, so the network can only accept one of the two.
- **Entry:** run `run_poker_tables --release-entry <seat id>`. This frees the seat.
  If that entry confirms later, the app does not return it. Send it back by hand
  from the table's address.

Both commands refuse to act on a payment the node can still find. Check that the
node is fully synced before you use them.

## Incidents

1. **Contain.** Pause broadcasts. If keys may have leaked, take the app offline.
2. **Preserve.** Copy the database, logs and node `debug.log` before changing anything.
3. **Assess.** Which wallets, which network, which transactions?
4. **Act.** For leaked wallet keys, move funds to new wallets at once. Rotating the
   encryption key does not help, because the wallet keys themselves are known.
   For other leaked secrets, rotate the secret and end all sessions.
5. **Tell users** what happened, what is at risk and what to do.
6. **Resume** only after reconciling, then write up the cause and the fix.
