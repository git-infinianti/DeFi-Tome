# Quib Frontier

Quib Frontier is the trading town of the arcade. Grown quibs work there: they gather goods, keep watch and sail on expeditions.
Players trade what they bring home, save, lend, and compete for the regions of the town in guilds. Admins can open as many towns
as they like, each with its own coin, three goods and rules. It is built on the [practice area](PRACTICE_AREA.md), like
[Quibloom](QUIBLOOM.md), and runs on the network that the site is on. On the test network nothing in it has money value.
**On the main network the coins, goods and quibs are real**, and everything works the same.

A town belongs to the network it was opened on. While the site is on the other network its pages are not there, and time stands
still in it. The public pages of statements stay.

## Opening a town

Go to Arcade admin, Towns, Open a town (`/arcade/frontier/manage/new/`). You need a node for that network that this site can
reach, IPFS running, and EVR in an admin's wallet.

A town needs a coin and three goods. Each of the four is one of these:

| What | What it costs |
|---|---|
| A new asset, `ROOT/NAME` under the main asset of the practice area | 100 EVR. The whole supply starts in the town. No more can be made |
| A coin in your wallet, not EVR | What you put in |

Unless you change it, a town starts with 1,000,000 coins and 10,000,000 of each good, with 2 decimal places. If you hold the coin
of an open Quibloom game or casino, the form suggests it, so that players use one coin in all games. New assets follow the
[metadata specification](ASSET_METADATA_SPEC.md) and carry the terms of the town. All of it is on IPFS, so without IPFS no new
asset can be made.

The form checks everything, tries out the first day of the town in the database, and shows the sum and what lies where before it
sends anything. **The rules are fixed from then on.** The options are in the `OPTIONS` of each part, see `Tome/Frontier/options.py`.

**Admins can't take anything out.** They can add coins to the chest and goods to the wild later, from their own wallet.

### Four payments

Evrmore allows one new asset in a transaction, so opening is up to four transactions, one after the other. `Ware.action` remembers
which were sent. The EVR for all of them is checked before the first one. If one is refused, or the site stops halfway, the page of
the town shows what is missing and has a button to go on. Nothing is paid twice. The admin who presses it pays for the rest, and a
coin that was to come from a wallet comes from theirs. If nothing was sent at all, the town can be given up and its name is free again.

The town opens once all four are in a block. While a payment has no answer from the network, nothing more is sent.

### Pausing

In a paused town time stands still. Nobody can do anything there, and everybody can still move everything to a wallet.

## What is on the network and what is not

- **On the network:** the coin, the goods, the quibs, and every shipment between a wallet and the town.
- **Counted by the site:** everything inside the town. That makes it quick and free, and it means that players trust the site while
  something is in town. The page "How this town works" (`/arcade/frontier/<town>/how/`) says so.

All coins and goods of a town lie at one address, the pot. The site has its key. `Account` says who owns what of it, down to the last
satoshi, and only `Turn` (`turn.py`) changes that. Every change is kept in `Event` and `Line`. The page of a town for admins compares
the sum of all accounts with what the network holds at the pot. If something is missing and nothing is on its way, pause the town first.

No coins are ever made for rewards. What is paid out was in the chest, or belonged to another player.

## The wharf

`/arcade/frontier/<town>/wharf/` moves things between a wallet and the town. Every move asks for the password and shows the full
name first. **The player pays each network fee.** The site never does, and change goes back.

- **Into town:** counts after one confirmation, once.
- **To a wallet:** taken off in the town before it is sent, one shipment at a time. The amount is rounded down to what the coin can be
  divided into, and the rest stays in town. If the network does not take the payment, it is all back in town.

### Statements

Each shipment to a wallet carries the hash of a statement, a JSON file on IPFS with everything that the player got and gave since the
shipment before: what it was, how much, and the balances at the start and the end. It has the hash of the rules and of the statement
before it, and names no player. The site adds it up again before it sends anything (`wharf.check_statement`). If that fails, or
IPFS is off, nothing is sent.

Anybody can open the page of a statement (`/arcade/frontier/statement/<number>/`), which adds it up once more, or download the file.
It shows that the amounts add up and that nothing was left out. It does not show that the site worked out each harvest or trade by the rules.

### Quibs

Only fully grown quibs can live in a town. A quib comes from a wallet and goes to its vault, the same address as while it plays in
Quibloom, with 0.04 EVR for its way back. When it leaves, that EVR pays the fee, and the rest goes to whoever owns the quib by then:
it can have been sold at the lodge. If fees rose above that, the wallet pays instead.

- A player needs a free place in their cabin.
- A quib can't leave while it works, or while it is security for a loan.
- While it lives in a town it can't play in Quibloom, be burned or be exchanged. Its stats stay as they are, and go with it to the wallet.

## Work and weather

Numbers to be filled in. See `work.py` and `build.py`.

## Market

Numbers to be filled in. See `market.py`.

## Savings and loans

Numbers to be filled in. See `granary.py` and `lodge.py`.

## Guards and scouts

Numbers to be filled in. See `watch.py`.

## Expeditions

Numbers to be filled in. See `voyages.py`.

## Guilds and regions

Numbers to be filled in. See `guilds.py`.

## Unfinished transactions

`refresh_frontier` runs every 5 minutes with the [other jobs](OPERATOR_RUNBOOK.md). It settles what is on its way on both networks,
opens towns that are ready, and lets time pass in the open towns of the network that the site is on. Visits do the same for the town
that is visited, so without the job everything still happens, only later.

A payment that got no answer from the network stays open until the network has it, or until it can never be accepted any more. In that
case what it did in the town is undone.

## Checking it

    cd Tome
    python manage.py test Frontier

The tests use a small ledger in place of a node (`Frontier/tests/network.py`). A change to how something is paid for also has to be
tried on a real node on a private network.
