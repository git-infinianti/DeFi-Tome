"""Player-set spending limits, checked before every bet or entry payment."""


class SpendingLimitReached(ValueError):
    """The player's own limit or break forbids this payment. The message is shown to them."""


def check_spend(user, amount_evr):
    """Raise SpendingLimitReached when paying amount_evr now would break the player's limits."""
