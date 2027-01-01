# The money record: mints, burns and rule changes

DeFi Tome runs its coins the way a central bank runs money. Admins may make more of a coin and change any rule that can
change. What they can't do is do it quietly: every mint, every burn and every rule change is a line of the **money record**
before it takes effect, and anybody can check the record without the site.

Page: `/money/` (with a download at `/money/record.json`). Code: `Tome/Chain/ledger.py`, `Tome/Chain/ledger_views.py`.
The page is also the money dashboard of all quib games: the Quibery rate, and for every coin what was made, destroyed and is in
circulation (`Tome/Quibery/money.py`).

## What a line holds

| Part | What it is |
|---|---|
| Statement | A small JSON file: kind (`mint`, `burn`, `rule`), coin, amount, where (`quibloom:3`, `frontier:2`, `exchange:5`, `lucky:1`, `site`), what happened in words, who (`a site admin`, `the site`, or a player's wallet address, never a username), the rule with its value before and after, why, and the rules fingerprints. Stored on IPFS, so it has a CID. |
| Previous | The SHA-256 of the line before it on the same network. |
| Digest | SHA-256 of the line number, the previous digest, the SHA-256 of the statement and the txid. The CID is left out, so a statement that waited for IPFS can be stored later without changing the record. |
| Transaction | For mints and burns, the transaction that did it. A failed one stays in the record (so nothing after it changes) and counts for nothing. |

## Where it is also on the network

- **Burns** carry the CID of their statement in their own transfer to the burn address. (EVR can't carry a message, so a
  burn of EVR has none.)
- **Mints by reissue** (Quibloom "Make more", Quib Exchange "Make more") publish the coin's metadata again with a `money` part:
  everything made and destroyed so far, and the number and digest of the record's last line. So every reissue anchors the
  whole record up to then on Evrmore.
- **New coins** of Quibloom games and of towns say in their first metadata who decides (`money.who_decides`) and how rules
  change (`changing_rules`). The first supply of every new coin the site makes (also casino chips, slot machine coins and Exchange
  companies) is a mint line of the record.

## Rule changes

- **Quibloom** (`Quibloom/rule_changes.py`, page "Change the rules" on a game's manage page): any option. A change counts for
  what is earned from then on. Rewards that were earned before and not collected yet are marked with the fingerprint of the rules
  they were earned under, the old rules are kept in `Garden.past_rules`, and a proof carries them as `rule_sets`. The checks take
  each reward's own rules, so a proof after a change still plays back.
- **Quib Frontier** (`Frontier/open.change_rules`, page "Change the rules" on a town's manage page): any option that isn't
  `fixed=True`. The change is a `rules` deed of the town record. Every guard does it again with the same checks: fixed options
  stay, the options fit together, the fingerprint is theirs. Statements from before a change still check, because their
  fingerprint is one the town had (`open.rules_hashes`).
- **The site** (Settings): whether new coins can be added to later.
- **The Quibery rate** (`Quibery/bank.py`, page `/arcade/quibery/bank/`): the central bank's rate, which town savings, loans and
  fixed savings and Quibloom interest follow with their margins. See QUIBERY.md, "The central bank".
- A rule only changes while file storage (IPFS) is on, so that each change is public at once. Mints and burns don't wait for
  it: their statements are stored later by `python ./Tome/manage.py store_money_record`, which also checks the record.

## Burns

| Where | What is destroyed | Default in new games and towns | Older ones |
|---|---|---|---|
| Quibloom purchases | `burn_percent` of each purchase | 0% (unchanged) | as they were |
| Quibloom upkeep | `upkeep_burn_percent` of the upkeep paid in the coin | 25% | 0% |
| Quib Frontier fees | `fee_burn_percent` of every fee for the chest: trades, rents, sales for loans, guilds, buildings | 30% | 0% |

Town burns are inside the town record: the coins go to the owner `burned`, from which no rule moves anything. They stay in the
town's address, so the record and the network keep matching, and the town page and the money record count them.

## What the simulations say (Jan 1 2027)

- **Towns** (`months.py --days 60 --players 60 --strong 4 --set start_grown=false`): at 30%, 2,508 coins were destroyed in 60
  days, about 4% of what players got. Prices and what each kind of player earns stayed within 1% of a town without burns (50%:
  4,180 destroyed, same prices). `months.py` needs `--set start_grown=false` since towns start from a grown quib (PR 138).
- **Quibloom** (`quibloom_casino.py --only burns`, a fund of 1,000,000 coins that an admin keeps full): burns at 20% of purchases and
  25% of upkeep destroy 14 to 22% of what the admin makes. But those coins would otherwise have gone back to the reward fund, so
  an admin who keeps the fund full makes about as many more. What lowers the coins in players' hands is how much players pay
  compared with what they earn: upkeep and prices against rewards. Admins can now change those like rates.

## Tests

`manage.py test Chain.tests_ledger Quibloom.test_rule_changes Frontier.tests.test_burning`, and the money parts of
`Quibloom.test_coin`, `Quibloom.test_quibs` and `Settings.tests_coin_supply`.
