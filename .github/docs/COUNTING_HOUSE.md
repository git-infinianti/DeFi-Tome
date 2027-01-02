# Counting House

The Counting House of [Quib Frontier](FRONTIER.md) (`/arcade/frontier/counting-house/`) has token pools, lending, savings and price
reports, made only from Evrmore assets and the node's own commands. Until January 2027 it was the practice area under `/defi/`;
those links lead here, and every pool share, receipt, ticket and certificate made there works here unchanged. It runs on the network that the site is on. Each network has its own main asset,
pools, pots, desks, prices and history, and real and test coins never meet. After a switch, what was made
on the other network waits there: it is shown again when the site is back. Checked with Evrmore 1.1.0 and the 2.0.0 testnet build.

Its game is [the Quibery](QUIBERY.md) (`/arcade/quibery/`), where grown quibs find orders in these pools, markets, desks and prices.

## The idea

Evrmore has no smart contracts. It does have transactions that several people fund at once
and that happen completely or not at all. Every action here is one such transaction, made
with `createrawtransaction`, checked with `decoderawtransaction`, signed with
`signrawtransaction`, tried with `testmempoolaccept` and sent with `sendrawtransaction`.
Balances are always read from the network, never from the site's database.

| Feature | On the network |
|---|---|
| Main asset | One local Counting House currency and issuer asset, chosen at setup. The site's wallet holds its owner token |
| Token pool | An address with both coins, and shares `ROOT/POOL_X`. Whoever holds shares owns that part |
| Lending | An address with the coins, and receipts `ROOT/LEND_X` that grow in value with interest |
| Loan | A one-of-a-kind ticket `ROOT#LOAN-X`. Its holder can pay back and take the locked coins |
| Fixed savings | A one-of-a-kind certificate `ROOT#BOND-X`. Its holder is paid at the end |
| Changing savings | A deposit in the lending pot of that coin |
| Price source | A message channel `ROOT~PRC_X`. Each report is a message on it |

Shares and receipts can be sent to someone else, and tickets and certificates can also be
swapped like any other one-of-a-kind item. The exact terms of each asset are in its
metadata on IPFS, under `practice` (its name from before, which other copies and older assets know), next to the fields of the
[asset metadata specification](ASSET_METADATA_SPEC.md).

What other copies of DeFi Tome have is on the same pages, marked "On another DeFi Tome site", and can be used
from here, also before anything is set up on this site. See
[SHARED_SWAPS.md](SHARED_SWAPS.md#pools-lending-and-savings-elsewhere).

## Setting it up

This is done once for each network. You need a node of that network that this site can reach, IPFS
running, and EVR in a staff account: real EVR on the main network. The network burns the cost of new assets.

| Step | Page | EVR |
|---|---|---|
| 1. Main asset | `/arcade/frontier/counting-house/setup/` | 500 new; 100 existing reissue (metadata only may cost 1 on activated 2.0) |
| 2. A pool | `/arcade/frontier/counting-house/pools/open/` | 100 each |
| 3. A price source, then a price | `/arcade/frontier/counting-house/prices/sources/`, `/arcade/frontier/counting-house/prices/report/` | 100 each, reports only a fee |
| 4. A lending market | `/arcade/frontier/counting-house/lending/open/` | 100 each |
| 5. A savings desk and its interest | `/arcade/frontier/counting-house/savings/open/` | What you put in |

Choose an existing reissuable main asset if you already have its control token in the staff wallet. Zero new units is allowed; you can fund the treasury from your own ordinary asset balance. New roots can have a chosen initial supply and decimal places. Treasury minting and transfers are separately password-confirmed.

A loan ticket or savings certificate costs the person who gets it 5 EVR. Wait for a
block (about a minute) after each step. Borrowing needs a price from the last 24 hours for
both coins; EVR itself is always 1.

People who are not staff can report prices with the permissions `CountingHouse.add_pricereport`
and `CountingHouse.change_pricesource` (called `Practice.…` before January 2027; people who had them keep them). The older `DeFi` price permissions no longer count.

## Limits to know about

- **The site holds the keys** of the pools, pots and locked coins. The network makes sure
  that a transaction happens as a whole, but loan limits, prices and end dates are only
  checked by the site before it signs. Whoever controls the server controls the coins.
- If locked coins fall below what a loan owes before anyone pays it off, the people who
  lent the coins bear the loss. Such a loan can still be paid off: the buyer gets all the locked coins and pays
  what they are worth without the reward, and the rest of the debt is recorded as the loan's shortfall. The pot
  stops counting it at once, so all lenders share the loss, instead of the last ones to take their coins out.
- A price is as honest as the people who report it. With several sources the middle one counts.
  See [what the prices are trusted for](#what-the-prices-are-trusted-for).
- An action counts as final after one block. If the network later drops that block and the transaction does not
  come back, the records of a loan or certificate have to be corrected by hand.
- Only the first person to use a pool's or pot's current amounts gets through. Others are
  asked to look at the new numbers. Many changes within one block (over about 20) have to
  wait for the next one.
- A certificate or ticket that is for sale is held by the site until it is sold or taken
  off sale, so it cannot be used in between.

## What the prices are trusted for

Evrmore knows no prices, so lending rests on a few assumptions. Each one, and what the site does about it:

| Assumption | What the site does |
|---|---|
| A report comes from the person it names | Only the holder of a `~PRC_` channel can send a message on it. Anyone can compare a report with the network on its page |
| One person can't count several times | Each person has one source that is turned on. Only the newest report of each source counts, and the middle of them is the price |
| Enough people report | `COUNTING_HOUSE_MIN_PRICE_SOURCES` (1 by default) sources must have reported a coin in the last 24 hours before it can be borrowed, locked up or paid off. Use 3 or more for coins that matter |
| A report is current | A report counts for 24 hours. Staff get an email when open loans use a coin with too few current reports, because then nobody can pay off an unsafe loan |
| A wrong report is noticed before it does harm | A new loan has to be covered at the lowest and highest price of the last 24 hours. An unsafe loan can only be paid off by someone else once it is unsafe at every price of the last `COUNTING_HOUSE_LIQUIDATION_WAIT_MINUTES` (60 by default), and it is then sold at the best of those prices for the borrower |
| A spot swap cannot set a loan's settlement price | Its price is shown beside the reports, and a report far from it needs a second yes. Existing loans still settle using their reported prices; for new town-currency loans there are additional admission checks below |

What is left: a majority of the sources can still agree on a wrong price, and in a real crash lenders wait up to
the wait before an unsafe loan can be sold. Both are choices for whoever runs the site.

## New credit involving a town currency

New Counting House loans involving a locally recognized town currency (either the coin lent or the collateral) must
pass a separately checked credit policy. It does not change any existing loan, the reported EVR settlement prices,
repayments, withdrawals, liquidations, or ordinary swaps. Other coins retain their current lending rules. An originating
remote site checks its own loans.

- At least three distinct current reporters (or the higher configured minimum) must have confirmed reports, continuously
  covering a 24-hour window when available. Each report starts at its observed confirmation, expires after at most
  24 hours, and only the newest report from each reporter counts. The median is weighted by elapsed time. Distinct
  reporter accounts are not proof of economically independent ownership; price collusion remains possible.
- The existing ten-minute scheduler observes local confirmed direct EVR pool outputs at a single confirmed chain tip,
  without counting pending vault transactions, and stores three days of samples. This is a sampled, confirmed-reserve time-weighted price estimate, not a trade-by-trade oracle. A shorter continuous warm-up of at
  least six hours is allowed until 24 hours of history is available; missing data is never filled in with a spot quote.
  Stale/gapped history, empty liquidity, a chain reorganization, price divergence, or missing independent reports pause
  new town credit. A live confirmed pool observation is checked again when quoting or recording a loan.
- New town-credit collateral is valued at the lower of the report and sustained pool prices; the borrowed side uses
  the higher. New LTV cannot exceed 30%, or the market's lower limit. Both locked collateral and outstanding borrowed
  principal use the same per-asset cap of 10% of the minimum observed pool depth, valued conservatively in EVR.
  A momentary liquidity deposit does not raise the historical cap. Pending closures and payments do not free exposure.
- The lending market also must retain liquid reserves. The maximum utilization for these new loans is the lesser of
  80% and the market's comfortable utilization, using confirmed cash and outstanding principal rather than treating
  future interest as cash. Limits are rechecked under a database lock before recording and broadcasting.
- In-town lodge loans retain their slow collateral-price and stall-size limits, and now keep at least 20% of the
  savings book available for withdrawals rather than lending every last coin. Historical town deeds still replay.

The optional TOWN_CREDIT_* settings in the environment can make these thresholds stricter (or extend the warm-up).
These are EVR/asset reserve ratios rather than fixed fiat-dollar budgets. They reduce, but cannot eliminate, liquidity,
price and reorganization risk; nobody should consider a credit limit a guarantee that their loan can be repaid.

## Evrmore 1.1 and 2.0

Assets are issued in the format both versions accept. On 2.0 an asset can carry a toll,
paid in EVR by whoever sends it; the Counting House adds exactly what the network asks for. The
network does not count coins that go to an address which spends at least as many in the
same transaction, so putting coins into a pool is often free. An asset without a toll
works the same on both.

Version 2.0 refuses the `issue` output of `createrawtransaction` for one-of-a-kind assets
and channels ("remintable must be 0"), so for those the site writes that output itself.

## Unfinished transactions

An action is saved before it is sent. If the node's answer is lost, `refresh_chain`
(or the next visit to a page of the Counting House) finds out what happened, and sends the same signed
transaction again when the network does not know it. If the network refuses it, the records
that belong to it are taken back. A payment that spends the same coins can never happen twice.

## Checking it

    python Tome/manage.py test Frontier.tests.test_house Frontier.tests.test_house_pools Frontier.tests.test_house_lending Frontier.tests.test_house_savings Frontier.tests.test_house_prices Chain
    python scripts/e2e_chain.py --evrmored /path/to/evrmored

The second one starts a private chain, uses every page the way a visitor would, and compares
the results with the node. Run it with both versions of Evrmore. Its `tampering` part follows
Evrmore's own [raw transaction test](https://github.com/EvrmoreOrg/Evrmore/blob/maintenance/test/functional/feature_rawassettransactions.py)
and shows that the network refuses a transaction of the Counting House that someone changed.


## Main-asset service fees

Opening a new token pool or lending pot, or registering a price source pays an additional whole unit of the confirmed local main asset by
default, to the Counting House treasury. This is the ordinary root asset, not its
owner token or a new fee coin. The fee transfers in the same on-chain transaction
as the service creation. The existing EVR issuance burns, network fees and pool swap fees are unchanged. Company founding is a separate service and its original EVR fee is unchanged. An existing position,
withdrawal, repayment, price report, settlement, or game action is not a new
service opening and owes no additional service fee.

Operators can configure `ROOT_SERVICE_FEE_TESTNET` and
`ROOT_SERVICE_FEE_MAINNET` independently in the site environment (or
`deploy/.env` with Compose); each defaults to 1, and 0 disables this fee for that
network. Set the amounts in whole units. The form names the asset and treasury,
and a changed quote must be reviewed before the site will send a transaction.
The fee applies only to services of this Counting House and not to company or town operations.

The main asset must be circulating for users to pay these charges. New asset setup allows an initial supply and decimal places. Existing-asset setup can update metadata and assign the control token without minting any units, or reissue a chosen amount. The admin can fund the issuer treasury from their own existing units, distribute ordinary treasury units to their wallet, or explicitly reissue more. No control token is moved by ordinary funding or distribution. Fee collection does not mint or distribute more root automatically. Existing asset-imposed EVR transfer tolls, if any, still apply.
The confirmed Counting House main asset is its own currency, not ordinary local company stock, so it cannot be used to found a company and overwrite its metadata. Other eligible coins remain available.

## Indicative asset values

The wallet and explorer show an ordinary asset's estimated unit value in EVR
and its USD equivalent, using the shared public EVR quote. The wallet also
shows each priced holding's estimated total. The Counting House price page
shows USD equivalents alongside its existing EVR prices. Nothing in this
feature changes a trading price, loan decision, or transaction.

For the wallet and explorer, a confirmed, unexpired median price report on the
asset's own network is preferred, provided the existing minimum number of
active sources is met. When no such report exists, a funded direct EVR pool can
provide a labeled reserve-ratio spot estimate. This is not the amount a large
sale will receive. Pool estimates come from a read-only per-network job every
ten minutes; snapshots older than 30 minutes or from a different network are
not used. A node outage does not block wallet rendering. No price is fabricated
for an unpriced asset, special asset, or coin lacking an EVR price anchor; no
USD value is displayed if the real EVR reference is unavailable or divergent.
Mainnet and testnet have their own Counting House data. Both use the same
real EVR/USD conversion for display, and all testnet valuations are simulated.

### Liquidity depth and initial ratios

Every funded pair shows the approximate maximum input (for each direction)
that would have at most 2% constant-product curve impact, excluding the
separate fee, output-divisibility rounding and execution slippage. The depth
indicator scales with real reserves and the configured pool fee, not an
absolute amount of EVR or a token supply. About 50 times the intended typical
swap on each side is a practical initial target; the first depositor still
chooses the reserve ratio. Where both assets have an indicative EVR value in
the Counting House, an empty pool shows their relative EVR-value ratio as an
optional starting guide. If either is unpriced the ratio is not fabricated.
No fixed peg, enforced liquidity minimum or blocked swap is introduced. The
preview explicitly warns above 2% curve impact and flags above 5% as high.
