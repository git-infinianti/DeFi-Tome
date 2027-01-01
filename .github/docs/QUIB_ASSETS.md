# Evrmore in the quib games

The quib games (Quibloom and Quib Frontier, with the Counting House, the night district and the Quib Exchange inside it) are
where DeFi Tome shows what Evrmore can do: every kind of asset, used for what Evrmore made it for, with full metadata that says
so. Players see it at `/arcade/quibloom/evrmore/` ("Evrmore in the quib games"), linked from the arcade lobby and every town.

The list below is made from `Tome/Chain/asset_guide.py`. Change it there, and the page follows.

| Kind | On Evrmore | Made for | In Quibloom | In Quib Frontier | Costs |
| --- | --- | --- | --- | --- | --- |
| Main asset | Main asset, `ROOT` | The name of a project. Whoever holds its owner token can make more of it and make assets under it, so everything under the name provably comes from the same owner. | — | The Counting House. Every coin, share, receipt, certificate and channel of the games is made under it, so anyone can check where it comes from. | 500 EVR, which Evrmore destroys. |
| Coin of a game or company | Sub asset, `ROOT/NAME` | A coin or product of a project. Only the owner of the name above can make it, which proves whose it is. | The coin of each game, that players earn by caring and pay upkeep with. | The goods of each town, shares of savings pools, lending receipts, and the coins of companies on the Quib Exchange. | 100 EVR, which Evrmore destroys. |
| One-of-a-kind item | Unique asset, `ROOT#TAG` | Something that exists once: a collectible, a ticket, a certificate. It can never be split or copied. | Every quib, with its picture and the record of its draw. | Runes, savings certificates, loan tickets, and the trophies of the night district. | 5 EVR, which Evrmore destroys. |
| Owner token | Owner (administrator) token, `NAME!` | Control of an asset: whoever holds it can make more, change its metadata, make assets under it and post news for it. | The site holds that of a game coin made here, so only a game that runs short can make more. | The founder of a company on the Quib Exchange keeps the one of its coin, so a takeover never takes the coin. | Comes free with its asset. |
| Channel | Message channel, `ROOT~NAME` | Messages from the owner of an asset. A message is an IPFS document that goes with a transfer of the channel, and can say when it stops being true. | — | The price channels of the Counting House. Each price says when it runs out, so nobody lends on an old one. | 100 EVR, which Evrmore destroys. |
| Badge | Qualifier, `#NAME` | A mark on an address, such as a membership or a check that was passed. It can't be sold, moved or copied, and every wallet can read it. | Keeper's marks: proof on Evrmore that somebody looked after quibs well for months. | Guild badges, that show which addresses belong to a guild. | 1000 EVR to make it and 0.1 EVR for each address it goes on, which Evrmore destroys. |
| Level of a badge | Sub-qualifier, `#NAME/#LEVEL` | A badge under a badge, for levels or groups that one authority hands out. Who has it also passes every rule that asks for the badge above. | The three levels of the keeper's mark, for 90, 180 and 365 days of good care. | — | 100 EVR, which Evrmore destroys. |
| Members-only coin | Restricted asset, `$NAME` | A coin that Evrmore only lets addresses hold whose badges fit its rule. Made for coins that may only go to people who passed a check. | — | Coins of a guild, that only addresses with the guild's badge can receive. | 1500 EVR to make it and 100 EVR each time more is made, which Evrmore destroys. |
| Freezing | Freezing an address or a whole restricted asset, `(a change to $NAME)` | The owner of a members-only coin can stop it at one address, or everywhere, and let it go again. | — | A guild leader can freeze the guild's coin at the address of somebody who left the guild, never at that of a member. | Only the network fee. |
| Making more | Reissue, `(a change to NAME)` | Making more of a coin that was left reissuable, or changing its metadata. It can also be closed for good. | A game whose coin runs out makes more, and the rules of the game go into its metadata. | A company on the Quib Exchange changes the details of its coin. | 100 EVR, or 1 EVR for a change that makes no more once tolls are active, which Evrmore destroys. |
| Destroying | Sending to a burn address, `(a transfer)` | An asset sent to a burn address is gone for good, which anyone can check. Every new asset also destroys EVR. | A quib that leaves, or that its player rerolls, and the share of purchases that a game destroys. | A rune that comes into a town to be used. | Only the network fee. |
| Creator earnings | Toll (Evrmore 2.0), `(part of an asset)` | An amount of EVR that goes to the creator each time the asset is sent. Set when the asset is made; nobody can change it later. Whoever sends pays it. | — | A rune taken out to a wallet pays the owner of the artisan quib that made it, each time it changes hands. | Nothing to set it up. Only on networks where Evrmore 2.0 is active. |
| Note on a transfer | Transfer message, `(part of a transfer)` | An IPFS document that goes with a transfer, optionally with a time when it runs out. | The proof of every payout and of every keeper's mark, and the saved stats of a quib that leaves the game. | The statement of goods that leave a town, and prices that run out. | Only the network fee. |

## Metadata

Every asset that the games make goes through `asset_guide.finish()` before it is stored on IPFS. Besides the fields of the
[Evrmore Metadata Specification](ASSET_METADATA_SPEC.md) that the game fills in (name, description, type, picture, icon), it
adds:

- `issuer`: the game and the site, such as "Quibloom on defitome.com".
- `keywords`: always `evrmore`, the kind of asset and the game, after the game's own words.
- `evrmore_asset`: what kind of asset it is on Evrmore, what Evrmore made that kind for, what it does in this game, which
  game, the name of the specification, and `proof`: where the proof of game in this metadata is and how to check it.

Evrmore ignores fields that the specification does not name, so `evrmore_asset` and the records of the games (`practice`,
`quibloom`, `quib_frontier`, `casino_win`) are read by wallets and explorers that know them and harm nobody else.

New assets are strict: no name or no description is a mistake, and nothing is sent. Assets already on the network that only
get new numbers (a game coin that runs out, a company that changes its details) keep what their creator wrote, and a field
that breaks the specification is left out instead of refused.

`Chain/tests_asset_guide.py` fails when a module of the games builds metadata or issues an asset without going through
`finish()`, or when Evrmore gets a kind of asset that the guide does not have.

## Keeper's marks

`Tome/Quibloom/marks.py`. A badge (qualifier) `#ROOT_KEEP`, with three levels under it (sub-qualifiers):

| Level | Badge | Good days |
| --- | --- | --- |
| Steady keeper | `#ROOT_KEEP/#STEADY` | 90 |
| Devoted keeper | `#ROOT_KEEP/#DEVOTED` | 180 |
| Elder keeper | `#ROOT_KEEP/#ELDER` | 365 |

- A good day is a day (UTC) on which a player's quibs together earned at least 12 hours of good care, by the same rule as
  rewards. Only care that the game sealed into proof entries counts, played again from them. Several quibs at once make no day
  longer, and a day with a little care is not a good day. The levels match the steps at which interest goes up.
- An admin makes the badge and its levels once, with a step-by-step wizard at `/arcade/quibloom/evrmore/marks/`: four steps,
  one transaction each (1000 + 3 × 100 EVR, which Evrmore destroys). Each step shows the name, the kind, the cost and the
  metadata it will write before anything is paid, and opens only once the step before is in a block, because each level is
  made with the badge. A step that is no longer the next one when the form arrives is refused. The Counting House holds them.
  Evrmore makes one new asset per transaction, so the four can't be one.
- A player asks for the highest level earned and pays what Evrmore destroys for a badge on an address (0.1 EVR) and the network
  fee. The proof, with every care entry that counted, goes on IPFS, and its hash is the message of the badge in the same
  transaction. `marks.check()` plays it again.
- A mark stays when the quibs leave. It can't be sold or moved. A members-only coin whose rule asks for `#ROOT_KEEP` is for
  proven keepers only, because every level passes that rule.

## Guild coins and freezing

A guild whose badge is set lists the members-only coins (restricted assets) whose rule asks for that badge. Evrmore refuses to
send them to any address without it. The leader, when they control such a coin, can freeze it at the address of somebody who
left the guild, and let it go again. Freezing a current member's address is refused, so no leader can take away what members
hold. See `Frontier/badges.py`.

## Runes pay their maker

Where Evrmore 2.0 is active, a rune taken out to a wallet is made with a toll of 0.05 EVR for whoever has the artisan quib that
made it in that town. Whoever sends the rune pays it, also when it comes back into a town to be used. Nobody can change it
later. See `Frontier/rune_wharf.py`.

## Checking it

- `python manage.py test Chain.tests_asset_guide Quibloom.test_marks Frontier.tests.test_badges Frontier.tests.test_rune_wharf`
- Untested on a real node: a badge that carries a message, tolls on runes, and freezing from the guild page.
