# Arcade Limits, Stats and Leaderboard

The arcade was called the casino until December 2026. The code still says `Casino` in names that
the database or saved links depend on. Everything here is in that app. Pages: `/arcade/stats/` and
`/arcade/leaderboard/`. Old `/casino/`, `/poker/` and `/listings/dec/` links lead to the new pages.

## Spending limits

`Casino.limits.check_spend(user, amount_evr)` must run once before every payment a player
makes to play, outside any database transaction. It raises `SpendingLimitReached`, whose
message is written for the player. An amount of 0 always passes, so free games can call it.

- **Networks:** real and test coins are counted apart. The limits and rules are the same on both.
- **Daily limit:** covers any 24 hours and everything that costs EVR in the arcade together. Lowering works at once;
  raising or removing it starts after 24 hours.
- **Break:** 1 day, 7 days or 30 days. It stops every payment and can only be made longer.
- **What counts:** EVR paid for casino chips, not each bet with them, because chips are bet again
  and again. Also old dealer bets unless their settlement failed, and Hold'em entries in EVR in
  `PokerSeat.SPENT_STATUSES`. Refunded entries stop counting.
- **Games with chips** call `check_player(user)`: it asks that the player confirmed being 18 or
  older and is not on a break. A Hold'em buy-in in chips does this too. Older free tables never ask.
- **Simultaneous bets:** the check takes the database write lock and reserves the amount for
  60 seconds. A bet recorded later than that is not seen in between. If a bet is refused after
  the check, its amount counts until the reservation runs out.
- The admin site shows limits but cannot change them.

## Leaderboard

Weeks start on Monday at 00:00 UTC. Players can hide themselves, which also removes them from
Discord. Guests who play from another copy of the site have no name here. There are three lists:

- **Casino:** the biggest win of one round as a multiple of its bet, without jackpots. Then fewer
  rounds. Every casino has its own coin, so amounts can't be compared, and counting won rounds
  would only reward betting more. The list also shows rounds won (paid more than the bet) and played.
- **Hold'em:** games won. Wins at older free tables count, so someone could collect them with several accounts.
  Wins with a stake (chips or EVR) are shown separately and break ties.
- **The dealer game:** it has ended. Its old results stay under All time.

The leaderboard never shows amounts. Each player sees their own on Your stats: for each coin what
they bet, what they got back and the difference, losses as plainly as wins. Different coins are
never added up.

## Hold'em

- **Tables with chips** belong to a casino (`PokerTable.house`) and are on its floor. The buy-in
  moves from the seat to the table and the winner gets all of it. The casino keeps nothing, and no
  transaction is sent. `Lucky/holdem.py` moves the chips, and `bank.on_tables` counts them as chips
  of players. They come back if a game never starts. If everyone leaves a running game, the pot is
  shared by the points that each player had. A paused casino opens no tables, and running games finish.
- **Free tables and entries in EVR** are no longer offered. Tables that were open still finish, refund
  and pay, and their players find them in the arcade. `/arcade/holdem/new/` leads to the casino.

## The dealer game has ended

Nobody can open a table or play a new hand. Open hands finish and pay as before
(`finish_dealer_hands` still has to run), and past hands can be read and checked at
`/arcade/dealer/hands/`. What is left in the vault of a table goes back to the admin who made it:
**Arcade admin > Closed dealer tables > Send it back**. The admin who presses the button pays the
network fee. Prizes of open, held and just paid hands stay in the vault.
