# Quib Exchange

A stock market game at `/arcade/exchange/`. App: `Tome/Exchange`.

## One market

The stock of a company is a coin that already exists. There is no share asset, no order book and no price of its own: buying, selling,
the basket, bets and growth all place or take orders in the ordinary market (`Listings`). The page of a market names the company behind its coin.
Starting a company opens the COIN/EVR market if there is none. A market that an admin closed stays closed.

## Who has a say

- **The coin** belongs to whoever has its administrator token, `COIN!`. Only they can start its company, make more of the coin (if it is reissuable), and hand the token over.
  Admins can also start companies for coins whose token the site itself keeps. Those coins are made in their own game, not here.
- **The company** is run by its founder, or by somebody of this site who has more than half of the coins in people's hands, on average since the last earnings day.
  They set the terms, which start after the next earnings day. They can step down, and take charge again later.
- From 40% on, and again past half, the founder and whoever runs the company get a notice on every page and an email (if their address is confirmed).
- A founder can hand `COIN!` to the holder of the majority. That can't be undone, needs the password and the name typed out.
- Whoever gets `COIN!` in another way, such as a swap, can claim to be the founder.

## Where the money comes from

Only from use. Nothing is ever made for a company.

- **Trading fee**: 1% by default, 0 to 2%, set by whoever runs the company (`rules.TERMS`). Whoever takes an order pays it in EVR, as an output of the trade's own transaction:
  buyers on top of the price, sellers out of what they get. Whoever placed the order gets exactly their price.
  Fees below 0.002 EVR are left out. Coin/coin markets, swaps, bitcoin and orders taken from other sites have no fee.
- **Lunch**, paid in the coin by owners of quibs at work.

What the arcade games themselves earn does not go to companies: it already belongs to somebody by the rules of those games.

## Earnings day

`earnings.py`, normally every 7 days (3 to 30). The vault is read from the network, the network fee comes off, and the rest is split:

1. 40% (20 to 80, ±10 points by season) to the quibs that worked, by power and time. Talent, demand, lead and lunch multiply it.
2. The rest to every address with the coin, on this site or not, by the average of looks at random moments, 3 to 15 hours apart. Not counted: addresses of the site
   itself (games, offers, vaults, towns) and burned coins.
3. Shareholders vote how much of their part goes into growth. That buys the coin from the cheapest orders up to 5% above the median price of the last 14 days, only when at least three
   people made at least three trades, and never from the founder or manager. What was bought is shared out next time.

Parts are written down before they are sent, and a payment that fails is owed again. Less than 0.02 EVR in all waits for the next day.

Seasons compare the prices of all companies with those of a week ago: 5% up is a bull market, 5% down a bear market.

## Betting on a fall

Uses lending (`Practice.lending`): borrow the coin against EVR, sell, buy back, repay. It needs an open lending market for the coin and reported prices.
Losses have no limit, and others may pay off an unsafe loan.

## Other sites

Open companies are told to other copies in a note with the topic `defi-tome-company` (`Casino/shared_games.py`). People there trade the coin through the shared market, and get dividends
at their own address. Quibs work, and shareholders vote, only on the site that runs the company.

## What has to be trusted

The site has the key of the vault, so it holds the earnings between two earnings days. Coins and quibs stay in their owners' wallets.

## Running and testing

- `python manage.py refresh_exchange`, every 5 minutes, is part of the regular jobs.
- `python manage.py test Exchange`
- `python scripts/e2e_practice.py --evrmored <path> --only exchange`
