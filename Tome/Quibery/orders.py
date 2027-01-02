"""The order board: each day's orders, found in what is really going on in the Counting House, the towns of Quib Frontier
and the companies of the Quib Exchange.

An order never pays anything of its own. What a player earns by doing it is the real result: the better price of a swap, the
fees of a pool, the interest of savings or a loan, the bonus for settling a loan in trouble. What the Quibery adds is that it finds
these, and that a finished order counts towards a rank.

Each desk with a clerk finds up to 1 + its skill orders a day. An order is finished by a confirmed transaction of the right kind
(and, where it names one, in the right pool) within two days of taking it.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from urllib.parse import urlencode

from django.urls import reverse
from django.utils import timezone

from Chain.chain import EVR, ChainError, NodeUnavailable
from Listings.templatetags.market_tags import market_symbol
from Tome.rpc_client import get_current_network_mode

from . import rules

# A pool is out of line when its price and the reported price are this far apart.
GAP_PERCENT = Decimal(3)
# A pool of a town or company coin is thin while it holds less EVR than this.
THIN_EVR = Decimal(100)
# A price report that runs out within this long should be renewed.
RENEW_WITHIN = timedelta(hours=6)


@dataclass
class Order:
    id: str
    desk: str
    kind: str
    title: str
    why: str
    earns: str
    url: str
    finish: tuple
    match: dict = field(default_factory=dict)
    # 'town', 'company', 'shared' or '' and its name, when an order concerns a known currency.
    tie: str = ''
    tie_name: str = ''
    # Smaller comes first.
    urgency: int = 5

    def shown(self):
        return {
            'id': self.id, 'desk': self.desk, 'kind': self.kind, 'title': self.title, 'why': self.why, 'earns': self.earns,
            # The shared currency isn't a single town/company badge; its role is in the description.
            'url': self.url, 'tie': self.tie if self.tie != 'shared' else '',
            'tie_name': self.tie_name if self.tie != 'shared' else '',
        }


def _link(name, **query):
    return reverse(name) + (f'?{urlencode(query)}' if query else '')


def ties():
    """Known coins and their roles on this network; a shared coin isn't owned by one town."""
    from Chain.issuer import get_issuer
    from Chain.models import ChainAction
    from Exchange.models import Company
    from Frontier.models import COIN, Land, Ware
    network = get_current_network_mode()
    issuer = get_issuer()
    found = {issuer.root_name: ('shared', issuer.root_name)} if issuer and (
        not issuer.action or issuer.action.status == ChainAction.STATUS_CONFIRMED
    ) else {}
    for asset, title in Ware.objects.filter(
        unit=COIN, land__network_mode=network, land__status__in=(Land.STATUS_OPEN, Land.STATUS_PAUSED),
    ).values_list('asset', 'land__title'):
        found.setdefault(asset, ('town', title))
    for coin, title in Company.objects.filter(network_mode=network, status=Company.OPEN).values_list('coin', 'title'):
        found.setdefault(coin, ('company', title))
    return found


def _tie_words(tie):
    if not tie:
        return ''
    kind, name = tie
    if kind == 'shared':
        return f' {name} is the currency of the Counting House.'
    return f' It is the coin of the town {name}.' if kind == 'town' else f' It is the coin of the company {name} on the Quib Exchange.'


# ---------- What each desk finds ----------

def _teller(user, day, coins):
    from Frontier.house import pools, prices
    found = []
    reported = prices.live_reports()
    for state in pools.list_pools():
        pool = state.pool
        if pool.elsewhere or not state.has_coins or EVR not in (pool.coin_a, pool.coin_b):
            continue
        coin = pool.coin_b if pool.coin_a == EVR else pool.coin_a
        reports = reported.get(coin)
        if not reports:
            continue
        fair = prices.combine(reports)
        in_pool = state.price if pool.coin_a == EVR else state.price_b
        if not fair or not in_pool:
            continue
        gap = (in_pool - fair) / fair * 100
        if abs(gap) < GAP_PERCENT:
            continue
        short = market_symbol(coin)
        cheap = gap < 0
        found.append(Order(
            f'gap:{pool.pk}:{day}', rules.TELLER, 'gap',
            f'{"Buy" if cheap else "Sell"} {short}: the pool is {abs(gap):.1f}% {"below" if cheap else "above"} its price',
            (f'The pool sells {short} for {prices.plain(in_pool.quantize(Decimal("0.00000001")))} EVR, and price reporters say '
             f'{prices.plain(fair)} EVR. {"Swapping EVR for " + short if cheap else "Swapping " + short + " for EVR"} pulls the pool back '
             f'towards the fair price.{_tie_words(coins.get(coin))}'),
            'The difference in price, less the pool fee and the network fee. A big swap moves the price against you, so the page '
            'shows what you get before you agree.',
            _link('swap', pool=pool.pk), ('pool_swap',), {'pool': pool.pk},
            *(coins[coin] if coin in coins else ('', '')), urgency=2,
        ))
    return found


def _keeper(user, day, coins):
    from Frontier.house import pools
    found = []
    states = pools.list_pools(user)
    for fees in pools.list_fees(user):
        if fees.quote is None:
            continue
        pool = fees.state.pool
        found.append(Order(
            f'fees:{pool.pk}:{day}', rules.KEEPER, 'fees', f'Collect the fees of the {market_symbol(pool.coin_a)}/{market_symbol(pool.coin_b)} pool',
            'People swapped in a pool that you have shares of, and paid fees for it.',
            'The fees, in both coins of the pool, less the network fee.',
            _link('claim_fees', pool=pool.pk), ('pool_claim',), {}, urgency=3,
        ))
    with_pool = set()
    for state in states:
        pool = state.pool
        if pool.elsewhere or EVR not in (pool.coin_a, pool.coin_b):
            continue
        coin = pool.coin_b if pool.coin_a == EVR else pool.coin_a
        with_pool.add(coin)
        evr = state.reserve_a if pool.coin_a == EVR else state.reserve_b
        if coin in coins and state.is_ready and evr < THIN_EVR:
            found.append(Order(
                f'thin:{pool.pk}:{day}', rules.KEEPER, 'thin', f'Fill the thin {market_symbol(coin)} pool',
                f'It holds only {evr.normalize():f} EVR, so every swap moves its price a lot.{_tie_words(coins[coin])}',
                'A part of the fee of every swap in this pool, for as long as your coins are in it. If the price of the coin '
                'changes, you get back a different mix of the two coins.',
                _link('liquidity', pool=pool.pk), ('pool_deposit',), {}, *coins[coin], urgency=4,
            ))
    for coin, tie in coins.items():
        if coin not in with_pool:
            found.append(Order(
                f'open:{coin}:{day}', rules.KEEPER, 'open', f'Open a pool for {market_symbol(coin)}',
                f'Nobody can swap {market_symbol(coin)} for EVR in a pool yet.{_tie_words(tie)}',
                'You set the pool fee, and the fees of every swap go to whoever puts coins in. Opening it incurs the 100 EVR issuance burn, '
                'the network fee, and any additional Counting House service charge shown on the form.',
                _link('open_pool', first=EVR, second=coin), ('pool_open',), {}, *tie, urgency=6,
            ))
    return found


def _lender(user, day, coins, clerk):
    from Frontier.house import lending
    found = []
    warn = Decimal(str(rules.loan_warning(clerk)))
    for state in lending.held_loans(user):
        if state.health is None or state.health >= warn:
            continue
        loan = state.loan
        found.append(Order(
            f'guard:{loan.ticket_asset}:{day}', rules.LENDER, 'guard', f'Pay down your loan of {market_symbol(loan.market.coin)}',
            (f'Its health is {state.health:.2f}. Below 1, anyone can pay it off and take your locked coins with a bonus. '
             'Paying some of it back, or all of it, keeps them safe.'),
            'You keep your locked coins and stop the interest on what you pay back.',
            _link('manage_positions'), ('repay',), {}, urgency=0,
        ))
    for state in lending.unsafe_loans()[:5]:
        loan = state.loan
        if loan.elsewhere or loan.borrower_id == user.pk:
            continue
        found.append(Order(
            f'settle:{loan.ticket_asset}:{day}', rules.LENDER, 'settle', f'Settle a loan of {market_symbol(loan.market.coin)} in trouble',
            (f'Its health is {state.health:.2f}, so its locked {market_symbol(loan.collateral_coin)} is worth too little for what it owes. '
             f'Paying it off gets the lenders their coins back.{_tie_words(coins.get(loan.collateral_coin))}'),
            f'Locked coins worth what you pay plus a bonus of {loan.market.liquidation_bonus.normalize():f}%.',
            reverse('liquidate_loan', args=[loan.ticket_asset]), ('liquidate',), {}, urgency=1,
        ))
    for state in lending.list_markets(user):
        market = state.market
        if market.elsewhere or not state.is_ready or not market.is_open or state.use_percent < 85:
            continue
        found.append(Order(
            f'lend:{market.pk}:{day}', rules.LENDER, 'lend', f'Lend {market_symbol(market.coin)}: almost all of it is borrowed',
            f'{state.use_percent:.0f}% is lent out, so borrowers pay a high rate and lenders earn it.{_tie_words(coins.get(market.coin))}',
            f'About {state.savings_rate:.1f}% a year now, which changes as people borrow and pay back.',
            _link('deposit_funds', coin=market.coin), ('lend',), {}, urgency=5,
        ))
    return found


def _saver(user, day, coins):
    from Frontier.house import savings
    found = []
    now = timezone.now()
    for bond in savings.certificates_of(user):
        if bond.matures_at > now or bond.elsewhere:
            continue
        found.append(Order(
            f'cash:{bond.certificate_asset}:{day}', rules.SAVER, 'cash', f'Cash in your {market_symbol(bond.desk.coin)} certificate',
            'It is due. The coins and the interest wait for whoever holds the certificate.',
            f'{bond.payout.normalize():f} {market_symbol(bond.desk.coin)}, less the network fee.',
            reverse('redeem_bond', args=[bond.pk]), ('savings_redeem',), {}, urgency=1,
        ))
    best = []
    for state in savings.list_desks():
        desk = state.desk
        if desk.elsewhere or state.problem or not desk.is_open or state.interest_left <= 0 or not state.terms:
            continue
        top = max(state.terms, key=lambda term: Decimal(term['rate']))
        best.append((Decimal(top['rate']), desk, top))
    for rate, desk, top in sorted(best, key=lambda one: -one[0])[:3]:
        found.append(Order(
            f'save:{desk.pk}:{day}', rules.SAVER, 'save', f'Save {market_symbol(desk.coin)} at {rate.normalize():f}% a year',
            f'This desk has interest set aside for new savers, for {top["label"]}.{_tie_words(coins.get(desk.coin))}',
            'A fixed rate, paid at the end with your coins, to whoever holds the certificate then. Until then the coins are locked.',
            _link('rates_marketplace'), ('savings_buy',), {}, urgency=5,
        ))
    return found


def _appraiser(user, day, coins):
    from Frontier.house import prices
    source = prices.active_source(user)
    if source is None:
        return [Order(
            f'source:{day}', rules.APPRAISER, 'source', 'Become a price source',
            'Lending decides who can borrow by the prices that sources report. Each person can run one source.',
            'Nothing is paid for prices. What you get is a say in the prices that lending uses, and a rank.',
            _link('manage_oracle'), ('price_source',), {}, urgency=6,
        )]
    found = []
    live = prices.live_reports()
    now = timezone.now()
    for coin in prices.suggested_coins():
        mine = next((report for report in live.get(coin, ()) if report.source_id == source.pk), None)
        if mine and mine.expires_at - now > RENEW_WITHIN:
            continue
        found.append(Order(
            f'report:{coin}:{day}', rules.APPRAISER, 'report', f'Report the price of {market_symbol(coin)}',
            ('Your last price for it runs out soon.' if mine else 'You have no current price for it.') + _tie_words(coins.get(coin)),
            'Nothing is paid for prices. An honest price keeps lending safe for everybody who uses it.',
            _link('submit_price', coin=coin), ('price_report',), {}, urgency=4 if mine else 5,
        ))
    return found


def _shuffle_key(day, user, order):
    return sha256(f'{day}:{user.pk}:{order.id}'.encode()).hexdigest()


def board(user, vault, day):
    """The orders a player finds today: per desk with a clerk, the most urgent first, up to what its skill finds.

    vault: a rules.Vault. Returns (orders, problems), problems being sentences about parts that could not be looked at.
    """
    try:
        coins = ties()
    except Exception:  # A town or the Exchange being broken must not close the Quibery.
        coins = {}
    finders = {
        rules.TELLER: lambda: _teller(user, day, coins),
        rules.KEEPER: lambda: _keeper(user, day, coins),
        rules.LENDER: lambda: _lender(user, day, coins, vault.clerks.get(rules.LENDER)),
        rules.SAVER: lambda: _saver(user, day, coins),
        rules.APPRAISER: lambda: _appraiser(user, day, coins),
    }
    shown, problems = [], []
    for desk in rules.DESKS:
        clerk = vault.clerks.get(desk)
        if clerk is None:
            continue
        try:
            found = finders[desk]()
        except (ChainError, NodeUnavailable) as exc:
            problems.append(f'{rules.DESK_NAMES[desk]}: {exc}')
            continue
        # Orders already taken today stay on the board, so they can be finished.
        taken_ids = set(vault.taken)
        found.sort(key=lambda order: (order.id not in taken_ids, order.urgency, _shuffle_key(day, user, order)))
        shown += found[:rules.orders_per_desk(clerk)]
    return shown, problems
