# Everything on every copy of DeFi Tome

Anyone can run DeFi Tome from this repository. Open swaps, markets, market orders, pools, lending, savings and prices
on one copy show up on all the others, and people can use them there.

This works between all copies, also those without a public address: each one only talks to its own node and
to the relays. That goes for games too: a game runs on the site that opened it, and when that site has no address, each page and
each move goes over the relays, encrypted. See [CASINO.md](CASINO.md#sites-without-an-address).

## What you need

- An Evrmore node of your own for the network, as for the rest of the site. Offers from other copies
  are checked on it, so without one none are shown.
- Nothing else. `python Tome/manage.py runserver` does the work in the background. If you start the
  site another way, also run `python Tome/manage.py run_lightning`. In Docker, the `sharing` service does it.
- The same network, Testnet or Mainnet, as the copies you want to see. Admins choose it in Settings.
  With `MAINNET_BROADCAST_ENABLED=False`, a copy on Mainnet sees others but shares no swaps and orders.

If something is missing, wait a minute or two and run `python Tome/manage.py site_status`, or `./test-site.sh status`
in Docker. The line **Other copies** says whether the relay answers, what this copy sent in the last 15 minutes,
and what others sent, also on the other network.

Each database has its own identity on the relay. Don't start a second site from a copy of a database: the two
would take each other for themselves and show nothing of each other.

`EVRLIGHT_RELAYS=off` in `.env` turns sharing off. Two copies see each other
while at least one relay that both use works. Without the setting, all use the same four, listed below.

## What is shared

| What | Seen on other copies | Can be taken there |
|---|---|---|
| Item for EVR or a coin | Yes, on copies that are on the same network | Yes |
| Anything for test bitcoin, if the seller allows it | Yes, on Testnet | Yes, see [LIGHTNING.md](LIGHTNING.md) |
| Open limit orders, to buy and to sell | Yes, the best 40 of each side of a market | Yes, all of it or a part |
| Markets, their latest price and the last 500 prices for the chart | Yes | |
| Open casinos | Yes | On the site that opened it, as a [guest](CASINO.md#players-of-other-defi-tome-copies) |
| Quibloom games and casino Hold'em tables that wait for players | Yes | On the site that opened it, with a [guest wallet](CASINO.md#quibloom-and-holdem) |
| Towns of Quib Frontier | Yes, by copies that know towns | On the site that opened them, with a [guest wallet](CASINO.md#quibloom-and-holdem) |
| Token pools: swaps, putting coins in, collecting fees, taking out | Yes | Yes |
| Lending: lending, borrowing, paying back, paying off unsafe loans | Yes | Yes |
| Savings desks and certificates | Yes | Yes |
| Reported prices | Yes | They count for loans on the site that they were reported on |
| Stop-loss orders | No | No |
| Offers to one person | No | No |

An order from another copy is filled by picking it. Limit, market and stop-loss orders are only matched with
orders on the same site, because a site can't promise an answer for another one.

A market that is only on other copies has the same trading page as one here. There, **Market** leads to the
best order, which is filled after the person has seen the whole trade. **Limit** opens the market on this site
with the person's own order, which the other copies then show. A market that an admin closed here stays closed.
Past prices come from the site with the market. Nobody can check them, so they are only used for the chart.

While an item is up for swap, it waits at an address of the site that was made for this offer alone, with
1 EVR for network fees. An offer on the relay names the item, the price, the end date and that address, never a
username. An offer without an end is sent with a date a year ahead, which moves along each time it is
repeated, so copies that have not been updated can read it too. An order names the coins, the price, the open
amount and the address of whoever placed it, because the coins of a market order stay in the wallet. The relay is public, and anyone can keep a copy.

## How it stays safe

- **Nothing is believed.** The site's own node must confirm that the address holds the item and signed
  this very offer for the site that shows it. A copied, changed or invented offer is dropped.
- **Nobody goes first.** The buyer's copy builds the whole swap and signs the buyer's half. The seller's
  copy checks it, adds the other half and sends it. The network takes both or neither.
- **The seller's copy signs only a fair swap**: exactly the item, nothing else of the seller's, for at
  least the price, while the offer stands.
- **An ended offer is over.** No half signed by the seller ever leaves their site.
- A payment from another copy arrives at the address of the offer. The seller's copy sends it on to their
  wallet with the rest of the EVR, and that EVR pays the fee.
- The buyer pays the network fee of the swap. A copy that has been silent for 15 minutes disappears from the list,
  because it could not answer.

For market orders, the same rules hold, and:

- **An amount is sold once.** The site with the order puts the amount on hold before it sends the trade. Of two
  people who want the same amount, the first one gets it, and the other one pays nothing.
- **Whoever fills the order pays the network fee.** The person who placed it gets and gives exactly what the
  order says.
- **A trade without an answer can be withdrawn** under My orders. That sends a coin the trade needs back to its
  owner, so the other site can't finish the trade later. The same order can't be tried again before that.
- **A trade that may not have arrived is cleared up by itself.** The site with the order looks for it, sends it
  again, or frees the amount once the trade can no longer happen.
- Trades with people elsewhere don't set off stop-loss orders and don't count for the value of game coins.
  A stranger can pick any order, however far from the market.
- The latest price of a market elsewhere is what that site says. A transaction must exist for it, but people
  can trade with themselves at any price.

A copy is on Testnet or on Mainnet, as its admin chose in Settings. It shows, shares and settles swaps
of that network only, so test coins and real coins never meet. On Mainnet, it signs away a seller's real
item or coins by itself once another copy sends a valid payment. `MAINNET_BROADCAST_ENABLED=False` in `.env` and
a restart stop everything that sends real coins; offers can then only be looked at.

## Pools, lending and savings elsewhere

The copy that has a pool, pot or desk holds its keys. So both copies take part in each transaction (`Tome/Practice/elsewhere.py`):

1. The visitor's copy asks, in a private message, and names the addresses of the person. It sends no username.
2. The other copy works it out as for its own people, and answers with the transaction, unsigned.
3. The visitor's copy looks up every coin in it. It signs only if the person gives at most, and gets at least, what they
   agreed to on the page, and the network fee is no more than twice what this copy would pay.
4. The other copy checks that this is the very transaction it made, adds its own signatures and sends it.

This usually takes less than a minute. The page and **Your history** say how it ended. The rest to know about:

- What a pool or pot holds is read from the own node. Loans, interest rates and prices are what the other site says.
- **Whoever runs the other site holds what is in its pools and pots.** Each page says when something is on another site.
- A copy signs nothing with an address of its own for a stranger: a request that names one is refused.
- A site can answer 40 requests of one other site in 5 minutes, and 300 in all.
- When a site is gone for good, so is the way to its pools. Shares, receipts and tickets stay in the wallet.

To let other copies use something new, register it with `@doer('name')` there and call `ask()`.

## Quick questions between copies

`Tome/DeFi/calls.py` asks another copy something and has the answer within a second or two, for games. Its
docstring says how to use it and what to count on.

## The relays

Copies meet on [Nostr](https://nostr.com) relays. These are used at the same time, so one that is down doesn't matter:

| Relay | |
|---|---|
| `https://defitome.com/relay/` | The main one, part of DeFi Tome |
| `wss://nostr4evr.evrmorecoin.org` | The Evrmore community's, which EvrLight Desktop uses |
| `wss://nos.lol`, `wss://relay.primal.net` | Large general ones |

Public relays limit how much one site may send. So each `wss://` relay gets at most 10 notes a minute, and an unchanged
note only every 9 minutes. When one says it gets too much, its notes wait, for a minute at first and up to
15 minutes if it goes on. Private messages always go out. What a relay missed is sent to it later, and the Terminal shows a
warning about a relay only once in 6 hours. Relays of DeFi Tome sites have no such limit here.

**Every copy has a relay at `/relay/`** (`Tome/Lightning/relay_site.py`). It needs no setup, no other program and no open port, because
the messages of Nostr travel in ordinary web requests. Apps that only speak WebSocket can't use it. To meet on
a copy of your own as well, add its address to `EVRLIGHT_RELAYS`, together with the ones above.
A list in `.env` with only the public relays above gets the main one added, because it is from before there was one.

Anyone can write to it, so it only takes signed notes of DeFi Tome and EvrLight apps, up to 60 KB each. It holds at most 48 MB,
in memory: private messages for 10 minutes and the rest for an hour. One address on the internet can make 600 requests
and send 1,500 notes a minute. After a restart it is empty, and the copies fill it again within 5 minutes.

## Test

```bash
python scripts/e2e_regtest.py --evrmored PATH --only other-sites,other-markets
```

This runs two copies, or three for the markets, with their own databases on a private network, with a relay on this computer. Add `--mainnet` to
put both copies on Mainnet, still on that private network with worthless coins.

For pools, lending and savings, two copies use each other's over the relay that is part of the site:

```bash
python scripts/e2e_practice.py --evrmored PATH --only others
```
