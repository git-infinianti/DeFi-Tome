# Simulating the quib economy

`scripts/quib_economy` plays months of a town, Quibloom, the casino and Quib Exchange with made-up players, also greedy and cheating ones. It runs in
memory, without a node, and never touches the database of the site. The rules are not copied: the towns and the exchange run the code of the
games, and the long runs of Quibloom and the casino call their formulas from a small ledger.

    python scripts/quib_economy/months.py --players 50 --strong 4 --days 60        # ordinary play, about 5 minutes
    python scripts/quib_economy/months.py --set town_buys=0 --set gather_berry=1.2  # the same with other options
    python scripts/quib_economy/attacks.py                                          # 32 tricks against a town, 16 minutes
    python scripts/quib_economy/attacks.py pump --seed 2 --set pledge_percent=50
    python scripts/quib_economy/attacks.py land_hoard land_squat                  # many accounts that keep all plots, owners who never pay
    python scripts/quib_economy/crafts.py                                           # what runes cost and bring
    python scripts/quib_economy/quibloom_casino.py --only hop
    python scripts/quib_economy/exchange.py looks

Run `months.py` after any change to a default of a town. Prices should stay within about half and double of where they start.

## What it found, and what changed

| Found | Changed |
|---|---|
| Everybody sells goods and nobody new pays for them: prices fell by 89 to 95% in 60 days, and by 84 to 91% with food and repairs | The town buys goods for 0.2% of its chest a day (`town_buys`). Quibs find a quarter as much, and buildings and runes cost less to match |
| Guards earned about 19 coins a day for each average quib, those who gather 1 to 5. Scouts could take 0.6% of the chest a day by repeating the price | `wage_percent` 0.3 to 0.1, `scout_percent` 0.1 to 0.01 |
| Scouts who agreed on a wrong price took the pay of honest ones | Nobody is paid for a report more than 5% from the market (`scout_market`) |
| One guard could vote 0.5% of the chest a week to a stall of its owner | `council_percent` 0.5 to 0.1 |
| Loans on goods with a pushed up price, or on quibs that count for more than they cost, are never paid back | `pledge_percent` 50 to 10, quibs count for half, and added security counts for the limit (`pledge_later`) |
| One quib passed around 25 accounts earned 22 days of Quibloom rewards in one day | What a quib earned on a day counts for its next player too |
| 20 accounts won nearly all quibs of the daily wheel, with the same 100 EVR | A new wheel has 1 quib a day instead of 3, fewer good ones and no ultra rare ones |
| Land (new): at 250 coins a plot and 12% a year (0.23% a week) of tax, land tax was 2.5% of what plots brought in 30 days. Keeping a plot by saying that it is worth a lot cost nearly nothing | A plot costs 100 (`plot_price`), land tax is 2% a week (`land_tax`). In 60 days of 50 players: all 36 plots owned by about 20 players, 89 sales, values said between 108 and 830; land tax was a fifth of what plots brought (1,198 of 6,164 coins), and goods prices 8% lower than without land. 18 accounts that kept all plots at a value of 2,000 paid about 590 coins a day (`land_hoard`), and an owner who says a plot is worth a fortune and never pays loses it after 4 days (`land_squat`) |
| Quib Exchange: one voter could take all dividends, a founder could mint coins just before earnings day, and more | Fixed with PR 120 |
| A town short of berries, with 30% less of them a day, saw berries rise to 2.2 times their first price in 60 days | Towns are rich in one good and short of another by 25% (`rich_percent`, `poor_percent`) |
| Taxes and a voted budget: with the first level of a public work at 500 coins, 60 days of taxes from 50 players would never build one | The first level costs 100 (`works_coin`). Taxes brought in about 20 coins a day at 0.5% and 5%, and prices stayed within 1% of a town without taxes. Votes weigh taxes paid, so more accounts weigh nothing more |
| Storm insurance: storms can be read from the blocks up to 48 hours ahead, so cover that starts sooner insures known storms. A player with two accounts could rent a quib to the insured one only for the trips that a storm will hit. A rented quib's owner gives most of a haul, and the renter would gain from every storm | Cover starts 48 hours after buying (`waiting_hours`), every trip uses cover by its worth times its hours out of 8, a policy only covers the quibs that its player had when buying and kept since, a renter only insures their own part, and claims go by what a trip was worth when it left at the steady price. In `attacks.py`: an oracle that only sends trips into storms made 1.3 coins a day against 4.0 for going out as usual and paid the pool 1.1 more than it got (`insurance_oracle`); the two account shuttle made 2.9 against 4.0 and paid the pool 1.9 more (`insurance_shuttle`); doubling the spot price before a trip left made it count 1.7% more, for 391 coins of trading losses (`insurance_push`). In 60 days of `months.py` the pool paid back 62% of premiums, the rate fell from 15.4% to 10.8% as guards came, and prices ended within 3% of a town without insurance |

Options are set when a town, game or wheel opens. Admins can change those of a town or a Quibloom game later, like a central
bank, and each change is a line of the [money record](MONEY.md). `python scripts/quib_economy/quibloom_casino.py --only burns`
compares the coins an admin makes to keep a fund full with what burns take out again.

## Still open

- **Pushing up a price** and never paying the loan still works for somebody with very many coins (400,000 in the test). Savers lost up to about 3,500 of 180,000.
- **Quibs as security** are only safe while a coin is worth less than about 0.05 EVR. Nothing watches that price.
- **One person with many accounts** is stopped nowhere for good, only made less worthwhile.
- **Sharing one coin** between Quibloom, a casino and a town: a Quibloom fund of a billion brings out several town chests of coins in a year, which then
  compete with the chips that the casino sells, and can win its EVR jackpot. Use a chip price near what the coin really costs, or a coin for each.
- **No coin is ever destroyed** unless a game destroys a part of purchases (0% unless changed).
- The chest of a town gets smaller over time, as it pays wages and buys goods. All of that are parts of what is left, so it slows down and never ends.
- Cheap mischief: filling the notice board with tiny offers, or the crew of somebody's ship without bringing coins.

The players are simple. Real ones come and go, talk to each other and find tricks that nobody tried here. What a coin is worth outside is not simulated.
