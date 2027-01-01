# Quib Frontier

Quib Frontier is the trading town of the arcade. Grown quibs work there: they gather goods, keep watch and sail on expeditions.
Players trade what they bring home, save, lend, and compete for the regions of the town in guilds. Admins can open as many towns
as they like, each with its own coin, three goods and rules. Its [Counting House](COUNTING_HOUSE.md) has pools, lending, savings and prices on the network itself. Towns are built on the same transactions, like
[Quibloom](QUIBLOOM.md), and run on the network that the site is on. On the test network nothing in it has money value.
**On the main network the coins, goods and quibs are real**, and everything works the same.

A town belongs to the network it was opened on. While the site is on the other network its pages are not there, and time stands
still in it. The public pages of statements stay.

## Opening a town

Go to Arcade admin, Towns, Open a town (`/arcade/frontier/manage/new/`). You need a node for that network that this site can
reach, IPFS running, and EVR in an admin's wallet.

A town needs a coin and three goods. Each of the four is one of these:

| What | What it costs |
|---|---|
| A new asset, `ROOT/NAME` under the main asset of the site (set up at the Counting House) | 100 EVR. The whole supply starts in the town. Reissuable unless an admin fixed new coins in Settings |
| A coin in your wallet, not EVR | What you put in |

Unless you change it, a town starts with 1,000,000 coins and 10,000,000 of each good, with 2 decimal places. If you hold the coin
of an open Quibloom game or casino, the form suggests it, so that players use one coin in all games. New assets follow the
[metadata specification](ASSET_METADATA_SPEC.md) and carry the terms of the town. All of it is on IPFS, so without IPFS no new
asset can be made.

The form checks everything, tries out the first day of the town in the database, and shows the sum and what lies where before it
sends anything. The options are in the `OPTIONS` of each part, see `Tome/Frontier/options.py`. An admin can change them later under
**Change the rules**: the change is a `rules` deed of the town record, which every guard does again with the same checks, and a line of
the [money record](MONEY.md). Options marked `fixed=True` (the first prices and the first stall and Granary shares) only decide how a
town starts and can't change. A statement from before a change still checks: its fingerprint is one the town had.

**Admins can't take anything out.** They can add coins to the chest and goods to the wild later, from their own wallet.

### Four payments

Evrmore allows one new asset in a transaction, so opening is up to four transactions, one after the other. `Ware.action` remembers
which were sent. The EVR for all of them is checked before the first one. If one is refused, or the site stops halfway, the page of
the town shows what is missing and has a button to go on. Nothing is paid twice. The admin who presses it pays for the rest, and a
coin that was to come from a wallet comes from theirs. If nothing was sent at all, the town can be given up and its name is free again.

The town opens once all four are in a block. While a payment has no answer from the network, nothing more is sent.

### Pausing

In a paused town time stands still. Nobody can do anything there, and everybody can still move everything to a wallet. An owner can take out a
quib that is rented to somebody else then, because its time would never be up. The renter gets no coins back for the days that are left.

## What is on the network and what is not

- **On the network:** the coin, the goods, the EVR for artisans, the quibs, and every shipment between a wallet and the town.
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

Only fully grown quibs can live in a town, except in the daycare (below). A quib comes from a wallet and goes to its vault, the same address as while it plays in
Quibloom, with 0.04 EVR for its way back. When it leaves, that EVR pays the fee, and the rest goes to whoever owns the quib by then:
it can have been sold at the lodge. If fees rose above that, the wallet pays instead.

- A player needs a free place in their cabin.
- A quib can't leave while it works, while it is security for a loan, or while it is rented to somebody.
- While it lives in a town it can't play in Quibloom, be burned or be exchanged. Its stats stay as they are, and go with it to the wallet.

## Work and weather

All numbers are defaults. An admin can change them when opening a town, and later under **Change the rules**.

**Burning** (`burning.py`): `fee_burn_percent` (30% by default in new towns) of every fee for the chest is destroyed instead: the
fee of a trade, of renting a quib, of selling a quib for its loan, of founding a guild, and the coins that buildings cost. Those coins
go to the owner `burned`, from which no rule moves anything. They stay in the pot, so `check_money` still adds up, and the town page
and the money record count them. Towns from before keep every fee in the chest (missing = 0).

- **A trip** lasts 1, 4 or 8 hours. What it brings is set aside from the wild when it starts. In a day, all quibs together find 0.3% of
  the berries, 0.12% of the timber and 0.03% of the crystals that are left, so the wild never runs dry. That is shared by strength, and
  never by fewer than 100 average quibs. Longer trips bring a little less per hour. Lunch costs berries and brings more.
- **Everybody starts with a free helper**, a quarter as strong as an average quib. It can only gather. All helpers together count as at
  most 10 average quibs, so many accounts gain nothing.
- **Weather** changes twice a day: a bloom brings 150%, a shortage 40%. Up to two **storms** a day last 20 minutes and take 30% of what
  quibs outside carry, less with guards and shutters. A warning comes half an hour before. No quib is ever hurt.
- The weather of a day follows from the hash of an Evrmore block that nobody had found yet when that day was planned, so no site can choose it or know it before. The page shows the block afterwards.
- **Buildings** have 5 levels: the cabin (room for quibs), the cart (+8% haul a level) and shutters (15% less storm damage a level). The first
  level costs 80 timber, 20 crystals and 10 coins, each further one 2.2 times as much. Goods go back to the wild, coins to the chest.

See `work.py` and `build.py`.

## Rich in one good, short of another

No two places have the same land. A town is **rich in one good**: the wild there gives 25% more of it a day. It is **short of another**,
which the wild gives 25% less of (`specialty.py`, options `rich_good`, `rich_percent`, `poor_good`, `poor_percent`). That is one factor in what
every quib finds, so trips, lunch, food and repairs follow it. What a town is short of gets dearer in its market, and what it is rich in cheaper.

- The admin chooses both goods, or none, or leaves them to the site. Then the site picks two different goods from the SHA-256 of the name of the
  town and its four assets, before the rules are stored. So the rules, their fingerprint and the public record name the goods themselves.
- A town can't be rich in the good that it is short of.
- The town screen says it under the map ("Rich in Timber, short of Crystal"), and so do the arcade, "How this town works" and the list of
  towns that other copies see. That list carries it as a tag of its own, which older copies ignore.
- In 60 days of play with each pair, prices stayed within half and double of where they started. At 30% the good that a town is short of
  rose to 2.2 times, so the default is 25%.

Towns opened before this have neither and find what they always found.

## Storm insurance

Players can insure their trips against storms (`insurance.py`). **Only towns opened since this came have it.** It is a mutual pool: only
premiums fill it, and it pays only what it has. The chest is the town's central bank and stays out of it: it never pays a claim, never lends
to the pool and never takes its coins. All numbers are defaults.

- **A policy** is so many coins of cover for up to 7 days. The premium is paid into the pool at once. Cover starts 48 hours after buying,
  and nobody can buy while a storm or its warning is on. The storms of a day follow from a block that is mined about ten minutes after the day
  before begins, so whoever reads the blocks knows them up to 48 hours ahead. With this wait nobody can know a single storm of the time that
  they buy cover for.
- **Every trip uses it.** A trip that leaves while a policy is in force takes cover from it, hit or not: its worth at the steady price of its
  good times its hours out of 8. An 8 hour trip needs all of its worth, a 1 hour trip an eighth, since storms catch trips by the time they are
  outside. A trip with too little cover left is covered in part. Salvage trips never meet a storm.
- **Only the quibs that the player had when they bought it**, and kept since. A quib that arrives later, or is rented out or in after that,
  needs a new policy and its wait. So nobody can rent a quib to an insured second account just for the trips that a storm will hit. A rented
  quib is insured by its renter, only for the part of its hauls that they keep. Its owner can't insure it.
- **A claim** pays 75% of what a storm took, valued at what the trip was worth when it left, times the part of it that is covered. It is paid
  in the turn of the storm. When a storm's claims are more than the pool has, everybody gets the same part of theirs, and the rest is not
  paid. Since a claim is always less than what the storm took, nobody gains from being hit.
- **The rate** comes from experience: over the last 28 days, what storms took of all trips that came back, insured or not, against the
  cover that they needed. It is the larger of 1% and that loss ratio times 75%, and 25% more for the reserve, so policies pay back about 80%
  of premiums on average. While the pool has more than 3 times what claims asked in those 28 days, the 25% is dropped.
- **Prices** are the steady price: the lower of the slow price (up by at most 10% a day) and the average of the last day. Claims go by the
  worth of the trip when it left. So a price that somebody pushes for a moment changes neither.
- **Public storm relief** from the budget (where a town has taxes) pays only on what insurance did not: what a storm took, less what the
  pool paid for it. That is how public relief works in most countries, and it keeps a storm from ever bringing more than it takes. So the budget
  never backs the pool, but a claim that the pool could only pay in part gets relief on the rest.

Premiums and claims are lines in the record (`insure`, `insurance_paid`), so they are in the statements that go to IPFS, and every site that
replays the town gets the same pool. The watchtower has a tab for the pool and for buying cover, and the work sheet tells how much cover is left
and what a storm cost and the pool paid.

## Food and wear

Goods are used up all the time, so gatherers always have buyers (`upkeep.py`). **Only towns opened since this came have it.** Older towns keep their rules.

- **Food.** A quib eats berries: 12% of what an average quib finds in a day. Players feed all of their quibs or some of them for 1, 3 or 7 days ahead.
  A hungry quib still works, at 50% of its strength, and is never hurt or lost. It can't keep watch or go to sea. On guard, at sea and while scouting it is fed there, and its
  own food waits. The first day in town is free, once for each quib. The helper eats nothing.
- **Tools** are a building like the cart. Each level brings 6% more timber and crystals.
- **Wear.** The cart, the tools and the cabin lose their effect bit by bit over 1000 hours of trips, and the shutters with storms. A worn cabin still holds
  all of its quibs, but they eat up to half more. A repair makes a building as new and costs timber and crystals: up to 25% of what the building brought.

What is used up goes back to the wild, where it can be found again. So nothing disappears, and the supply stays what it was.

## Renting quibs

A player can offer a grown quib for up to 14 days, for coins a day, for a share of up to 90% of what it brings home, or for both (`rentals.py`). All towns have it.

- The renter pays for all days at once. 5% goes to the chest. The renter needs a free place in their cabin and feeds the quib.
- A rented quib only gathers and salvages. The renter can't sell, pledge, lend or take it out, and no loan of theirs can reach it. The place of the owner in their cabin stays free for it.
- Runes that it has stay on it, and wear out with the work. Nobody can change them, or use it as an artisan, until it is back.
- It goes back by itself when the time is up. A trip has to end before that.
- The renter can give it back earlier, without getting coins back. An owner who asked only for a share can call it back when it did nothing for 2 days.

Players who trust each other can avoid the fee by paying with a gift. That is known, and left as it is.

## The daycare

Grown quibs raise eggs and baby quibs of any player (`daycare.py`). **Only towns opened since this came have it** (`daycare_places` above 0).

- **Bringing one.** An egg or a baby comes from a wallet at the wharf like any quib, and takes a place in the cabin. An egg hatches when it arrives.
  A quibling can't work, be security or be rented out until it is grown. Its owner can take it back to their cabin, or out of town, at any time.
- **How long.** Twice the time that it had left to grow up in the Quibloom game that it comes from, and a day: 2x + 1 days for a baby that takes x days there.
  It only grows while a caretaker looks after it.
- **Caretakers.** Any player gives a grown quib of their own the job. It looks after up to 3 quiblings of anybody, and can stop at any time: its quiblings then
  wait for another caretaker, with the care that they had. The first to pay is the first to get a place.
- **Upkeep.** Paid ahead, in EVR that the owner brought into the town, for 1 to 60 days. In all it is 10% more than what the game of the quib asks in EVR upkeep
  for the days that it had left to grow there, spread over its longer time here, and at least 0.01 EVR a day. It goes to the owner of the caretaker for each second of care.
  What is not used goes back when it is grown or taken home.
- **Unpaid.** When what was paid ahead runs out, the quibling goes back to its owner's cabin, still a baby, and keeps its care. Nothing is lost. It goes on once they pay again.
- **Skill.** Each quibling that a caretaker raises in the town makes it more skilled, up to 10. A fully skilled one costs 50% more a day, and the quibs that it raises
  are 5% stronger as long as they live in that town. The price of a quibling stays the same while one caretaker looks after it.
- **Growing up.** It grows into the form of the same path as its caretaker: sun-fed, moon-fed, or like a quib raised with little care. It is then a resident of the
  town, ready to work, and in a town where players start with a grown quib its owner has started.
- **Proof.** Every step is a deed in the record of the town, which the sites that guard it do again. When a quib that grew up here leaves, it gets a new record of
  its stats from Quibloom, stored on IPFS and carried by the transfer, with `pet.daycare`: the town, its pot, when it was grown, the asset of its caretaker and its care.
  Only the site of the quib knows its game, so how long it takes and the upkeep of its game are in the record when it arrives, like its strength.

## Market

There is one stall for each good, with coins and goods in it. The price is the one divided by the other, so each trade moves it. The town
stocks the stalls with 10% of the chest and never takes that out, so there is always somebody to trade with. First prices: berry 0.02,
timber 0.05, crystal 0.25.

**The town buys too:** each half hour it spends a little of the chest at every stall, 0.2% of the chest a day in all (option `town_buys`), and the goods
go back to the wild. Without it everybody only sells. In a simulation of 60 days prices then fell by 84 to 95%. See [the simulation](QUIB_ECONOMY.md).
A town that was opened before this option buys nothing.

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
the last day. All security of one good together can be at most a tenth of what lies in its stall.

What a quib counts for (50, 100, 250, 750 and 2,500 coins by rarity) is set by the admin. **Set it below what such quibs really sell for.**
Otherwise people borrow, never pay back, and the savers pay for it. A new quib costs 5 EVR, whatever its rarity, so these numbers are only safe while a coin is worth less than about 0.06 EVR.

See `granary.py` and `lodge.py`.

## The Counting House

`/arcade/frontier/counting-house/` is the part of Quib Frontier that lives on the network itself: token pools, lending, savings
and price reports, all made of Evrmore assets. A pool share, a lending receipt, a loan ticket or a savings certificate is an asset in the
player's own wallet, which they can send or swap. Inside a town the site keeps count instead, which is quick and free. The two don't
mix: coins and goods go through the wharf to a wallet first, and the wharf shows what the Counting House has for them. Quib Exchange
borrows from its lending for bets on a fall, and the casino refills chips from its pools. The Counting House was the practice area
under `/defi/` until January 2027, and its old links lead here. See [how it works](COUNTING_HOUSE.md).

## Guards and scouts

**Guards** protect everybody who is outside in a storm, by up to 60%, depending on how strong they are compared with those who gather. All guards
together get 0.1% of the chest a day. Leaving takes 24 hours.

**Scouts** report prices, in rounds of 4 hours. Each puts 5 coins behind the report. When at least three players report, those within 5% of the
middle and of the market share 0.01% of the chest, a quarter of it at most for one player. Whoever is more than 15% off loses half of the 5 coins, but never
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
shows chance and average before anybody joins. Who takes a break from betting can only send quibs.

The result follows from the hash of an Evrmore block that is found 10 blocks after the ship sailed, together with the crew list
when it sailed. Nobody can know it before, and anybody can check it afterwards. A block counts once 6 others follow it. Ships that
sailed before this version still use the older secret with a fingerprint. Without a node nothing sails and no new day begins.

In towns opened since the option `voyage_food_waits` came, a quib's own food waits while it is at the pier, at sea and resting after
a lost ship, and a crew stays aboard a ship that is due until its block is known. A ship without enough coins or crew is called off
on time even without a node, because that needs no block. Older towns keep their rules.

See `voyages.py`.

## Guilds and regions

Founding a guild costs 100 coins. It has up to 20 members. The town has five regions, and each gets a tenth of the fees made there. A town with a night district has a sixth, the Night Market.

A round lasts 3 days. Members put coins under a banner in a region. Coins count by how long they stand there, and guards add up to 20%. **All
of them come back** a day after the round. The guild with the most holds the region in the next round and gets its fees: 70% for the members by
their banners, 30% for the guild.

Once a week the council votes which stall gets 0.1% of the chest as a bonus over the next week. A vote counts by the strength of one's guards.

See `guilds.py`.

## Taxes and the town budget

A town runs like a country with a central bank and a treasury kept apart (`taxes.py`). **Only towns opened since this came have it.**

- **The chest is the central bank.** It holds the money of the town, pays guards their wages and buys goods by the rules fixed when the town
  opened. Nobody votes on it, and the budget can never take anything from it.
- **The treasury is the government.** It only has what taxes bring in and can't borrow. The players who pay the taxes decide how it is spent.

**Taxes**, in the town's coin:

- **Sales tax** on every trade at a stall, 0.5% at the start, on top of the fee. A buyer pays it out of the coins they give, a seller out of
  the coins they get. The game shows it before the trade and counts it like the site (`MarketMath.taxed`, `tests/samples/taxed_cases.json`).
- **Income tax**, 5% at the start, on guard wages, pay for scouting, the fees of a region, rent, interest of fixed savings, pay for repairing
  runes, tips of the night shift and the bonus of a stall. It is taken in the same turn, before the rest pays loans. Selling goods or quibs is
  not income, and neither is what the budget itself pays. Sales on the notice board and the daycare's upkeep in EVR are not taxed.

**The budget** has rounds of 7 days. During a round everybody who has started can vote on the two tax rates, up to 2% and 20%, and on how the
treasury is shared out. When it ends:

1. A vote weighs what its player paid in taxes during the last 4 rounds. Many accounts of one person weigh no more than one, and nobody
   gets weight without paying the tax first. With fewer than 3 voters everything stays as it was.
2. The new rates are the weighted middle (median) of the votes, so a few extreme votes move nothing. The new split is the weighted average.
3. The treasury goes to the lines at once. What a line does not spend stays with it.

| Line | What it does |
|---|---|
| Public stores | Buys goods when a price is below its average of the day, spread over the round. The goods go back to the wild. This comes on top of what the chest buys |
| Repair grants | Pays back half of what repairing a building cost, in coins at the stall price, while the fund lasts |
| Guard pay | Shared hour by hour among the quibs on guard, by power, on top of their wages |
| Roads | A public work: each level brings 3% more of every haul, for everybody |
| Sea wall | A public work: each level takes 8% off storm damage, for everybody |
| Storm relief | Pays half of what a storm took, in coins at the stall price. When the fund is short, everybody hit gets the same part of their loss |
| Back to the chest | Returns coins to the central bank |

Public works have 5 levels. The first costs 100 coins, each further one twice as much. Every round they cost 5% of what their levels cost to
keep, and a work whose fund can't pay loses a level. What works cost goes to the chest, so nothing vanishes. The first split, until a vote
counts: 20% stores, 10% repairs, 15% guards, 15% roads, 10% sea wall, 10% relief, 20% back to the chest.

Every tax, vote, share and payment is a deed with its lines, so the statements on IPFS show what each player paid and got, and every site that
replays the town gets the same treasury. The game has it under **Guilds → Hall**. In 60 days of `months.py` with 50 players, taxes brought in
about 20 coins a day, prices stayed within 1% of a town without taxes, and roads took about 5 weeks to reach their first level at the first split.

## Land

In a town that opens with the option `land` (on by default for new towns; towns from before have no land), each of the meadow, the wood
and the caves has 12 plots. The quibs of a player who owns a plot there bring 10% more of its good: berries, timber or crystal. One plot
in a region is enough, more don't add up, and nobody can own more than 2. Only their own quibs count, not the town helper and not a quib
that they rent. What a trip brings is fixed when it leaves, so a plot that changes hands later changes nothing about it.

Plots are taxed on what their owners say they are worth (a self-assessed or Harberger tax), which keeps anybody from sitting on land:

- The town sells its plots for 100 coins each to anybody who has started.
- The owner says what the plot is worth when they buy it, and then at most once a day: at least a tenth of the first price, at most a
  hundred times it. **Anybody can buy it for that, at once**, without asking the owner. The owner gets the price less a transfer tax of 5%.
  A plot that changed hands can't be bought again for a day.
- Land tax is 2% of that value a week, charged a day at a time from the owner's purse when the day begins (the first day when they buy).
  A day is charged on the highest value of the day before, so saying a plot is worth a lot only while somebody looks costs the same.
- Tax that the purse can't pay is owed. It is paid first out of what the owner earns next, before their loans. After 3 days of owing, the
  town takes the plot back and sells it: the price starts at the value (but not above the last one that they paid a full day of tax on) and
  falls evenly over 7 days to the first price. The buyer's coins pay what was owed first, and the former owner gets the rest, less the
  transfer tax. What is owed beyond the price is written off.
- An owner can give a plot back to the town once they owe nothing on it. They get nothing for it.

Saying a plot is worth little means little tax, but anybody can take it cheaply. Keeping it by saying it is worth much costs tax every day.
Land tax, transfer tax and what the town gets for its own plots go to the **treasury**, and the budget shares them out like other taxes.
Land and transfer tax count as tax paid for the votes on the budget; buying from the town does not. The chest, the town's central bank,
never pays for land. **In a town without taxes** all of it goes to the chest instead, like any fee, so the share that the town destroys (`fee_burn_percent`) is destroyed. Every payment is a line of an event (`land_buy`,
`land_tax`, `land_arrears`, `land_taken`, `land_value`, `land_give_up`), so it is in the public record and in the statements of the players.

In the game, the work sheet of a region tells whether the player owns a plot there and opens the land of that region. See `land.py`.

## The night district

An admin can make a casino of this site the **night district** of a town (in the casino's admin page, under Night district). Both have to use
the same coin on the same network, and a town has at most one. Then:

- Players move coins straight from their purse in town to their seat at the casino, and chips or prizes in the goods of the town back into
  town. Each is one payment from one pot to the other, with the usual statement or proof, and the player pays the network fee. A guarded town
  only sends to the player's own address, so there they still go through the wallet.
- Coins that come from the town are brought, never bought, so they can't win the jackpot.
- Whoever has a loan running in the town can't bet there, bring coins or buy into Hold'em until it is paid. Moving chips back into town always works.
- Once a day the casino's bank pays the town a rent: a part of all chips bet on games that pay chips (0.5% unless the admin chose otherwise,
  at most 5%). The town gives 30% of it to the guild that holds the **Night Market**, a sixth region, 50% to the tip jar, and the rest to the chest.
  The admin who joined the two pays the network fee. The payment carries its proof in its metadata: which rounds it is for, the chips bet
  in each and the percent, so anybody can compare it with the proofs of the seats. Without file storage (IPFS) no rent is paid, and the
  next day's payment covers the same rounds.
- Grown quibs can work a **night shift** of 4 or 8 hours. Quibs on shift share the tip jar hour by hour by power, the way guards share their
  wages. It shows in the game as a Night tab in the market.
- Slot machines that pay a good of the town take their rate from the town's market where no pool of this site trades that good.
- This is the only place a casino is open. The town's card in the arcade has a Night district button, and a casino that leaves its town is
  paused until it joins one again (CASINO.md, "A night district").

The Night Market joins the war for regions in the round after the district opens. Whether a town has a district is written down by a deed of
its own, so a copy that does the deeds again gets the same result without a casino. See `night.py` and `Lucky/district.py`.

## Fixed savings and the notice board

- **Fixed savings** (`certificates.py`): 30, 90, 180 or 365 days at a fixed interest that is chosen when the town opens. The chest
  puts all the interest beside the coins on the first day, and never promises more than a chosen part of itself. The certificate can
  be given away and sold, and whoever has it at the end is paid. Before the end only the coins come back.
- **The notice board** (`board.py`, in the market): players give each other coins, goods, savings, stall shares, certificates and runes,
  or sell them for coins at their own price. They know each other by their number in the town. What is offered stays with its owner. An
  offer that the owner can't keep any more is not shown. What a seller gets pays their loans first.

## Artisans and runes

A player funds one of their own quibs with EVR, like an angel investor (`runes.py`). The artisan offers that EVR to everybody who brings
the berries, timber and crystal it needs. Once it has all of them it works for 2, 4 or 8 hours, and its owner gets a rune that makes a
quib better at one job. The town and the site keep nothing of the EVR.

- **Seven kinds:** Harvest, Haste, Shelter, Guard, Voyage, Craft and Trade. Five rarity levels give 6, 10, 15, 22 or 30%. The rarest do two
  things. Shelter and Trade count three times.
- **Trade** lowers the fee that its owner pays at the stalls, by 18 to 90%, while the quib that has it rests. It wears by an hour for each
  0.1% of the coins of a stall that a trade moves.
- **The chances** go by the size and the skill of the artisan, never by the EVR, and are shown before anybody pays. The level, the kind and
  the result of a repair come from the hash of a block that nobody has mined when the work starts. Players can check each of them.
- **Runes wear out** with use, after 240 to 720 hours. A quib has one to three places for them, by its rarity.
- **Repairs** take goods. The artisan that made the rune always does it well, and by accident it can come out better. Any other artisan can
  fail, more often with a rare rune and less skill. Those of other players work at a price that their owner sets. A repaired rune holds
  a little less each time, so none lasts forever. When a quib is sold or leaves town, it repairs for nobody else until whoever has it
  then sets a price (option `rune_owner_price`, in towns opened since it came).
- **Two free runes of one level** can be joined into one of the next.
- **Selling:** on the notice board for coins or EVR. Whoever has a loan sells for coins only, because those pay it back first.
- **On the market of the site:** a rune that was never used can go to a wallet at the wharf (`rune_wharf.py`). It becomes an asset of its
  own, for the 5 EVR that Evrmore takes and the network fee. Whoever brings it into the town gives up that asset and gets the rune.
  Where Evrmore 2.0 is active, the asset pays 0.05 EVR to whoever has the artisan that made it, each time it is sent, also when it comes
  back into a town. Nobody can change that later.

EVR lies at the address of the town like its goods, and is counted in the same way. The sites that guard a town check that a payment of EVR
takes nothing else from it, and that a rune that comes back was really given up on the network.

Runes have no effect in games with bets.

## The public record

Every change in a town is one entry in its record (`deeds.py`), with all that it takes to do it again. Each entry has the SHA-256 of
the one before. Every payment to a wallet carries a statement on IPFS that names the newest entry, so the record is fixed on Evrmore
each time. `/arcade/frontier/<number>/record/` shows it and has the file. Anybody checks that file with

    python Tome/manage.py frontier_check town-1-record.jsonl

It does everything again in an empty database that is deleted afterwards. Reports of scouts are left out of the public file until
their round is over. **Change the rules of a part only with an option or a new kind of deed.** Otherwise old records don't come out
right any more, and the sites that guard a town stop signing.

## Economy dashboard

`/arcade/frontier/<town>/economy/` shows the economy of a town in figures, for anybody and without signing in, each with a line that
says in plain words what it means (`economy.py`, `views.economy`). The same figures are JSON at `/arcade/frontier/<town>/api/economy/`
for other copies of DeFi Tome and for tools (see [API.md](API.md)). The town page, the lobby, "How this town works" and the game
(**Town economy** under the map, `Town.site.go("economy")`) link to it.

- **Prices** of the three goods: now, the last day in half hours (the stall's chart), and the price at the end of every day as far back
  as the town goes, with trades and coins traded per day; changes over a day, 7 and 30 days; and what the town is rich in or short of.
- **Money**: all coins of the town, the chest (the central bank) and the coins with players, both over time; the treasury and each fund
  of the budget; the insurance pool; savings, loans and interest in the granary; where every coin is. Always added up, never one player.
- **Taxes and the budget**, only in towns with taxes: rates now and in each round, taxes paid and what came into the treasury per round,
  how each round was shared out as the votes decided, voters, and the levels of the public works.
- **Land**, only in towns with land: plots owned of all, the middle (median), lowest and highest value that owners said, land tax a day and
  paid in the last 7 days, and plots taken back.
- **Storm insurance**, only in towns with insurance: the rate, the storm loss rate that prices it, claims paid of premiums, premiums and
  claims, and policies in force.
- **Activity**: players who did something themselves in the last day and week (deeds of the record that name them; what time did for
  them, such as land tax, does not count), trades, quibs by job, goods in the wild, with players and in the
  stalls, what quibs brought home and storms took.

**It only reads.** It takes no turn and writes nothing, so looking is never a deed and the record stays the same. Every figure is added up
from what the record wrote: balances from the accounts, history from the lines of the events, day by day in town time (a day of the town's
clock), and the rounds, plots and policies from their tables. `proof` in the JSON names the entry of the record that the figures stand on,
the fingerprint of the newest public entry, the fingerprint of the rules and the newest statements on IPFS, so another copy that replays
the record gets the same figures, and the statements fix that record on Evrmore. Entries that tell what scouts reported in a round that is
not over are only counted, not shown (`held_back`), as on the page of the record.

Figures are kept for 5 minutes, and never after the next entry of the record. Days that are over never change, so what they add up to is
kept for a day and only today is added up again. The JSON is limited like the open API: `API_PUBLIC_REQUESTS_PER_MINUTE` a minute for
each visitor.

## Several sites guard a town

A town of one site is as safe as that site. An admin can share control with 2 to 8 other copies (`guards.py`):

1. The admins of another copy open **Arcade admin → Towns** and press **Offer to guard**. That site makes a key for this town alone,
   gets the whole record, does it again and looks at every payment with its own node.
2. The admins of the town open **Manage** and see who offered, with a short code of each site. They choose, enter their password, and
   all coins and goods move to an address that all these sites hold together. This can't be taken back.
3. From then on more than half of the sites, counting that of the town, have to sign what leaves. A guard signs only when every entry
   so far came out the same, when the payment is exactly what the player had, and when it goes to the address that the player had when
   they came. If the player has a new wallet, the old key agrees, or the guards wait for 7 days. Every payment into the town, also the
   rent of the helper and of the night district, is looked up on the guard's own node and counted once.

A payment that waits for signatures goes on by itself. If its network fee can't be paid any more, it is made again and spends the same
coins of the town, so that only one of the two can ever count. The questions go over the relays, so no guard needs a public address.

What people still trust the site of the town with, also then:

- that a player really asked for what the record says they did,
- who brought a payment in: the guards see that it arrived, not whose it was,
- what a quib is and how strong it is, and the quibs themselves, which lie at addresses of that site alone,
- to choose guards that belong to different people. More than half of them together could take everything.

**Update the guards before the site of the town.** All sites need the same version of DeFi-Tome, because a guard does everything again and has to come out the same. A guard that stopped
because of an older version goes on after an update with **Check again** on its page **Arcade admin → Towns**.

What is missing: a guard can't be exchanged, and if half of the sites or more are gone for good, nothing leaves the town any more.

## Guild badges

A guild can have a badge on Evrmore (`badges.py`, `/arcade/frontier/<town>/guild/`). It is optional, and nothing in the town depends on it.
The badge shows on the network itself who belongs to the guild, other sites and wallets can check it, and a
[members-only coin](CLUBS_AND_BADGES.md) can ask for it.

- The leader makes one for 1000 EVR, which Evrmore destroys, or uses one that they have. Guilds in several towns can share one.
- Members get it themselves for 0.1 EVR and the network fee. The leader is not asked each time, and pays nothing.
- It goes to an address, so anybody can see which address belongs to the guild. That of a guest goes to their address at home.
- Whoever leaves the guild keeps it until the leader takes it back. Nobody else pays for that, so the site can't do it by itself.
- It belongs to whoever made it. If somebody else leads the guild later, they choose another one.

Which badge a guild uses is not in the record of the town, because it changes nothing there.

The leader can freeze a members-only coin of the guild that they control at the address of somebody who left, and let it go
again, never at a member's address. See [QUIB_ASSETS.md](QUIB_ASSETS.md) for every kind of Evrmore asset in the games.

## Other copies of DeFi Tome

Open towns are listed in the arcades of other copies, and people there can play them as guests, like [the casino](CASINO.md). A guest wallet on
the site of the town holds what they bring, and can only send it home. A **caravan** (`/arcade/frontier/<town>/caravan/`, `caravans.py`) takes coins
or goods out of town and offers them in the market that all copies share. A town never takes the goods of another town: it has no price for them,
and anybody can make an asset.

The figures of a town are at the same path on the copy that runs it, `<its address>/arcade/frontier/<number>/api/economy/`, so any copy
or tool that knows a town from its note can read its economy and check it against its record.

## Unfinished transactions

`refresh_frontier` runs every 5 minutes with the [other jobs](OPERATOR_RUNBOOK.md). It settles what is on its way on both networks,
opens towns that are ready, and lets time pass in the open towns of the network that the site is on. Visits do the same for the town
that is visited, so without the job everything still happens, only later.

A payment that got no answer from the network stays open until the network has it, or until it can never be accepted any more. In that
case what it did in the town is undone.

## Checking it

    cd Tome
    python manage.py test Frontier

    python scripts/e2e_chain.py --evrmored /path/to/evrmored --only frontier,district
    python scripts/build_frontier.py --godot /path/to/godot

The first line runs the tests, the second one tries a town on a private network, and the third one builds the game after a change in
`games/frontier`. The tests use a small ledger in place of a node (`Frontier/tests/network.py`). A change to how something is paid for also has to be
tried on a real node on a private network.
