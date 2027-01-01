# Clubs, badges, members-only coins, news channels and creator earnings

How DeFi Tome uses the asset types of Evrmore that are neither coins nor one-of-a-kind items.

| On the site | On Evrmore | What it does |
| --- | --- | --- |
| Badge | Qualifier `#CLUB`, sub-qualifier `#CLUB/#GOLD` | Is put on an address. It can't be sold or copied, and anyone can check it. |
| Members-only coin | Restricted asset `$COIN` | Can only be received by addresses whose badges fit its rule. |
| News channel | Message channel `COIN~NEWS` | Whoever holds it can post news about `COIN`, without being able to make more of it. |
| Creator earnings | Toll of Evrmore 2.0 | The creator gets a fixed amount of EVR for each one that is sent. |

After an update run `python manage.py migrate` and restart the site and its worker. Copies that should join each
other's clubs both need this version.

## Clubs (`/clubs/`, app `Tome/Clubs`)

- Starting a club makes a badge (1000 EVR on Evrmore, plus the network fee), or uses one that the owner has.
- People join by themselves for a price that the owner sets, or ask first, or only the owner adds them.
- Joining is one transaction: the new member pays the owner, Evrmore's 0.1 EVR for a badge and the network fee, and gets
  the badge. If any part can't happen, none does.
- The owner can give badges to any address, take them away, and make badges under the club's badge (100 EVR each).
- Members can always leave. That costs only the network fee.
- Requests show the address and the note of someone, never their username.
- The list of members is read from the network each time, so badges given with another wallet count as well.

Only ordinary addresses can have a badge. An address that several keys control together (P2SH) can't.
A badge can't move. After someone gets a new wallet, the site names the badges left at the old one, so that they can ask
for them again.

A guild of Quib Frontier can use a badge too. See [FRONTIER.md](FRONTIER.md), "Guild badges".

## Members-only coins (`/clubs/coins/`)

- Made with the usual form under **Create a coin or item**. The rule asks for all of some badges or for one of them.
- The page of a coin says who can hold it and whether the visitor can. Its creator can freeze an address, pause the
  coin, make more, and change the rule there.
- Rules can only name badges like `#CLUB`. Someone who has `#CLUB/#GOLD` passes for `#CLUB`, but no rule can ask for
  `#CLUB/#GOLD` alone.
- Evrmore itself enforces rules. `Wallet/holder_rules.py` asks the node beforehand, so that people read a reason instead
  of a failed transaction. That covers sending, swaps, the market, pools, and moving to a new wallet.

## News channels

See [ANNOUNCEMENTS.md](ANNOUNCEMENTS.md). News that another copy published is read from the network
(`Announcements/reader.py`), by the background worker, for assets that someone here holds or follows.

## Creator earnings

- An optional field in the form that makes a coin or item. It shows only where tolls are active, which needs Evrmore 2.0.
  Nobody can change it later.
- Whoever pays the network fee pays it: on sends, market trades, swaps, pools and lending, and trades with other copies.
- The asset page, the send page, markets and swaps tell people the amount beforehand (`Wallet/asset_terms.py`).
- An item that is offered for a swap moves twice, first to the address of the offer and then to the buyer, so its creator
  is paid twice.
- Assets with a toll can't be sold for bitcoin, because the lock can't pay it.

## Other copies of DeFi Tome

Clubs that people can join are listed on every copy, and joining, leaving and asking work from there. Requests travel as
described in [SHARED_SWAPS.md](SHARED_SWAPS.md). The copy with the club makes the transaction. The other copy signs its
part only after it checked that the right badge goes to the right address and nothing else leaves the wallet.

Someone who leaves a club from another copy pays with the address that has the badge. Otherwise a stranger could ask to
take away somebody else's badge.

## For developers

`Practice/chain.py`, class `AtomicTransaction`. Everything it is told to do goes into one raw transaction.

- `tag(holder, badge, addresses, remove=False)`: `holder` has the badge itself. At most 50 addresses.
- `issue_asset('qualifier' | 'sub_qualifier' | 'restricted', name, to_address, rule=...)`, and `toll=`, `toll_address=` for coins
  and items.
- `reissue_asset(coin, to_address, quantity, owner=, rule=)`: members-only coins always need their rule given again.
- `freeze(owner, coin, addresses=None, end=False)`: without addresses, for everyone.

Raw outputs for tags, rules and freezing are in `Wallet/rpc.py` (`tag_script`, `holder_rule_script`,
`freeze_all_script`), next to `_toll_outputs`, which adds what a transfer owes to creators.

Costs that are easy to miss: making more of a members-only coin burns 100 EVR. Once tolls are active, a change that makes
no more coins burns 1 EVR instead.

## Tests

`python manage.py test Clubs Announcements`, and on a private network with real nodes, for both Evrmore versions:
`python scripts/e2e_practice.py --evrmored <path> --only badges`. Not tried on the public networks.
