# Swaps on every copy of DeFi Tome

Anyone can run DeFi Tome from this repository. Open swaps on one copy show up on all the others.

## What you need

- An Evrmore node of your own for the network, as for the rest of the site. Offers from other copies
  are checked on it, so without one none are shown.
- Nothing else. `python Tome/manage.py runserver` does the work in the background. If you start the
  site another way, also run `python Tome/manage.py run_lightning`.

`EVRLIGHT_RELAYS=off` in `.env` turns sharing off. Use the same relay as the copies you want to reach.

## What is shared

| Kind of swap | Seen on other copies | Can be taken there |
|---|---|---|
| Item for EVR or a coin, test network | Yes | Yes |
| Item for EVR or a coin, main network | Yes | No, only looked at |
| Anything for test bitcoin, if the seller allows it | Yes | Yes, see [LIGHTNING.md](LIGHTNING.md) |
| Offers to one person | No | No |

Market orders are not shared. They are filled by the site they are on.

An offer on the relay names the item, the price, the end date and the seller's address, never a
username. The relay is public, and anyone can keep a copy.

## How it stays safe

- **Nothing is believed.** The site's own node must confirm that the address holds the item and signed
  this very offer for the site that shows it. A copied, changed or invented offer is dropped.
- **Nobody goes first.** The buyer's copy builds the whole swap and signs the buyer's half. The seller's
  copy checks it, adds the other half and sends it. The network takes both or neither.
- **The seller's copy signs only a fair swap**: exactly the item, nothing else of the seller's, for at
  least the price, while the offer stands.
- **An ended offer is over.** No half signed by the seller ever leaves their site.
- The buyer pays the network fee. A copy that has been silent for 15 minutes disappears from the list,
  because it could not answer.

On the main network, a site would be signing away real items without its owner watching. That is why
taking swaps there is off (`TAKE_NETWORKS` in `Tome/DeFi/shared_swaps.py`).

## Test

```bash
python scripts/e2e_regtest.py --evrmored PATH --only other-sites
```

This runs two copies with their own databases on a private network, with a relay on this computer.
