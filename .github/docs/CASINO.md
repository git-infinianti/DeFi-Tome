# The casino

Slot machines, mini games and card games in the night district of a town of Quib Frontier, all played with one coin, the chips of
the casino. The app is `Tome/Lucky`. It runs on the network that the site is on. On the test network nothing in it has money value. **On the main
network everything is paid in real EVR and coins**, and works the same.

Players have to be signed in. The daily limit and the breaks of the arcade count here too. There is no free play.

## The app

Players see the casino as one app made with Godot, like Quibloom, at `/arcade/lucky/<number>/`. Its source is `games/lucky`, with a
[README](../../games/lucky/README.md) on how to change and build it. The site decides every result and keeps the chips; the app only shows them.
Links can open a place in it: `?at=daily`, `?at=holdem`, `?at=table-7`, `?at=machine-3` or the name of a game.

The cashier, wallet passwords, proofs and all admin pages are ordinary pages of the site. The games are also there as plain pages,
at `/arcade/lucky/<number>/pages/`, for browsers that can't run the app.

## Opening a casino

Go to Arcade admin, Casinos, Open a casino (`/arcade/lucky/manage/new/`). You need a node for the network that this site can
reach, IPFS, and EVR in an admin's wallet. The chips come from one of three places:

| Chips | What happens |
|---|---|
| A new coin | Costs 100 EVR. The whole supply goes in the bank, and nobody can take the bank out. Reissuable unless an admin fixed new coins in Settings |
| A coin in your wallet | You choose how much goes in the bank. Only here can an admin take it out again, while the casino is paused |
| The coin of a Quibloom game | Up to a quarter of its reward fund starts the bank. Quibs and casino then share one coin |

EVR can't be the coin of a casino. The options are in `options.py` and are fixed when it opens.

## Where the money is

- **The pot** is one address with the chips and all other coins of the casino: the bank, what players have here, the pools of the
  machines and of the daily wheel.
- **The till** is an address with EVR: the jackpot, and jackpots that were won and not moved to a wallet yet.

A bet is no transaction. The site keeps the books, and only moves between a wallet and the casino go over the network. Players pay
the network fee of those. **The site holds the keys of both addresses**, so players trust it until they move their coins out. The
page of a casino in the arcade admin compares the books with both addresses.

**Chips are bought** from the bank for EVR. In the same transaction 20% goes to the wallets of the site's admins, in equal parts, and
80% goes to the till as the jackpot. The casino never buys chips back and promises no value. Players can sell them to others on the
market or in swaps.

## Slot machines

A casino opens with one machine of each kind, filled from the bank. Admins can open more, pause them, close them and change their
settings, which counts for new spins only and stays visible on the odds page. Each machine has its own pool. A machine can pay
chips, any other coin that was made on Evrmore, or a new coin that is made for it, never EVR or bitcoin.

**A new coin** costs 100 EVR and needs IPFS, like the one of a casino. All of it goes in the pool of the machine. It is reissuable
unless an admin fixed new coins in Settings. The admin decides how much a win of one chip pays, because the coin has no price yet. As with any other coin, players can buy up
to half of it at the counter, and what is left when the machine closes goes to the wallet of the admin who opened it.

- **Refilling a machine that pays chips:** it keeps the bets. Above 150% of its target the rest goes to the bank. Below 50% the bank
  helps, up to a limit a day.
- **Refilling a machine that pays another coin:** the chips that were bet are traded for that coin in the pool of both coins on
  this site. The admin who opened the machine pays that network fee. Trades are small and few, and wait while the price is much worse than in the
  last 7 days, because someone could bend the price of a small pool.
- **When there is no such pool:** half of the machine's coins are offered at the counter in the cashier, for chips, at 5% more than what the
  machine takes them to be worth. The machine buys the coin there too, at 5% less.
- **Running out:** a machine that can't pay the biggest win of its smallest bet closes by itself. It opens again once it is filled.
  Admins see that in the arcade and on the admin pages.

**The jackpot** belongs to all machines. Each chip that is bet on one is 1 chance in 1,000,000 (an option) to win all of it, in EVR.
It can be won from 1 EVR on.

## The daily wheel

Everyone can spin it once a day (UTC) at no cost, for real prizes. An admin opens it from the page of the casino. It gives chips from
the bank, up to a limit a day, coins and collectibles that an admin put in, and quibs.

A **quib prize** is a level, from common to ultra rare. The first wheel starts at uncommon, because a common one is worth less than an
ordinary egg. The winner has 30 days to have it made, and pays for that as for any new quib. It is drawn with a chance of 100% for its level, which its
record says, so the draw can be checked like any other. Without an open Quibloom game there are no quibs on the wheel.

One person with many accounts is the main risk. So an account needs three things (`deposits.py` and
`why_not_you` in `daily.py`), on the network of the casino:

- Its wallet received at least 100 EVR in total from outside this site at some time. Free EVR for new accounts, change and payments
  from others here don't count. This needs `addressindex` on the node, like the rest of the site.
- It made at least one quib, and the payment for it is confirmed. What became of the quib doesn't matter.
- It is 1 day old.

By default all players together have 200 spins and 1 quib a day, and ultra rare ones are not on a new wheel.

## Quibs

- The quib of a player sits at the table with them. It never changes the odds, and nothing that happens in the casino can harm it.
- A well-kept quib in the linked Quibloom game brings a few chips a day, never worth more than half of its upkeep.
- A win of 20 times the bet or more brings it a treat, once a day.
- Very rare results can be kept as **trophies**: one-of-a-kind assets with their own picture, which the player pays for and can sell.

## A night district

A casino only opens as the night district of a town of Quib Frontier that uses the same coin. The arcade has no door of its own to it:
players go in from the town, from its card in the arcade (Night district) or from the Night Market in the town itself. There they move
chips straight between their seat and their purse in town, whoever has a loan running there can't bet, and the bank pays the town a
daily rent of a part of the bets. See "The night district" in FRONTIER.md and `district.py`.

A new casino is ready, paused, once its coins are in a block. Join it to a town (Manage, Night district) and it opens. Take it out of
its town and it is paused again. Paused, nobody can bet, buy chips, spin the wheel or open a table, but open rounds and tables finish
and pay, and players take out what they have at the cashier, guests from other sites too. An admin can't open a casino that is in no
town. The migration `0007_casinos_in_towns` paused every open casino that was in no town, so nothing that anybody has changes.
The old address `/arcade/lucky/` leads to the towns in the arcade (308). Each casino's own addresses stay as they are.

## Texas Hold'em

Tables in a casino are played for chips. Everyone buys in with the same amount and the last player left takes it all. The casino keeps nothing.
Whoever opens a table can copy an invite link for friends. This is the only place for Hold'em: tables without a stake or with an entry in EVR
can't be opened any more, and the ones that exist finish as before.

The dealer game is closed. Open hands finish and pay. An admin can send what is left in a table back to whoever made it, in Arcade admin.

## Players of other DeFi Tome copies

Each copy tells the others about its open casinos over the relays that also carry [swaps and markets](SHARED_SWAPS.md). They are in the
arcade under **Casinos on other sites**. The site that opened a casino runs its games and holds the money. The others only show it.

A site with an `https://` address lets players in there. `scripts/public_site.py` sets it. Otherwise it is the first one in
`DJANGO_CSRF_TRUSTED_ORIGINS`, or `PUBLIC_SITE_URL`. A site without one lets them in [over the relays](#sites-without-an-address).
Players need no address either way: their own copy can run on their own computer.

1. A player looks at the casino on their own site, which says whose site holds their chips, and goes there. Their browser carries a
   **pass**, signed with the key of their address and good for 10 minutes and one use. They become a guest there: an account without
   a password or a wallet, for that address only. They can open nothing but the arcade there.
2. When they buy or bring chips, the casino writes a **bill** and sends them back to their own site. That site checks that the pot of the
   casino signed it, shows what it asks for, and pays from their wallet after they entered their password. The payment carries a fingerprint of the bill,
   so nobody can claim the payment of somebody else. The casino finds it on its own node and counts it once it is in a block.
3. What they move out goes to their address, with the usual proof.

The casino can't use a guest's wallet, so guests pay network fees in advance: their first payment has 0.1 EVR more in it. It lies at the
address of the jackpot, counts as theirs, pays the fee of each payment out, and can be moved out. If too little is left, the cashier
offers to add some.

One bill sells at most 1% of the bank to a guest, and each has at most 5 unpaid ones. An old bill brings what the EVR buys at the
price of that day. Guests don't get the daily wheel, since addresses cost nothing. Their quibs stay on their own site.

If a payment doesn't show up, the page of the casino on the player's own site has **Tell the casino again**. It never counts twice.
Nothing can force the owner of another site to pay out, and the pages say so. Code: `Lucky/letters.py`, `guests.py` and `elsewhere.py`.

### Quibloom and Hold'em

These, and the towns of Quib Frontier, have a **Play** or **Go to town** button in the arcade of the other copies too. It works the same way, with one difference: Quibloom moves real
coins and assets at each step, and a town at its wharf, so a guest needs a wallet there. They get a **guest wallet**, whose keys the site of the game holds.

1. The player's own site signs a pass for that site and puts a secret in it, the **ticket**. The other site signs them in as a guest and
   makes the guest wallet. A guest has no password, so they confirm each payment there with a button instead.
2. To fill it, the player types an amount there and is sent home. The request carries a code that only a site with the ticket can make.
   The player's own site shows what goes where, asks for the password, and pays. At least 10 EVR at a time, like every payment out of a wallet.
3. Coins and quibs in the guest wallet can be used in the games, or sent home. **Send home** has one destination: the address that the
   guest came with. EVR that is sent in full leaves nothing behind.

**Your guest wallets** in the player's own arcade leads back to each one, also after the game there has closed. Whoever runs the other
site could take what lies in a guest wallet, so both sites tell the player to keep only there what they play with.

Both copies need this version. A game of an older copy is listed without a Play button (`SharedGame.takes_guests`).
Code: `Lucky/game_elsewhere.py` for the player's site, `Lucky/guest_wallet.py` for the site of the game.

### Sites without an address

A copy on somebody's own computer, such as the Docker one, can't be opened by a browser elsewhere. Its games are played through the
player's own site: `/arcade/over/<key of the copy>/arcade/...` there is what `/arcade/...` is on that copy. Each page, form and move is
sent as an encrypted request over the relays (`DeFi/calls.py`), and the copy with the game lets its normal pages answer. Everything
above about guests, bills and guest wallets stays the same. Games themselves load from the player's own site, so only small texts travel.
It is slower than a site with an address, and it needs both copies to be running.

- **The site of the game** only answers for pages of the arcade, only for guests, and for each guest only to the site they came through.
- **The player's site** never shows a page from elsewhere as it comes. `Lucky/clean.py` takes it apart and keeps texts, boxes and forms.
  No script of the other copy runs, no field for a password gets through, and passwords typed here are never sent on. A line above
  each page says where it comes from. The session that the other copy gave the player stays on their own site.
- **When no answer comes**, a page says so. If something was sent, it may have arrived all the same, so it is never sent again by itself.

Code: `Lucky/over.py`, both sides. `EVRLIGHT_RELAYS=off` turns this off too.

## Fairness and proofs

Before a player bets, the site shows the fingerprint of a secret. The player adds a word. Secret, word and the number of the round
decide the result (`games/fair.py`), and the secret is shown after a row of rounds. Every payment to a wallet carries the IPFS address of
a proof with all rounds behind it. `/arcade/lucky/proof/<id>/` plays them again (`proof.py`).

## Keeping it running

`python manage.py refresh_lucky` counts payments, opens what is confirmed, finishes rounds that were left, refills machines and sends back
what is left of closed ones. `deploy/jobs.py` runs it every 5 minutes. A page that someone opens does part of it too.

## Tests

`python manage.py test Lucky` needs no node. The checks of the app itself are in its README. With real transactions on a private network:

```
python scripts/e2e_chain.py --evrmored <path> --only casino,elsewhere
```

`elsewhere` starts a second copy of the site, whose player buys chips here, plays and moves them out.

Add `--mainnet` with a node that was built with `scripts/evrmore-mainnet-style-regtest.patch`. Not tried: the public networks, Evrmore 2.0,
Safari and real phones. The daily wheel and Hold'em with chips are tested without a node only.
