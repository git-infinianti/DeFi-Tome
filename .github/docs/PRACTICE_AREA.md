# Practice area

Token pools, lending, savings and price reports, made only from Evrmore assets and the
node's own commands. It runs on the network that the site is on. Each network has its own main asset,
pools, pots, desks, prices and history, and real and test coins never meet. After a switch, what was made
on the other network waits there: it is shown again when the site is back. Checked with Evrmore 1.1.0 and the 2.0.0 testnet build.

## The idea

Evrmore has no smart contracts. It does have transactions that several people fund at once
and that happen completely or not at all. Every action here is one such transaction, made
with `createrawtransaction`, checked with `decoderawtransaction`, signed with
`signrawtransaction`, tried with `testmempoolaccept` and sent with `sendrawtransaction`.
Balances are always read from the network, never from the site's database.

| Feature | On the network |
|---|---|
| Main asset | One root asset, chosen at setup. The site's wallet holds its owner token |
| Token pool | An address with both coins, and shares `ROOT/POOL_X`. Whoever holds shares owns that part |
| Lending | An address with the coins, and receipts `ROOT/LEND_X` that grow in value with interest |
| Loan | A one-of-a-kind ticket `ROOT#LOAN-X`. Its holder can pay back and take the locked coins |
| Fixed savings | A one-of-a-kind certificate `ROOT#BOND-X`. Its holder is paid at the end |
| Changing savings | A deposit in the lending pot of that coin |
| Price source | A message channel `ROOT~PRC_X`. Each report is a message on it |

Shares and receipts can be sent to someone else, and tickets and certificates can also be
swapped like any other one-of-a-kind item. The exact terms of each asset are in its
metadata on IPFS, under `practice`, next to the fields of the
[asset metadata specification](ASSET_METADATA_SPEC.md).

What other copies of DeFi Tome have is on the same pages, marked "On another DeFi Tome site", and can be used
from here, also before anything is set up on this site. See
[SHARED_SWAPS.md](SHARED_SWAPS.md#pools-lending-and-savings-elsewhere).

## Setting it up

This is done once for each network. You need a node of that network that this site can reach, IPFS
running, and EVR in a staff account: real EVR on the main network. The network burns the cost of new assets.

| Step | Page | EVR |
|---|---|---|
| 1. Main asset | `/defi/testnet/setup/` | 500 |
| 2. A pool | `/defi/testnet/pools/open/` | 100 each |
| 3. A price source, then a price | `/defi/oracle/manage/`, `/defi/oracle/submit-price/` | 100 each, reports only a fee |
| 4. A lending market | `/defi/lending/open/` | 100 each |
| 5. A savings desk and its interest | `/defi/rates/open/` | What you put in |

A loan ticket or savings certificate costs the person who gets it 5 EVR. Wait for a
block (about a minute) after each step. Borrowing needs a price from the last 24 hours for
both coins; EVR itself is always 1.

People who are not staff can report prices with the permissions `Practice.add_pricereport`
and `Practice.change_pricesource`. The older `DeFi` price permissions no longer count.

## Limits to know about

- **The site holds the keys** of the pools, pots and locked coins. The network makes sure
  that a transaction happens as a whole, but loan limits, prices and end dates are only
  checked by the site before it signs. Whoever controls the server controls the coins.
- If locked coins fall below what a loan owes before anyone pays it off, the people who
  lent the coins bear the loss.
- A price is as honest as the people who report it. With several sources the middle one counts.
  A new loan has to be covered at the lowest and highest price of the last 24 hours, so a wrong report cannot
  empty a pot at once. Paying off an unsafe loan uses the price of now, so a wrong report can still cost
  borrowers their locked coins. Use at least three sources for coins that matter.
- An action counts as final after one block. If the network later drops that block and the transaction does not
  come back, the records of a loan or certificate have to be corrected by hand.
- Only the first person to use a pool's or pot's current amounts gets through. Others are
  asked to look at the new numbers. Many changes within one block (over about 20) have to
  wait for the next one.
- A certificate or ticket that is for sale is held by the site until it is sold or taken
  off sale, so it cannot be used in between.

## Evrmore 1.1 and 2.0

Assets are issued in the format both versions accept. On 2.0 an asset can carry a toll,
paid in EVR by whoever sends it; the practice area adds exactly what the network asks for. The
network does not count coins that go to an address which spends at least as many in the
same transaction, so putting coins into a pool is often free. An asset without a toll
works the same on both.

Version 2.0 refuses the `issue` output of `createrawtransaction` for one-of-a-kind assets
and channels ("remintable must be 0"), so for those the site writes that output itself.

## Unfinished transactions

An action is saved before it is sent. If the node's answer is lost, `refresh_practice`
(or the next visit to a practice page) finds out what happened, and sends the same signed
transaction again when the network does not know it. If the network refuses it, the records
that belong to it are taken back. A payment that spends the same coins can never happen twice.

## Checking it

    python Tome/manage.py test Practice
    python scripts/e2e_practice.py --evrmored /path/to/evrmored

The second one starts a private chain, uses every page the way a visitor would, and compares
the results with the node. Run it with both versions of Evrmore. Its `tampering` part follows
Evrmore's own [raw transaction test](https://github.com/EvrmoreOrg/Evrmore/blob/maintenance/test/functional/feature_rawassettransactions.py)
and shows that the network refuses a practice transaction that someone changed.
