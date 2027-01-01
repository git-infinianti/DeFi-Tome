"""What a player's clerks report when they open the ledger: what they hold in the Counting House now, read from the network,
and the Quibery rate.

The Quibery rate works like the rate that a central bank watches: the average yearly rate that borrowers pay across all lending
markets here, weighted by how much each has lent out. It is not set by anybody and pays nothing by itself. It tells a player
whether a savings desk or a market pays more or less than money costs on this site right now.
"""
from decimal import Decimal

from django.utils import timezone

from Chain.chain import ChainError, NodeUnavailable
from Listings.templatetags.market_tags import market_symbol


def _plain(amount, places=8):
    return f'{Decimal(amount).quantize(Decimal(1).scaleb(-places)).normalize():f}'


def quibery_rate(markets=None):
    """The lending-weighted average borrowing rate, in percent a year, or None where nothing is lent out."""
    from Frontier.house import lending
    markets = lending.list_markets() if markets is None else markets
    lent = sum((state.lent for state in markets if state.is_ready), Decimal(0))
    if not lent:
        return None
    weighted = sum((state.lent * state.borrow_rate for state in markets if state.is_ready), Decimal(0))
    return (weighted / lent).quantize(Decimal('0.01'))


def holdings(user, warn_below):
    """What someone holds in the Counting House, in rows for the ledger. Raises NodeUnavailable without the network."""
    from Frontier.house import lending, pools, savings
    rows = []
    for fees in pools.list_fees(user):
        pool = fees.state.pool
        rows.append({
            'kind': 'pool', 'title': f'{market_symbol(pool.coin_a)}/{market_symbol(pool.coin_b)} pool',
            'words': f'{fees.state.user_percent}% of the pool. Fees so far: {_plain(fees.earned_a)} {market_symbol(pool.coin_a)} '
                     f'and {_plain(fees.earned_b)} {market_symbol(pool.coin_b)}.',
            'alert': False,
        })
    markets = lending.list_markets(user)
    for state in markets:
        if state.user_receipts:
            coin = market_symbol(state.market.coin)
            rows.append({
                'kind': 'lend', 'title': f'Lent {coin}',
                'words': f'Worth {_plain(state.user_value)} {coin} now, earning about {state.savings_rate:.1f}% a year.', 'alert': False,
            })
    for state in lending.held_loans(user):
        loan = state.loan
        coin = market_symbol(loan.market.coin)
        health = 'unknown, because there is no current price' if state.health is None else f'{state.health:.2f}'
        rows.append({
            'kind': 'loan', 'title': f'Loan of {coin}',
            'words': f'You owe {_plain(state.debt)} {coin}. Health {health}; below 1 anyone can settle it.',
            'alert': state.health is not None and state.health < warn_below,
        })
    now = timezone.now()
    for bond in savings.certificates_of(user):
        coin = market_symbol(bond.desk.coin)
        due = bond.matures_at <= now
        rows.append({
            'kind': 'bond', 'title': f'Savings of {coin}',
            'words': (f'{_plain(bond.payout)} {coin} ' + ('can be cashed in now.' if due else f'on {bond.matures_at:%b %d, %Y}.')),
            'alert': due,
        })
    return rows, markets


def read(user, warn_below):
    """(rows, quibery rate, problem). Without the network, the rows are empty and problem says why."""
    try:
        rows, markets = holdings(user, warn_below)
        return rows, quibery_rate(markets), ''
    except (NodeUnavailable, ChainError) as exc:
        return [], None, str(exc)
