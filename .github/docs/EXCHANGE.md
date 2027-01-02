# Quib Exchange

A stock market game at `/arcade/exchange/`. App: `Tome/Exchange`.

## One market

The stock of a company is a coin: a new one made for it, or one that already exists. There is no share asset, no order book and no price of its own: buying, selling,
the basket, bets and growth all place or take orders in the ordinary market (`Listings`). The page of a market names the company behind its coin.
Starting a company opens the COIN/EVR market if there is none. A market that an admin closed stays closed.

## Starting a company

`Exchange/founding.py`. Two ways, on `/arcade/exchange/found/`, both in one transaction that the founder pays and signs with their own wallet:

- **A new coin.** Anybody with a wallet of this site. The coin is issued as `ROOT/NAME` under the site's main asset, reissuable, with
  the whole first supply and `COIN!` going to the founder. Evrmore burns 100 EVR for it.
- **A coin made before.** Only whoever has its `COIN!`, or an admin for a coin of the site's games. The coin is reissued with a quantity of 0,
  so only its metadata changes. Evrmore burns 1 EVR for that (100 EVR before Evrmore 2.0's rules are active).

Either way the founder also pays the founding fee (`EXCHANGE_FOUNDING_FEE_EVR`, 250 EVR by default) to
`EXCHANGE_FOUNDING_FEE_ADDRESS_MAINNET` or `_TESTNET`, or to the site's address that holds its main asset when those are empty, plus the network fee.
Change goes back to the founder.

**Only coins that more can be made of.** The details of the company go into the coin's metadata, and Evrmore only lets metadata change when a
coin is reissued, so a coin whose supply is fixed can't have a company. The page lists those apart and says why. The metadata follows the Evrmore
asset metadata specification (`ASSET_METADATA_SPEC.md`): the fields that a coin had stay, and the company goes under `practice.company` (name,
what it is for, what its quibs do, its vault, its terms). A coin of a Quibloom game keeps the rest of its `practice` part, and its game follows the new CID.

**The coin of a town.** An admin can list the coin of an open town of Quib Frontier in the same way (the site keeps its administrator token).
It becomes the company of that town (`Company.town`): the company page links the town, and the coin's metadata names it under
`practice.company.town`, with its pot and the hash of its rules, so anybody can check that the two agree. What lies in the town's pot is the site's,
so it counts for no dividend and no vote. A town's goods are not its coin and stay ordinary coins of the site's games.

**Whoever has most of the coin already runs it.** When a company starts around a coin that exists, the site looks who has it, as on an earnings day.
If somebody else has more than half of the coins in people's hands, and at least 20% of all there are, they run the company from its first day and are told.

The company is saved when the transaction is sent and shows as starting until it is in a block. If the network refuses the transaction, the company is
removed again, or closed if something already happened in it. Companies that were started before this, free and with coins of a fixed supply, keep running.

## Who has a say

- **The coin** belongs to whoever has its administrator token, `COIN!`. Only they can start a company with it, make more of the coin (if it is reissuable), and hand the token over.
  Admins can also start companies for coins whose token the site itself keeps. Those coins are made in their own game, not here.
- **The company** is run by its founder, or by somebody of this site who has more than half of the coins in people's hands, on average since the last earnings day.
  That has to be at least 20% of all coins there are, so that a few coins don't decide when most lie in games.
  They set the terms, which start after the next earnings day, unless somebody else is in charge by then. They can step down, and take charge again later.
- From 40% on, and again past half, the founder and whoever runs the company get a notice on every page and an email (if their address is confirmed).
- **Closing.** Only the founder, and only while they run the company and nobody else has more than half of the coins (`companies.why_not_close`).
  A company that was taken over is not the founder's alone to wind up, and starting a new one for the same coin puts the majority in charge again from its first day.
- A founder can hand `COIN!` to the holder of the majority. That can't be undone, needs the password and the name typed out.
- Whoever gets `COIN!` in another way, such as a swap, can claim to be the founder.

## Where the money comes from

Only from use or voluntary manager funding. Nothing is ever made for a company. Every town has its own currency and company; that currency is its company stock. There is no required shared payroll currency; each company funds wages in its own coin.

- **Trading fee**: 1% by default, 0 to 2%, set by whoever runs the company (`rules.TERMS`). Whoever takes an order pays it in EVR, as an output of the trade's own transaction:
  buyers on top of the price, sellers out of what they get. Whoever placed the order gets exactly their price.
  Fees below 0.005 EVR are left out. Coin/coin markets, swaps, bitcoin and orders taken from other sites have no fee.
- **Lunch**, paid in the coin by owners of quibs at work.

- **Funded wages**: whoever runs a company can contribute their own company currency via its password-confirmed payroll form, plus an EVR reserve for transaction fees. This opens a separate network-specific vault; only confirmed, spendable wage-currency contributions count. No wage amount is promised and no assets are created or converted. Ordinary stock and EVR earnings remain unchanged.

What the arcade games themselves earn does not go to companies: it already belongs to somebody by the rules of those games.

## Earnings day

`earnings.py`, normally every 7 days (3 to 30). The vault is read from the network, the network fee comes off, and the rest is split:

1. 40% (20 to 80, ±10 points by season) to the quibs that worked, by power and time. Talent, demand, lead and lunch multiply it.
2. The rest to every address with the coin, on this site or not, by their part of the coins, averaged over looks at random moments, 3 to 15 hours apart. Every look counts the same,
   however many coins there are, so making more just before the end changes little. Not counted: addresses of the site
   itself (games, offers, vaults, towns) and burned coins.
3. Shareholders vote how much of their part goes into growth. Who does not vote counts for the dividend. That buys the coin from the cheapest orders up to 5% above the usual price, only when at least three
   people made at least three trades, and never from the founder or manager. The usual price is the one below which a quarter of the EVR of the last 14 days was
   traded, at most that of the last 30 days, without trades under 1 EVR. It rises by at most half from one earnings day to the next. What was bought is shared out next time.
   **Everybody may sell alike** (`earnings.fair_shares`): like a buyback offered to all holders, each person may sell the company at most their part of
   the coins (on average over the term that ended) of what growth had when this term started. Someone who made up the price with accounts of their own,
   in a company's first week or later, can then only take out their own part of the growth money, which they would have got as a dividend anyway.
   Whoever had none of the coins sells nothing to it. What could not be spent stays for growth until no vote is for growth; then it goes to the shareholders.

The funded wage pool is calculated separately (`payroll.py`) on new earnings days. The manager sets a weekly funded payroll budget in the company’s own coin (zero means no new funded wages, without changing ordinary earnings). As with other terms, changes take effect after the next earnings day. The budget prorates to the company’s earnings period and is divided solely among working quibs by verified work points and the native asset’s exact divisibility. If the confirmed unallocated pool covers less than 30 days at the weekly rate, new wages are paced over 30 days, never exceeding the period budget or available funds. Reserved wages remain owed even when EVR fees are short; fee-only funding allows them to settle. Discretionary company buybacks pause while there is a shortfall in the 30-day company-coin budget or estimated fee reserve (including a pending budget increase); this does not draw from payroll, cancel dividends or ordinary earnings, or transfer funds from another town. The company page distinguishes confirmed funding, available balance, reserved or in-flight payments, and confirmed wages. Each company keeps its stock and payroll vaults separate and does not count its ordinary stock distributions as payroll. If a historical payroll is pinned to another currency, its existing funds and obligations settle unchanged; only EVR fee top-ups are accepted.

At closure, the last earnings day pays the agreed period budget up to the confirmed available funds, then returns unused contributions to their sending wallets (earliest contributions spent first); with no future periods, final wages need no 30-day damping. Closing waits for confirmation or enough network fees; fee-only top-ups remain available while settlement finishes. After reserved wages and refunds confirm, unsolicited wage currency goes to the founder and unused EVR fee reserve is shared back among fee contributors (proportional to their confirmed fee deposits), except an EVR remainder too small to justify a transaction. Shares below network dust are combined with the remaining contributors; if there were no fee contributions, unsolicited EVR returns to the founder. The refresh job continues processing that payroll after company trading has closed.

Parts are written down before they are sent, and a payment that fails is owed again. Less than 0.02 EVR in all waits for the next day.

Town companies compare only their own market price this week and the week before. Non-town companies retain the overall market season. For each, 5% up is a bull market, 5% down a bear market.

## Betting on a fall

Uses the lending of the Counting House in Quib Frontier (`Frontier.house.lending`): borrow the coin against EVR, sell, buy back, repay. It needs an open lending market for the coin and reported prices.
Coins that their creator can make more of can't be locked up for a loan, unless the site keeps their administrator token (`lending._require_no_more_of`).
Losses have no limit, and others may pay off an unsafe loan.

## Other sites

Open companies are told to other copies in a note with the topic `defi-tome-company` (`Casino/shared_games.py`). People there trade the coin through the shared market, and get dividends
at their own address. Quibs work, and shareholders vote, only on the site that runs the company.

## What has to be trusted

The site has the key of the vault, so it holds the earnings between two earnings days. Coins and quibs stay in their owners' wallets.

## Running and testing

- `python manage.py refresh_exchange`, every 5 minutes, is part of the regular jobs.
- `python manage.py test Exchange`
- `python scripts/e2e_chain.py --evrmored <path> --only exchange`
