# Quib passport

Every quib that somebody paid for has a passport at `/arcade/quibloom/quib/ID/passport/`, linked from its page. It tells the
quib's whole life in chapters, and every stamp names where to check it. The same passport as JSON is at
`/arcade/quibloom/quib/ID/passport/?file=1`, with whole links, for wallets, explorers and other copies of DeFi Tome.

It only reads what the games already keep. It adds no rule and changes nothing. See `Tome/Quibloom/passport.py`.

| Chapter | What it shows | The proof of each stamp |
| --- | --- | --- |
| Born | The transaction that made the unique asset, and when it was destroyed | The transaction, the asset, its metadata on IPFS (with the draw), the check of the draw on its page |
| Raised | Where it grew up: a Quibloom game, or the daycare of a town | The payout whose proof carries the growing-up bonus, or the deed of the town in which it grew up |
| Owners | Who had it, numbered in the order they first did. Never a name | The transaction or entry in which each owner first shows, and the asset, whose every transfer is on the network |
| Quibloom games | Brought into a game, taken out to a wallet | The transaction |
| Towns | Arrived, left, bought after a bad loan, rented out, and the work it did (counted) | The transfer into or out of town, and the deed of the town record |
| Daycare | Came to be raised, got a caretaker, grew up, sent home ungrown; quiblings it raised as a caretaker | The deed of the town record, and a link to the passport of the other quib |
| Family | Hatched from an egg of two quibs, had an egg, retired as a keepsake (families.py, retirement.py) | The make transaction and the family record on IPFS, links to the passports of parents and eggs, the retirement record |
| Quibery desks | Sat down at a desk, left it, and seals earned while it sat there | The entry of the owner's Quibery record (each holds the hash of the one before), the seal and its IPFS details |
| Keeper's marks | Marks whose proof counts its care: those of an owner who looked after it before the mark | The transaction that put the badge on the address, the badge, the proof on IPFS that the badge carries |
| Runes | Runes it made as an artisan, repaired or wore | The deed of the town record, the rune's asset and metadata when it went to a wallet |
| Records | Its picture and the stats record of its last trip to a wallet | The IPFS document, and the transfer that carries it |

Below the chapters, the page reads the quib's metadata from IPFS field by field, as the
[Evrmore Metadata Specification](ASSET_METADATA_SPEC.md) names them, through `read_asset_metadata`, with the `evrmore_asset`
block that `asset_guide.finish()` adds.

## How the pieces are found

- A note of a town (`Frontier.Event`) is written in the same turn as its deed, which follows it. The deed of a note is the first
  deed of that town written at or after the note, whose `at` is the note's. Deeds that are still secret (what scouts see, for a
  few hours) are named with that note.
- The Quibery record's `seat` and `unseat` entries name the quib by its asset.
- A keeper's mark counts all sealed care of its owner's quibs, so a mark counts a quib when that owner has a care entry of it from
  before the mark.
- The growing-up bonus of Quibloom is a `grown` proof entry that names the asset (in games with care hours).

## Like its page

- Until it hatches nothing about its looks is shown: no name, no picture record, no metadata, no check of the draw.
- No player is named. Owners are numbers; towns show their own names.
- Links to pages that only open on one network (the record of a town) are shown as links only on that network.

## Checking it

- `python manage.py test Quibloom.test_passport`
- Untested: real IPFS, a live testnet, a quib with a long life across many towns (each town adds a few lookups).
