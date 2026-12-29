# Quibloom

Quibloom is the pet game of the casino. Players earn a coin by looking after a pet, and pay
for items in the game with it. There is no betting. Admins can open as many games as they
like, each with its own coin, rules, reward fund and pets. Like the
[practice area](PRACTICE_AREA.md) it is built on, it always uses the **test network**, and
nothing in it has money value.

## Opening a game

Go to Casino admin, Quibloom games, Open a new game (`/casino/quibloom/manage/new/`). You need
a testnet node that this site can reach, IPFS running, and test EVR in an admin's wallet.

| Coin | What it costs |
|---|---|
| A new coin, `ROOT/NAME` under the main asset of the practice area | 100 test EVR. The whole supply goes in the reward fund, and more can never be made |
| A coin in your wallet, or EVR | What you put in the reward fund |

Rewards, limits, prices, the part of each purchase that is destroyed, and how much care a pet
needs all have defaults that can be changed. They are listed in `Tome/Quibloom/options.py`. The
form checks everything and shows it once more before it sends anything. **The rules are fixed
from then on**, so that nobody's rewards change halfway. The game opens after the next block.

Then add EVR for network fees on the game's page. Without it players pay their own fees, and
new players usually have no EVR. An EVR game pays them from its reward fund.

A game can be paused. Pets then stay as they are, nobody earns or buys, and players can still
collect. Coins put in a fund can't be taken out again through the site.

## How coins move

- **Collecting** is one transaction from the game's fund to the player. It carries the proof.
- **Buying** is one transaction from the player: the chosen part to the network's burn address,
  the rest to the fund.
- The site's database holds the pets, the bags and what was earned but not collected.
  Balances are read from the network.

## Proof of game

Nothing is paid that the site has not played again itself.

- **Rounds:** the site draws a random seed at the start. Everything in the round follows from
  it. The browser sends the taps, and the site replays them and uses its own score.
- **Care:** the pet at the start and the time of each thing done with it. Living it again gives
  the same reward.

A payout holds all of this in one JSON file on IPFS. The payment carries the file's hash: in the
asset transfer, or for EVR in a data output. Anyone can read it at
`/casino/quibloom/proof/<number>/`, which names no player, and replay it with
`Quibloom.proof.check_proof`. While IPFS is off nothing is paid, and the coins stay earned.

What it shows: the game was played by its rules, and no faster than time passes.
What it does **not** show:

- That a person played, rather than a program. The limit of lights per day is there for that.
- That one person has only one account.
- That the site recorded honestly. It draws the seeds and keeps the clock and the bags.

## Limits to know about

- **The site holds the keys** of every fund and of every player's wallet.
- When a fund is empty, collecting waits until players spend coins or an admin adds some.
- Proofs are public, and show when somebody played and which address was paid.

## Unfinished transactions

They are handled as in the practice area. Items go in the bag once the network has the payment.
If it is refused later, they are taken out again as far as they are still there. Refused rewards
can be collected again. `python Tome/manage.py refresh_quibloom` settles everything without
waiting for a visit.

## Checking it

    python Tome/manage.py test Quibloom
    python scripts/e2e_practice.py --evrmored /path/to/evrmored --only quibloom
