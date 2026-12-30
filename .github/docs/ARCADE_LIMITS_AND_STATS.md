# Arcade Limits, Stats and Leaderboard

The arcade was called the casino until December 2026. The code still says `Casino` in names that
the database or saved links depend on. Everything here is in that app. Pages: `/arcade/stats/` and
`/arcade/leaderboard/`. Old `/casino/`, `/poker/` and `/listings/dec/` links lead to the new pages.

## Spending limits

`Casino.limits.check_spend(user, amount_evr)` must run once before every payment a player
makes to play, outside any database transaction. It raises `SpendingLimitReached`, whose
message is written for the player. An amount of 0 always passes, so free games can call it.

- **Networks:** real and test coins are counted apart. The limits and rules are the same on both.
- **Daily limit:** covers any 24 hours and both games together. Lowering works at once;
  raising or removing it starts after 24 hours.
- **Break:** 1 day, 7 days or 30 days. It stops every payment and can only be made longer.
- **What counts:** dealer bets unless their settlement failed, and Hold'em entries in
  `PokerSeat.SPENT_STATUSES`. Refunded entries stop counting.
- **Simultaneous bets:** the check takes the database write lock and reserves the amount for
  60 seconds. A bet recorded later than that is not seen in between. If a bet is refused after
  the check, its amount counts until the reservation runs out.
- The admin site shows limits but cannot change them.

## Leaderboard

Ranks players by hands won against the dealer and by Hold'em games won. Weeks start on Monday
at 00:00 UTC. Practice hands never count. Free Hold'em wins do count, so someone could collect
them with several accounts; paid wins are shown separately and break ties. Players can hide
themselves, which also removes them from Discord.

Each player sees only their own amounts, on Your stats. The leaderboard never shows amounts.
