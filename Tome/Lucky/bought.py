"""Which chips of a seat were bought with EVR. Only those can win the jackpot, because only they paid into it.

Coins farmed in Quibloom, brought in from a wallet, given by a quib, won on the daily wheel or sent from a town are the
same coin, and they are good for every bet and prize. They just don't take part in the jackpot: otherwise somebody
could farm cheap coins and win the EVR that other players paid in.

A seat counts its bought chips (Seat.bought_sats). A spin on a slot machine uses them first. Each of them is one chance
at the jackpot, as every chip was before. What the spin pays back in chips counts as bought in the same share as the bet
was, so a player who only ever bought gets as many chances as before, and chips from anywhere else never gain any. The
count never grows otherwise, and it is never more than the chips at the seat: whatever leaves in another way (a round at a
table, the counter, a payment to the wallet) takes the other chips first.

Nothing here touches the database, so the simulator runs the same rules.
"""


def counted(bet_sats, bought_sats):
    """How much of a bet on a slot machine is bought chips, and so how many chances at the jackpot it has."""
    return max(0, min(bet_sats, bought_sats))


def won_back(bet_sats, counted_sats, paid_sats):
    """What of a spin's payout in chips counts as bought: the same share as of the bet."""
    return paid_sats * counted_sats // bet_sats if bet_sats > 0 else 0


def after_spin(bought_sats, bet_sats, counted_sats, paid_sats, pays_chips=True):
    """The bought chips of a seat after a spin. A machine that pays another coin gives nothing back in chips."""
    return bought_sats - counted_sats + (won_back(bet_sats, counted_sats, paid_sats) if pays_chips else 0)


def capped(bought_sats, balance_sats):
    """Never more bought chips than chips, and never fewer than none."""
    return max(0, min(bought_sats, balance_sats))
