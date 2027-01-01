# The Quibery

The Counting House as a game of its own, made in Godot, next to Quib Frontier. A player runs a treasury with their grown quibs as
clerks. Everything that moves coins is still a transaction of the Counting House (`Tome/Frontier/house`), confirmed with the password
on its own pages: every pool share, lending receipt, loan ticket and savings certificate works exactly as before. The Quibery is the
game around it: `Tome/Quibery` on the site, `games/quibery` in the browser, at `/arcade/quibery/`.

## The loop

1. **Ledger.** The clerks report what happened since the last visit and what the player holds now, read from the network: pool
   shares and their fees, coins lent out, loans and their health, savings certificates and when they are due. Beside it the
   **Quibery rate**: the average borrowing rate of all lending markets, weighted by what each has lent out. Like the rate a central
   bank watches, it says what money costs on the site right now. Nobody sets it and it pays nothing.
2. **Order board.** Each desk with a clerk finds 1 + its skill orders a day, in what is really going on (`orders.py`):
   - Teller: an EVR pool whose price is 3% or more away from the reported price. Swapping pulls it back, the way a central bank's
     market operations steer a price.
   - Pool keeper: fees to collect, thin pools of town or company coins, town or company coins without a pool.
   - Lender: your own loan getting close to being settled (a skilled lender warns sooner), loans in trouble that anyone can settle
     for the bonus, markets where almost everything is lent out.
   - Saver: your certificates that are due, desks with interest set aside.
   - Appraiser: becoming a price source, or prices of yours that run out.
   Orders about a coin of a Quib Frontier town or a Quib Exchange company say so. An order never pays anything of its own: what the
   player earns is what the transaction earns. A player takes 3 to 12 orders a day, by rank.
3. **Desks.** Grown quibs from the wallet sit at five desks. A clerk stays in its owner's wallet, like an Exchange worker. It learns
   only from confirmed work at its desk (skill 0 to 4 at 0, 5, 15, 40 and 100 pieces of work), which lets it find more orders. A
   quib is a clerk, a town resident or a company worker, never two at once (`clerks.why_busy`, registered in
   `Frontier.wharf.KEPT_BY_OTHERS` and `Exchange.work.KEPT_BY_OTHERS`). A clerk whose quib leaves the wallet leaves its desk.

## Town bonds

In every Quib Frontier town that sells bonds, the Quibery keeps a reserve and trades town bonds with players at its rate: it buys at the
reference rate and a band above it, and sells the bonds that it holds at the band below it, a part of its reserve a day. See
[Town bonds](FRONTIER.md#town-bonds). The rate enters each town's record with `Frontier.bonds.note_rate(land, basis_points, source)`;
`Frontier.bonds.published_rate()` reads it from `Quibery.central.reference_rate()` once the Quibery sets one.

## Ranks and the seal

| Rank | Work | Days | Desks | Orders | Also | Desks open | Orders a day |
|---|---|---|---|---|---|---|---|
| Counter hand | | | | | | Teller, Pool keeper | 3 |
| Teller | 8 | 3 | 2 | 2 | | + Saver | 5 |
| Treasurer | 30 | 10 | 4 | 10 | | + Lender | 8 |
| Master of Coin | 90 | 30 | 5 | 30 | certificate cashed in at term, a loan repaid or settled | + Appraiser | 12 |

Work is a confirmed Counting House transaction made since the vault was opened. At most 3 count per desk per day, and taking coins
out of a pool counts against the pool keeper that day, so that spamming small swaps or moving coins in and out gets nowhere.

The **Quibery Seal** is a one-of-a-kind asset, `ROOT#SEAL<rank>-XXXXXXXX`, under the Counting House's main asset, one per rank. The
player pays the 5 EVR burn of a unique asset and the network fee. Its metadata (Evrmore metadata spec, via
`Chain.issuer.publish_metadata`) holds the rank, the hash of the record and the transactions behind it.

## Proof of game

Every step is an entry in the vault's record (`record.py`): `open`, `seat`, `unseat`, `work`, `take`, `drop`, `done`, `seal`. Each
entry holds the SHA-256 of the one before. `rules.replay()` turns a record into rank, skills and finished orders, with no clock,
database or network, so any site with the record (`/arcade/quibery/record/`) and a node can check it: each `work` entry is a txid.
A rule change needs a new `rules.RULES` version that keeps the old numbers for old records.

## Testing

    python Tome/manage.py test Quibery
    godot --headless --path games/quibery -s tests/test_all.gd
    python scripts/e2e_chain.py --evrmored <path> --only quibery
    python scripts/build_quibery.py --godot <path>

The regtest scenario grows a quib in Quibloom, seats it, reports a price that puts a pool out of line, takes the order, swaps on the
Counting House's page and checks the record against the node.

## Not done yet

- Shared pools and markets of other copies are read in the ledger, but only this site's pools make orders; work done on another copy
  (an outside request) does not count yet.
- Not tried on the live testnet, Evrmore 2.0, Safari or real phones.
