# Quibloom

Quibloom is the pet game of the arcade. Players pay for a pet of their own, a **quib**, earn a
coin by looking after it, and pay for items in the game with that coin. There is no betting. Admins can open as many games as they
like, each with its own coin, rules, reward fund and pets. Like the
[Counting House](COUNTING_HOUSE.md), it is built on the transactions that the whole site shares and runs on the network that the site is on. On the test network nothing in it has
money value. **On the main network everything is paid in real EVR**, and works the same.

A game belongs to the network it was opened on, with its coin, fund, pets and quibs. While the site is
on the other network, its pages are not there, and time stands still for its pets (see [Outages](#outages-and-the-other-network)).
The public pages of proofs and quibs stay.

## Opening a game

Go to Arcade admin, Quibloom games, Open a new game (`/arcade/quibloom/manage/new/`). You need
a node for that network that this site can reach, IPFS running, and EVR in an admin's wallet.

Each garden has its own setup, currency, reward fund and rules. Choose an existing asset in your wallet or make a new coin. Deposit real units of the selected asset for its own rewards, shop and upkeep; there is no required universal game currency.

| Coin | What it costs |
|---|---|
| A new coin, `ROOT/NAME` under the main asset of the site | 100 EVR. The whole supply goes in the reward fund. More can be made later only if you allow it |
| A coin in your wallet, or EVR | What you put in the reward fund |

A new coin gets the details that people see in the explorer: name, description, picture, website and
every other field of the [metadata specification](ASSET_METADATA_SPEC.md). The form fills in a name, a
type and a description. The rules of the game are added. All of it is on IPFS, so without IPFS a new
coin can't be made. A picture is stored as soon as you choose it, everything else when you confirm.

Rewards, limits, prices, the part of each purchase that is destroyed (0% unless you change it, with
up to 2 decimal places), how much care a pet needs, how rare the special looks are, what each level earns and how rewards are damped all have defaults that can be changed. They are listed in `Tome/Quibloom/options.py`. The
form checks everything and shows it once more before it sends anything. The game opens after the next block. An admin can
change the rules later under **Change the rules**, like a central bank changes its rates: a change counts for what is earned from
then on, each change is a line of the [money record](MONEY.md) first, and proofs check every reward with the rules it was earned under.

The fund is only for rewards. **The game never pays a network fee**, also not in a game with EVR.
Players pay their own, and see each fee before they pay it.

A game can be paused. Pets then stay as they are, nobody earns or buys, and players can still
collect. Coins put in a fund can't be taken out again through the site.

## Quibs

Each pet is a one-of-a-kind asset, `ROOT#QUIB-XXXXXXXX`, with a look that no other quib has. A
player has one at a time in a game, and can't play without.

- **Paying:** `/arcade/quibloom/<game>/new/` shows the full cost first. The network destroys the
  5 EVR for making the asset. The player also pays the network fee, and sets
  `quibs.BURN_RESERVE` (0.04 EVR) aside for the day the quib leaves. Change goes back. IPFS must be running, because it
  keeps the picture and the description. If it is off, nothing is paid.
- **Look:** drawn at one of five levels, from common to ultra rare. The game's options set the
  chances. The level also decides the range of what a quib earns, see [Rewards](#rewards).
- **A fair draw:** for catalogue 2 the site fixes the secret and most recent Evrmore block with six
  confirmations on the game's network before the player adds a word. It shows the block height, hash
  and commitment. Secret, word, asset name and pinned chain block seed the generation. A retry uses
  the exact same offer and block, and no offer is created from a missing or invalid block. The asset
  holds all of it, so `Quibloom.draw.check_draw` repeats the result. Anyone can separately check the
  recorded block height/hash against the chain. Older catalogue-1 proofs still use their original
  secret and word. The page of each quib (`/arcade/quibloom/quib/<number>/`) shows its draw.
- **The egg is only a surprise on this site.** What is inside is in the public description of the
  asset from the start, so somebody who looks there can read it before hatching.

The original catalogue (`Tome/Quibloom/art/*.json`) is frozen, including item order and rarity.
The second catalogue adds another complete set of entries in `Tome/Quibloom/art/v2/`, without changing
those originals. A draw is pinned to the catalogue it started with and is checked against that
catalogue's hash. **Never edit, reorder, or remove an entry from a catalogue that has been used to
make quibs.** Add a new version instead, so that existing draws and their published IPFS art remain
verifiable.

### Art and trait effects

A quib's minted traits are its original identity and remain in the on-chain metadata. New quibs draw
from the expanded pool; existing quibs keep their identity. Wearables are fitted to the creature's
particular form; face, head, neck, held items and back accessories should leave the defining shape and
expression readable at the game's small scale.

Every generated trait in catalogue 2 has a permanent, bounded care benefit, including coats,
patterns, eyes, backgrounds and accessories. The effects of its drawn traits are shown to the player
once the quib hatches. A trait contributes 2–3 percentage points and a background contributes 4–5.
The combined bonus is bounded by 24% per stat and 32% overall. They influence feeding, play,
cleaning, sleep recovery and mess from play, not the minted rarity or direct coin payout multiplier. A quib cannot equip or exchange traits. The mint record includes
the stat rule and total profile; both can be checked against its drawn traits. Legacy catalogue-1
quibs keep their previous care rules and can leave or be burned using the normal recorded burn flow.
Keep authored appearance and effects compatible with historical proof replay.

### Leaving for good

A quib with two or more empty needs for 24 hours in a row (an option) leaves, and its asset is
burned. The player gets no refund and keeps what was earned. A quib whose upkeep stays unpaid leaves in the
same way, see [below](#upkeep). Before burning, the site plays the
last stretch of care again, or adds up the upkeep, and burns only if the quib leaves in that too. The record goes to IPFS,
the burn carries its hash, and the page of the quib shows both. The EVR that was set aside pays the
fee, and what is left of it goes back to the player in the same transaction. If the network ever
asks for more than that, or IPFS is off, the burn waits.

Nothing has to be scheduled. A visit to a game or its gallery also looks at some players who are
away, longest unseen first, and burns what is waiting. While nobody visits, that waits too.
`refresh_quibloom` does all of it at once.

### Outages and the other network

The site writes down once a minute that it is running. After a gap of more than 5 minutes, time
stood still for every pet during the gap. This also covers a computer that slept, and
the time that the site was on the other network: each network has its own count. After a switch of less than
5 minutes the time just goes on. It does **not**
cover a site that runs but can't be reached from outside, or one where only IPFS or the node is
off: pets can still be looked after then, but nothing can be bought. Pause the game in such a case.

### Who holds the asset

While a quib plays, the game holds its asset, at an address of its own together with the EVR that was
set aside. That way the site can burn it. The player can take a quib or an egg out to their own
wallet, **except while it is about to leave**: with two or more empty needs, or with unpaid upkeep. The EVR set aside pays that fee, and the rest of it comes along. In a wallet
time stands still for the quib: it earns nothing and can't be burned. Whoever holds it can bring it
into a game again, see below. They pay the network fee and set 0.04 EVR aside again.

The stats go along: age, stage, needs, food eaten, average care and the upkeep that is still paid.
They are stored on IPFS, the transfer to the wallet carries the hash, and the page of the quib shows
them. Back in a game, it goes on from exactly these. If IPFS is off, nothing is moved.

### Other games, and swapping

A quib plays in one game at a time, and can move to **any Quibloom game on the same site and network**: take it
out of one, bring it into another. Its look, level, luck and stats stay the same.

- **Upkeep** that is paid in a game stays with that game. It waits there, and goes on when the quib comes back. In a
  game where it has not played before, the player pays the shortest time that the game offers in the same
  transaction, so nobody gets free days by moving around. An egg has nothing to pay before it hatches.
- **Growing up** earns no bonus for a baby that moved to another game, not even after it moved back.
- **Swapping:** with a quib in the game and another in the wallet, a player can change them in one transaction. Both
  move, or neither does. What was set aside for the one that goes out comes back.
- **Another player:** what a quib earned on a day (UTC) counts for the next player too. Lights and diminishing rewards go on where
  the player before stopped, so one quib can't earn a whole day for each of many accounts.
- **Not possible** for quibs of another copy of DeFi-Tome: this site can't check their stats, and doesn't hold the
  address that they would play at. Players of another copy can play here as [guests](CASINO.md#quibloom-and-holdem). They can take
  their quib home to their own wallet, and bring it back to a game on this site later.

Each game sets its own chances. A quib from a game where ultra rare ones are common earns the same elsewhere as any
other ultra rare one, so keep that in mind before you open such a game.

### Burning a quib for a new one

A player can burn the quib they play with and get a new random one at once: **Settings > Burn my quib for a new one** in the
game, or the same button on the game's page. The page first names the quib, its rarity and earning power, the paid days that are
lost and the cost, and always asks for the password.

- **One transaction** (`quibs.reroll`) burns the old asset and makes the new one. Both happen or neither does. If it is refused
  or gets lost, the old quib is back as it was.
- **Cost**: 5 EVR for the new asset and the network fee. The EVR set aside for burning the old quib moves to the new one.
- **Upkeep** that was paid ahead for the old quib is lost. The new one gets the usual first days. The player is told before paying.
- **Stats** of the old quib go to IPFS, and the burn carries the hash of that record. The new quib starts as an egg.
- **When**: also while the quib is about to leave. Not as an egg, and not while an earlier move is on its way.
- **The draw** uses the game's normal chances. It is made once and kept (`Quib.STATUS_NEXT`) until it is paid for, so a
  failed try can't be used to get a better one.
- **The fund**: a new quib brings no second starter bag or daily gift, and what the player earned today still counts for the
  diminishing rewards. The growing-up reward has to be earned again with the whole time of good care.

### Families: an egg of two quibs

Two grown quibs in a player's wallet can have an egg (`families.py`), from **Get a quib > Choose two parents** or
`/arcade/quibloom/<game>/family/`. It is a wizard in three steps: choose the parents, see the price and the chances, add the word
and pay (with the password).

- **Parents**: fully grown, in the player's wallet, not in a town, at a Quibery desk or working for a company (a quib is in one
  place at a time). A parent rests `family_rest_days` (30) between eggs and has at most `family_eggs_most` (3) in its life.
- **The egg** is the quib the player would get next in that game, so it needs room there like any new quib. Its draw was fixed
  before anybody chose the parents, and the parents are fixed with the draw: a failed try can't be repeated with other parents,
  and an egg drawn with parents can't be paid for as a plain quib (or the other way round).
- **Chances** (`draw.family_chances`, rule `family-1`): each level above common is a quarter more likely for each parent at it or
  above. Two epic parents: 34 / 37 / 19 / 9 / 1 instead of 55 / 25 / 13 / 6 / 1. Two common parents change nothing. The egg's
  metadata (`quibloom.family`) names both parents, their levels and the game's chances, and `draw.check_draw` repeats it.
- **Price**, central bank style, so new quibs stay hard to come by: `family_evr` (15 EVR) to the interest fund, `family_coin`
  (1,000) of which `family_burn_percent` (50%) is destroyed and the rest goes to the reward fund, plus the 5 EVR that Evrmore
  destroys for the asset, what is set aside for its leaving and the network fee. Each egg that the two parents already had (one
  they had together counts once) doubles the price.
- **One transaction** makes the egg, pays everything and moves both parents from the player to the player with the CID of the
  family record (parents, their earlier eggs, the price, the rules fingerprint). The burn is a line of the
  [money record](MONEY.md) and carries its statement.

### Retirement

After a long life a grown quib in a wallet can retire (`retirement.py`), from its page (**Retire it**):

- **When**: `retire_days` (365) after the transaction that made it, which anyone can read on the network. Not while it is in a
  town, at a desk or working for a company, and the game it last played in has to allow it (0 turns it off).
- **Keepsake**: it stays in the wallet with its whole record. It earns nothing, can't play, live in a town, work or have eggs
  again (`Quib.STATUS_RETIRED`). Its holder moves it to themselves with the CID of the retirement record.
- **Burned for a reward**: the asset goes to the burn address with the record, and the holder gets `retire_reward` (200) of the
  coin from the reward fund of its last game, in the same transaction. The reward shrinks with the pace of the fund and is never
  more than the fund holds beyond what players earned and didn't collect. Nothing new is made for it.
- The quib page and its passport show parents, eggs and how it retired (the Family chapter).
- Each burned quib balances a new one. `scripts/quib_economy/families.py` shows the balance over three years.

Games opened before families and retirement existed have neither (`missing` in `options.py`): their rules stay as they opened.

## Rewards

A reward is what the options say, times the power of the quib, less two kinds of damping. All of it can be changed
when a game is opened. Games from before have none of this and keep their rules. The code is in
`Tome/Quibloom/rewards.py` and `fund.py`.

**When a quib earns.** Only in a game, with its upkeep paid, fewer than two needs empty, and an average need of
at least 40. Care earns for 4 hours (an option, 1 to 24) after the player last fed, cleaned or played
with it. Time in which it earns nothing is not made up for later.

**Earning power.** Each quib has its own for life. Its luck follows from the secret, the word and the asset name of its
draw, so nobody can change it and anyone can work it out again. The options say how much that is:

| Level | Chance | Earns | On average |
|---|---|---|---|
| Common | 55% | 50% to 70% | 60% |
| Uncommon | 25% | 60% to 110% | 93% |
| Rare | 13% | 100% to 200% | 175% |
| Epic | 6% | 150% to 300% | 270% |
| Ultra rare | 1% | 250% to 500% | 458% |

The luck of a common quib is one even roll, that of an ultra rare one the best of five. So the rarer it is, the more it
leans to the top, and the best quib earns 10 times as much as the most basic one. Over all eggs the average is 100%.

**Damping per player.** Each time that a player earned 50 coins on a day (UTC), counted before the power of the
quib, the rest of the day pays 20% less: 100%, 80%, 64%, and so on. All quibs of a player in one game count together, and
so do accounts that share a wallet address. The bonus for growing up is not damped. A full day of 248 coins pays 167.

**Damping for the whole game.** When the fund, less what players have earned already, could not pay everyone at most
for 7 more days, all rewards shrink by the same part. The site looks at the fund during visits, at most
once a minute, and after a quib comes in. If it can't look for those 7 days, nothing more is earned. So a fund never owes more than
it holds, also when most quibs are top ones. When coins come back, rewards grow again. Coins that were earned never change.

## What it costs a player from day to day

Hatching, care, rounds and growing up are kept by the site and need no payment. Upkeep does, in
EVR. Collecting, buying, moving a quib and paying upkeep from a wallet also have a
network fee in EVR. The player pays it.

What a player earned waits until they can pay the fee for collecting it. Upkeep doesn't wait: a player
who has no EVR when the warning days are over loses their quib. The daily gift is free where the game has it. A quib that is about to leave gets
one free helping when its player has nothing for the need that is empty.

### Upkeep

| Time | Default price |
|---|---|
| 1 day | 0.1 EVR and 10 of the coin |
| 1 week | 0.6 EVR and 60 of the coin |
| 30 days | 2.2 EVR and 220 of the coin |
| 365 days | 24 EVR and 2400 of the coin |

These are options of a game. An EVR price of 0 means that this time is not offered, and one of them has to
be above 0. A coin price of 0 means EVR only. Games opened before there was upkeep have none.

- **Both together:** one transaction pays the EVR and the coin. The EVR goes to the interest fund, an address of
  the game that is only for [interest](#interest), and the coin goes to the reward fund. Where the coin of the
  game is EVR, there is only the EVR price.
- **Moving in:** a quib that comes from another game pays only EVR for its first time there, because nobody has the
  coin of a game before playing it.
- **Older games:** a game opened when upkeep was only in EVR, or only in its own coin, keeps that. Open a new game to have both.
  Prices can change under **Change the rules**, from then on.
- **Burning:** a part of the upkeep paid in the coin is destroyed (`upkeep_burn_percent`, 25% by default in new games), as is
  `burn_percent` of each purchase. Each burn is a line of the [money record](MONEY.md).
- **Paying:** players choose a time, 1 to 12 of it at once, up to 2 years ahead. They pay from their
  wallet. Where the coin of the game is EVR, or in an older game, they can also use what they earned and
  did not collect. Nothing is ever taken by itself.
- **When:** the first 3 days after hatching are included (an option). Time doesn't count for an egg,
  in a wallet, in a paused game or during an outage.
- **Not paid in time:** the player has 3 more days (an option), with a warning and the date in the
  game and on its page. The days that are late have to be paid too. After that the quib leaves for good.
- **It doesn't leave** while the fund holds less than its player has earned, while a payment is on
  its way, or while the network can't be asked or
  nothing may be sent on it. If the site notices that when a quib is due, the quib gets one more day each time.

### Interest

A quib works like a savings deposit. While it is looked after well, its player earns interest on what was paid
into it in this game: the 5 EVR for making it, and its upkeep in EVR and in the coin (`interest.py`).

| Good care so far | EVR a year | Coin a year |
|---|---|---|
| from the start | 4.5% | 4.5% |
| after 90 days | 5.2% | 5.2% |
| after 180 days | 6% | 6% |
| after 365 days | 7.5% | 7.5% |

These are options of a game, from 0 to 100, and the defaults are those of the savings desks.

- **Good care** is the same as for rewards: nothing counts while two needs are empty, the average is below 40, upkeep
  is overdue, or nobody looked after the quib for some hours. A quib that isn't quite well counts for less, for
  example half at an average of 50. The days of good care stay with a quib when it moves. A new one starts at 0.
- **Where it comes from:** interest in EVR comes from the interest fund, which upkeep fills. Interest in the coin
  comes from the reward fund, but only from what rewards can't use up in the next days (`fund_days`).
- **Never more than there is:** the game reads what is free from the network and reserves interest out of that. When
  nothing is free, no interest is earned, and it is not made up for later. A new game has an empty interest fund,
  so interest in EVR begins with the first upkeep that somebody pays.
- **Collecting:** both come in one transaction, and the player pays the network fee. Interest in EVR alone can be
  collected once it is more than the fee. What was earned stays with the player, whatever happens to the quib.
- **Not in the proof of game:** the site counts interest from the same care that it plays again for a proof, but a
  proof only holds the rewards.
- **Older games** whose upkeep is in EVR earn interest in EVR too, at the default rates. Games from before that, and
  games with EVR as their coin that were opened before there was interest, have none.

Upkeep in EVR used to pay dividends to the holders of the coin. What a game collected until the update still goes to
them, once, at the first visit or run of `refresh_quibloom` after it (`dividends.py`). A share below 0.001 EVR is too
small to send and stays reserved. With less than 0.01 EVR to divide, it pays interest instead. The details that were
published with an older coin still mention dividends until more of that coin is made.

## When a coin runs out

All of a new coin starts in the fund. Purchases return to it. Upkeep doesn't, except in
older games and in games with EVR as their coin. If the game destroys a part of
each purchase, that part doesn't come back. If more is earned than
comes back, rewards shrink for everyone before the fund is empty, see [Rewards](#rewards). A game from before that
can still owe more than it holds. Then nothing is lost:

- Collecting waits. Earned coins stay counted, and are paid once the fund has enough again. That
  takes purchases, a deposit by an admin, or [making more](#making-more-of-a-coin).
- No quib leaves for unpaid upkeep while the fund owes its player more than it holds. It gets 24 more
  hours each time.

Destroyed coins never come back. A game with a high part destroyed therefore needs more deposits.

### Making more of a coin

This works only when the coin is **reissuable** on the network. For a new coin, tick "Let me make more
later" when you open the game; the box starts ticked unless an admin fixed new coins in Settings. Without it
the number is fixed for good. A coin that already existed
keeps what its maker chose, and the form shows which it is. EVR can't be made here.

On the page of the game in Arcade admin, type how much to make and check it. It costs 100 EVR,
which the network destroys, and a network fee. The admin pays both. All that is made goes in the
reward fund, up to 21,000,000,000 in all. The page of the coin shows players that more can be made,
and when it was.

- The owner token of a coin made for a game stays in the fund of that game, so any arcade admin can
  make more there. For any other coin, the admin needs `NAME!` in their own wallet.
- "Never again after this" fixes the number for good. It can't be undone, and works without making more.
- What people read about a coin made here is stored again with the new number. That of other coins stays.

## How coins move

- **Collecting** is one transaction from the game's fund to the player. It carries the proof, and
  the player pays the fee.
- **Buying** is one transaction from the player: the chosen part to the network's burn address,
  the rest to the fund. Players pick everything in the bag inside the game, and see the total and the
  network fee there. The page around the game sends it, and the site asks for the password.
- **Upkeep** from a wallet is one transaction from the player to the upkeep address of the game. From
  earned coins, where that is possible, nothing is sent: they stay in the fund, and the next payout is
  that much smaller.
- The site's database holds the pets, the bags and what was earned but not collected.
  Balances are read from the network.

## Proof of game

Nothing is paid that the site has not played again itself.

- **Rounds:** the site draws a random seed at the start. Everything in the round follows from
  it. The browser sends the taps, and the site replays them and uses its own score.
- **Care:** the pet at the start and the time of each thing done with it. Living it again gives
  the same reward.
- **Power and damping:** the draw of each quib, what was earned earlier that day, and how far the fund was slowing
  rewards. The check works out the power and every amount again.

A payout holds all of this in one JSON file on IPFS. The payment carries the file's hash: in the
asset transfer, or for EVR in a data output. Anyone can read it at
`/arcade/quibloom/proof/<number>/`, which names no player, and replay it with
`Quibloom.proof.check_proof`. While IPFS is off nothing is paid, and the coins stay earned.

What it shows: the game was played by its rules, and no faster than time passes.
What it does **not** show:

- That a person played, rather than a program. The limit of lights per day is there for that.
- That one person has only one account. Damping per player can't see that either, when the wallets differ.
- How full the fund was. The proof holds the pace that the site worked out, which can only make a reward smaller.
- That the site recorded honestly. It draws the seeds and keeps the clock and the bags.

## Keeper's marks

Players who looked after quibs well on 90, 180 or 365 days can put a keeper's mark on their address, a badge with the proof of
their care. See [QUIB_ASSETS.md](QUIB_ASSETS.md).

## Limits to know about

- **The site holds the keys** of every fund, of every quib in play and of every player's wallet.
- The site knows its secret before the player chooses a word. It can't change the draw after that,
  but the player has to trust that it doesn't refuse a draw it dislikes.
- That a coin can run out, see [above](#when-a-coin-runs-out).
- **With real EVR in the fund, options are money.** One person can have many accounts, each with a quib, and a
  program can play. Set the rewards so that a quib earns less than it costs, and put in the fund only what may be
  paid out. What is in the fund can't be taken out again.
- Payments count from the first confirmation, and items are handed out before that.
- Nobody is told by mail that upkeep is due. Players see it when they visit.
- Proofs are public, and show when somebody played and which address was paid.

## Unfinished transactions

They are handled as at the Counting House. Items go in the bag once the network has the payment.
If it is refused later, they are taken out again as far as they are still there. Refused rewards
can be collected again. `python Tome/manage.py refresh_quibloom` settles everything without
waiting for a visit. What was sent is settled, delivered and burned for both networks. Pets age, quibs leave and
last dividends are paid only on the network that the site is on.

## Checking it

    python Tome/manage.py test Quibloom
    python scripts/e2e_chain.py --evrmored /path/to/evrmored --only quibloom

Not tested yet: a real IPFS node (the checks use one in memory), the public test and main networks (they use
a private one), Evrmore 2.0, upkeep over real days (the checks move the clock), several web server
processes under load, and a long outage of a server that is in use.
