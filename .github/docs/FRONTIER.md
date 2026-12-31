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

All numbers are defaults. An admin can change them when opening a town, and they are fixed after that.

- **A trip** lasts 1, 4 or 8 hours. What it brings is set aside from the wild when it starts. In a day, all quibs together find 1.2% of
  the berries, 0.5% of the timber and 0.1% of the crystals that are left, so the wild never runs dry. That is shared by strength, and
  never by fewer than 100 average quibs. Longer trips bring a little less per hour. Lunch costs berries and brings more.
- **Everybody starts with a free helper**, a quarter as strong as an average quib. It can only gather. All helpers together count as at
  most 10 average quibs, so many accounts gain nothing.
- **Weather** changes twice a day: a bloom brings 150%, a shortage 40%. Up to two **storms** a day last 20 minutes and take 30% of what
  quibs outside carry, less with guards and shutters. A warning comes half an hour before. No quib is ever hurt.
- The weather of a day is drawn before it starts. Its fingerprint is shown first, and the secret after the day.
- **Buildings** have 5 levels: the cabin (room for quibs), the cart (+8% haul a level) and shutters (15% less storm damage a level). The first
  level costs 200 timber, 50 crystals and 20 coins, each further one 2.2 times as much. Goods go back to the wild, coins to the chest.

See `work.py` and `build.py`.

## Market

There is one stall for each good, with coins and goods in it. The price is the one divided by the other, so each trade moves it. The town
stocks the stalls with 10% of the chest and never takes that out, so there is always somebody to trade with. First prices: berry 0.02,
timber 0.05, crystal 0.25.

A trade costs 1%. Four fifths of that stay in the stall for those who stock it, a tenth goes to the chest and a tenth to the guild that
holds the region. Whoever stocks a stall can get back less than they would have by keeping their goods, and the game says so.

See `market.py`.

## Savings and loans

**Savings** are lent to others. Interest for borrowers is 2% a year while nothing is lent out, 12% at 80% and 60% when all is. The town
keeps a tenth of it, savers get the rest. A loan that nothing covers any more is a loss for all savers.

**Loans** need security: a quib, goods, or both. A player can borrow up to 50% of what it counts for.

- **Debt is paid back first.** Wages, rewards, bonuses, treasure, fees of a region, and what a player gets for goods and quibs go to
  their open loans, before they reach the purse (`turn.earn`, option `repay_first`, 100%). Coins that they brought or saved are not touched.
- **A loan is in trouble** when the debt is above 75% of the security, or when it is older than 30 days (`loan_days`).
- **Goods in trouble:** anybody can pay off up to half of the debt at a time and gets goods worth 105% of that.
- **A quib in trouble is for sale at once.** Nobody has to confirm anything: one press buys it. The price starts at what the quib counts for
  and falls to the debt within 24 hours. The loan is paid from it, the town keeps 5%, the former owner gets the rest. Until somebody buys it,
  paying enough back stops the sale. The game tells a borrower when a loan comes close to trouble.
- A quib that is at sea or scouting when it is sold finishes that. What it brings belongs to the one who sent it.

**Prices for loans** can't be moved by one player in a hurry (`watch.safe_price`, `watch.held_price`). For borrowing counts the lowest of the last
hour's average, what scouts said, and a price that rises by at most 10% a day. For an open loan counts the higher of the averages of the last hour and
the last day. All security of one good together can be at most half of what lies in its stall.

What a quib counts for (100, 200, 500, 1,500 and 5,000 coins by rarity) is set by the admin. **Set it below what such quibs really sell for.**
Otherwise people borrow, never pay back, and the savers pay for it.

See `granary.py` and `lodge.py`.

## Guards and scouts

**Guards** protect everybody who is outside in a storm, by up to 60%, depending on how strong they are compared with those who gather. All guards
together get 0.3% of the chest a day. Leaving takes 24 hours.

**Scouts** report prices, in rounds of 4 hours. Each puts 5 coins behind the report. When at least three players report, those within 5% of the
middle share 0.1% of the chest, a quarter of it at most for one player. Whoever is more than 15% off loses half of the 5 coins, but never
with a report that is within 15% of the market. Reports stay secret until the round is over.

See `watch.py`.

## Expeditions

| | Hours at sea | Coins needed | Average quibs needed | Fails |
|---|---|---|---|---|
| Near Isles | 6 | 50 | 1 | 8% |
| Misty Deep | 24 | 200 | 3 | 25% |
| Far Reef | 72 | 1,000 | 8 | 45% |

A crew twice as strong halves the danger. A ship that comes home brings all coins back and a treasure of goods and of coins that earlier ships
lost. If it fails, the coins are lost: 70% to the wrecks, 20% to the chest, 10% to the guild that holds the harbour. Quibs always come home.
**On average a crew gets back fewer coins than it puts in**, about 98, 93 and 87 of 100 when the wrecks are full, and less in a new town. The game
shows chance and average before anybody joins. Sending coins needs the 18+ confirmation of the arcade.

The result is drawn from a secret whose fingerprint is shown when the ship is opened, and the list of the crew when it sails.

See `voyages.py`.

## Guilds and regions

Founding a guild costs 100 coins. It has up to 20 members. The town has five regions, and each gets a tenth of the fees made there.

A round lasts 3 days. Members put coins under a banner in a region. Coins count by how long they stand there, and guards add up to 20%. **All
of them come back** a day after the round. The guild with the most holds the region in the next round and gets its fees: 70% for the members by
their banners, 30% for the guild.

Once a week the council votes which stall gets 0.5% of the chest as a bonus over the next week. A vote counts by the strength of one's guards.

See `guilds.py`.

## Other copies of DeFi Tome

Open towns are listed in the arcades of other copies, and people there can play them as guests, like [the casino](CASINO.md). A guest wallet on
the site of the town holds what they bring, and can only send it home. A **caravan** (`/arcade/frontier/<town>/caravan/`, `caravans.py`) takes coins
or goods out of town and offers them in the market that all copies share. A town never takes the goods of another town: it has no price for them,
and anybody can make an asset.

## Unfinished transactions

`refresh_frontier` runs every 5 minutes with the [other jobs](OPERATOR_RUNBOOK.md). It settles what is on its way on both networks,
opens towns that are ready, and lets time pass in the open towns of the network that the site is on. Visits do the same for the town
that is visited, so without the job everything still happens, only later.

A payment that got no answer from the network stays open until the network has it, or until it can never be accepted any more. In that
case what it did in the town is undone.

## Checking it

    cd Tome
    python manage.py test Frontier

    python scripts/e2e_practice.py --evrmored /path/to/evrmored --only frontier
    python scripts/build_frontier.py --godot /path/to/godot

The first line runs the tests, the second one tries a town on a private network, and the third one builds the game after a change in
`games/frontier`. The tests use a small ledger in place of a node (`Frontier/tests/network.py`). A change to how something is paid for also has to be
tried on a real node on a private network.
