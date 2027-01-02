"""Lending.

Everyone who lends a coin puts it in one shared pot, the market's vault, and gets receipt
coins for their part of it. Borrowers take coins from the pot, lock something worth more in
an address of its own, and get a one-of-a-kind loan ticket. Whoever holds the ticket can pay
the loan back and take the locked coins. Interest goes into the pot, so receipts grow in value.

What a loan is worth against its collateral is only checked at the moment someone acts. The
network does not know the prices, so this site refuses to sign anything outside the limits.
"""
from collections import namedtuple
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from django.conf import settings
from django.db.models import F, Q
from django.utils import timezone

from Listings.templatetags.market_tags import market_symbol
from Tome.rpc_client import get_current_network_mode
from User.templatetags.site_tags import amount as plain
from Wallet.models import WalletAddress
from Wallet.rpc import _resolve_burn_address

from Chain import elsewhere
from Chain import service_fees
from Chain.actions import perform, refresh_actions, undo_for
from Chain.chain import (
    EVR,
    AtomicTransaction,
    NodeUnavailable,
    ChainError,
    balance,
    call,
    coin_data,
    coin_units,
    new_vault,
    normalize_coin,
    outstanding,
    parse_amount,
    round_down,
    to_amount,
    to_sats,
    user_addresses,
    user_party,
    vault_party,
)
from Frontier.house.models import LendingMarket, Loan, LoanPayment
from . import risk
from Chain.issuer import holds, new_name, publish_metadata, require_issuer, treasury_party
from Chain.models import ChainAction

RECEIPT_SUPPLY = 1_000_000_000
YEAR_SECONDS = 365 * 24 * 60 * 60
ZERO = Decimal(0)
# A deposit may not lose more than a thousandth of its value to rounding.
FAIR_SHARE = Decimal('0.999')

Setting = namedtuple('Setting', 'name label help minimum maximum')
SETTINGS = (
    Setting('base_rate', 'Lowest yearly rate (%)', 'What borrowers pay when almost nothing is lent out.', 0, 100),
    Setting('optimal_use', 'Comfortable use (%)', 'Above this share lent out, the rate climbs quickly.', 1, 99),
    Setting('slope_low', 'Added up to comfortable use (%)', 'How much the rate rises until that point.', 0, 100),
    Setting('slope_high', 'Added above comfortable use (%)', 'How much more it rises when everything is lent out.', 0, 900),
    Setting('borrow_limit', 'Most a person can borrow (%)', 'Part of the value of what they lock up.', 1, 95),
    Setting('liquidation_limit', 'Unsafe above (%)', 'When a loan reaches this part of the locked value, others may pay it off.', 2, 98),
    Setting('liquidation_bonus', 'Reward for paying off an unsafe loan (%)', 'Paid from the locked coins.', 0, 50),
)


def money(amount, coin):
    return f'{plain(amount)} {market_symbol(coin)}'


def _price(coin, market=None):
    """What one coin is worth in EVR. Raises ChainError when nobody reported it lately.

    market: a market of another copy of the site counts with the prices there.
    """
    if market is not None and market.elsewhere:
        return elsewhere.price_at(market.elsewhere.site, coin)[0]
    from .prices import trusted_price
    return trusted_price(coin)


def _price_range(coin, market=None):
    """The lowest and highest price of the last 24 hours."""
    if market is not None and market.elsewhere:
        return elsewhere.price_at(market.elsewhere.site, coin)[1:]
    from .prices import price_range
    return price_range(coin)


def wait_minutes():
    """For how long a loan must be unsafe at every price before someone else may pay it off."""
    return max(0, int(getattr(settings, 'COUNTING_HOUSE_LIQUIDATION_WAIT_MINUTES', 0) or 0))


def _recent_range(coin, market=None):
    """The lowest and highest price over the wait before paying off a loan, and the price now.

    A market of another copy of the site: that copy checks its own wait when it is asked, so the price there now.
    """
    minutes = wait_minutes()
    if (market is not None and market.elsewhere) or not minutes:
        price = _price(coin, market)
        return price, price
    from .prices import price_range
    return price_range(coin, since=timezone.now() - timedelta(minutes=minutes))


def current_price(coin, market=None):
    """The price for showing, or None when there is none."""
    try:
        return _price(coin, market)
    except NodeUnavailable:
        raise
    except ChainError:
        return None


def _part_of(amount, part, whole, up=False):
    """amount * part / whole, exact in the smallest unit and rounded the way that is asked."""
    top, bottom = to_sats(amount) * to_sats(part), to_sats(whole)
    return to_amount(-(-top // bottom) if up else top // bottom)


# ---------- Reading a market ----------

@dataclass(frozen=True)
class MarketState:
    """A market as it is on the network now. use is a fraction, rates are yearly percentages."""

    market: LendingMarket
    is_ready: bool
    cash: Decimal = ZERO
    lent: Decimal = ZERO
    receipts_out: Decimal = ZERO
    user_receipts: Decimal = ZERO
    user_value: Decimal = ZERO
    # What all borrowers together pay per year, in coins, times 100.
    yearly: Decimal = ZERO

    @property
    def total(self):
        return self.cash + self.lent

    @property
    def share_price(self):
        return self.total / self.receipts_out if self.receipts_out else Decimal(1)

    @property
    def use(self):
        return self.lent / self.total if self.total else ZERO

    @property
    def use_percent(self):
        return self.use * 100

    @property
    def borrow_rate(self):
        return rate_at(self.market, self.use)

    @property
    def savings_rate(self):
        return self.yearly / self.total if self.total else ZERO


def rate_at(market, use):
    """The yearly rate in percent for a new loan. It climbs faster when little is left to lend."""
    use = min(use * 100, Decimal(100))
    if use <= market.optimal_use:
        return market.base_rate + use / market.optimal_use * market.slope_low
    excess = (use - market.optimal_use) / (100 - market.optimal_use)
    return market.base_rate + market.slope_low + excess * market.slope_high


def interest_due(loan, units, now):
    """Unpaid interest, rounded up to what the coin can express."""
    seconds = max(0, int((now - loan.interest_from).total_seconds()))
    top = to_sats(loan.principal) * int(loan.rate * 100) * seconds
    exact = loan.unpaid_interest + to_amount(-(-top // (10_000 * YEAR_SECONDS)))
    return exact.quantize(Decimal(1).scaleb(-units), rounding=ROUND_CEILING)


def market_state(market, user=None):
    if market.open_action.status != ChainAction.STATUS_CONFIRMED:
        return MarketState(market, is_ready=False)
    units, now = coin_units(market.coin), timezone.now()
    cash = balance(market.vault.address, market.coin)
    loans = elsewhere.loans(market) if market.elsewhere else list(market.loans.filter(status=Loan.STATUS_ACTIVE))
    lent = sum((loan.principal + interest_due(loan, units, now) for loan in loans), ZERO)
    yearly = sum((loan.principal * loan.rate for loan in loans), ZERO)
    receipts_out = outstanding(market.receipt_asset, market.vault.address)
    receipts = balance(user_addresses(user), market.receipt_asset) if user else ZERO
    value = _part_of(receipts, cash + lent, receipts_out) if receipts else ZERO
    return MarketState(market, True, cash, lent, receipts_out, receipts, value, yearly)


def list_markets(user=None):
    """Every market, also those on other copies of the site."""
    markets = LendingMarket.objects.here().select_related('vault', 'open_action')
    return [market_state(market, user) for market in [*markets, *elsewhere.markets()]]


def get_market(ref):
    """A market someone chose on a page."""
    if elsewhere.is_ref(ref):
        return elsewhere.market_of(elsewhere.find(elsewhere.SharedItem.MARKET, ref, 'This is not there any more, or its site has gone offline.'))
    market = LendingMarket.objects.here().select_related('vault', 'open_action').filter(
        pk=ref if str(ref).isdecimal() else None,
    ).first()
    if market is None:
        raise ChainError('Choose a coin.')
    return market


def get_loan(ref):
    """A loan someone chose on a page."""
    if elsewhere.is_ref(ref):
        item = elsewhere.find(elsewhere.SharedItem.LOAN, ref, 'This loan has ended, or its site has gone offline.')
        loan = next(iter(elsewhere.loans(pk=item.pk)), None)
    else:
        loan = Loan.objects.select_related('market__open_action').filter(
            pk=ref if str(ref).isdecimal() else None, market__network_mode=get_current_network_mode(),
        ).first()
    if loan is None:
        raise ChainError('Choose a loan.')
    return loan


def _require_settled(market):
    """Refuse while a transaction that counts in this market may or may not exist."""
    if market.elsewhere:
        return  # the other copy looks after this
    if market.open_action.status != ChainAction.STATUS_CONFIRMED:
        raise ChainError(f'Lending {market_symbol(market.coin)} starts after the next block, in about a minute.')
    sending = ChainAction.STATUS_SENDING
    unknown = Loan.objects.filter(market=market).filter(
        Q(open_action__status=sending) | Q(close_action__status=sending) | Q(payments__action__status=sending)
    )
    if unknown.exists():
        refresh_actions()
        if unknown.exists():
            raise ChainError('An earlier transaction here is still being checked. Try again in a few minutes.')


def _usable_state(market, user=None):
    """The state to price something on."""
    _require_settled(market)
    return market_state(market, user)


def _require_open(market):
    if not market.is_open:
        raise ChainError(f'{market_symbol(market.coin)} lending is closed. You can still pay back and take out coins.')


# ---------- Opening a market ----------

def read_settings(values):
    """Check the rates and limits of a new market."""
    settings = {}
    for setting in SETTINGS:
        try:
            number = Decimal(str(values.get(setting.name, '')).strip())
        except InvalidOperation as exc:
            raise ChainError(f'{setting.label} must be a number.') from exc
        if not number.is_finite() or not setting.minimum <= number <= setting.maximum:
            raise ChainError(f'{setting.label} must be from {setting.minimum} to {setting.maximum}.')
        if number != round(number, 2):
            raise ChainError(f'{setting.label} can have at most 2 decimal places.')
        settings[setting.name] = number
    if settings['borrow_limit'] >= settings['liquidation_limit']:
        raise ChainError('The most a person can borrow must be lower than the point where a loan is unsafe.')
    if settings['liquidation_limit'] * (100 + settings['liquidation_bonus']) > 10_000:
        raise ChainError('The reward is too high: the locked coins would not cover the loan and the reward.')
    return settings


def open_market(user, coin, values, *, fee_quote=None):
    """Start lending one coin. All receipt coins are made now and wait in the vault."""
    if not user.is_staff:
        raise ChainError('Only the people who run this site can start lending a coin.')
    issuer = require_issuer()
    service_fee = service_fees.quote(issuer).check(fee_quote)
    coin = normalize_coin(coin)
    settings = read_settings(values)
    if LendingMarket.objects.here().filter(coin=coin).exists():
        raise ChainError(f'{market_symbol(coin)} can already be lent here.')
    vault = new_vault()
    receipt = new_name(issuer, '/LEND_{}')
    symbol = market_symbol(coin)
    cid = publish_metadata(
        receipt, name=f'{symbol} lending receipt', type='Lending receipt', kind='sub',
        use='A part of a lending pot in the Counting House of Quib Frontier, worth its share of the coins and interest.',
        description=(
            f'A part of the shared {symbol} lending pot. Send it back to the pot to take out that part, '
            'with the interest that borrowers paid.'
        ),
        terms={
            'coin': coin, 'vault': vault.address, 'receipt_supply': str(RECEIPT_SUPPLY),
            **{f'{name}_percent': str(value) for name, value in settings.items()},
            'receipt_value': '(coins in the vault + loans + interest due) / receipts outside the vault',
            'interest': 'Simple interest per second, over a year of 365 days. A loan keeps the rate it started with.',
        },
    )
    build = AtomicTransaction(user_party(user))
    service_fee.add_to(build)
    build.issue_asset(
        'sub', receipt, vault.address,
        quantity=RECEIPT_SUPPLY, units=8, metadata_cid=cid, owner=treasury_party(issuer),
        # Never more: a receipt is worth its part of the pot, and new receipts would take that from everyone who holds one.
        reissuable=False,
    )

    def record(action):
        LendingMarket.objects.create(
            coin=coin, receipt_asset=receipt, vault=vault, metadata_cid=cid,
            opened_by=user, open_action=action, **settings,
        )
    return perform(user, 'lending_open', f'Started lending {symbol}', build, details=service_fee.details(), record=record)


@undo_for('lending_open')
def _undo_open(action):
    LendingMarket.objects.filter(open_action=action).delete()


# ---------- Lending coins ----------

def receipts_for(state, amount):
    """How many receipt coins a deposit gets."""
    if not state.receipts_out:
        if amount < 1:
            raise ChainError(f'The first deposit must be at least 1 {market_symbol(state.market.coin)}.')
        return amount
    receipts = _part_of(amount, state.receipts_out, state.total)
    if receipts * state.total < amount * state.receipts_out * FAIR_SHARE:
        raise ChainError('That is too little to be recorded fairly. Lend a larger amount.')
    return receipts


def quote_deposit(market, amount):
    """Returns the market's state, the amount and the receipt coins it gets now."""
    _require_open(market)
    amount = parse_amount(amount, market.coin)
    state = _usable_state(market)
    return state, amount, receipts_for(state, amount)


def deposit(user, market, amount, min_receipts=0):
    _state, amount, receipts = quote_deposit(market, amount)
    if receipts < min_receipts:
        raise ChainError('You would now get fewer receipt coins than you agreed to. Look at the new numbers.')
    if market.elsewhere:
        least = max(Decimal(min_receipts), to_amount(1))
        return elsewhere.ask(
            user, market.elsewhere, 'lend', {'amount': amount, 'least': least},
            summary=f'Lent {money(amount, market.coin)}', gives={market.coin: amount}, gets={market.receipt_asset: least},
        )
    payer, vault = user_party(user), vault_party(market.vault)
    build = AtomicTransaction(payer)
    build.move(payer, market.vault.address, market.coin, amount)
    build.move(vault, payer.change, market.receipt_asset, receipts)
    return perform(user, 'lend', f'Lent {money(amount, market.coin)}', build)


def withdraw(user, market, amount, *, everything=False):
    """Swap receipt coins back for the coins they stand for."""
    if not everything:
        amount = parse_amount(amount, market.coin)
    state = _usable_state(market, user)
    if not state.user_receipts:
        raise ChainError(f'You have no {market_symbol(market.coin)} receipt coins ready to use.')
    if everything:
        receipts, amount = state.user_receipts, round_down(state.user_value, market.coin)
        if not amount:
            raise ChainError(f'Your part is worth less than the smallest amount of {market_symbol(market.coin)}.')
    else:
        receipts = _part_of(amount, state.receipts_out, state.total, up=True)
        if receipts > state.user_receipts:
            raise ChainError(f'You can take out at most {money(round_down(state.user_value, market.coin), market.coin)}.')
    if amount > state.cash:
        raise ChainError(
            f'Only {money(state.cash, market.coin)} is in the pot right now, because the rest is lent out. '
            'Take out less, or wait until loans are paid back.'
        )
    if market.elsewhere:
        # What a receipt is worth moves a little until the other copy answers.
        return elsewhere.ask(
            user, market.elsewhere, 'lend_withdraw', {} if everything else {'amount': amount},
            summary=f'Took out {money(amount, market.coin)}',
            gives={market.receipt_asset: receipts if everything else min(state.user_receipts, receipts / FAIR_SHARE)},
            gets={market.coin: round_down(amount * FAIR_SHARE, market.coin) if everything else amount},
        )
    payer, vault = user_party(user), vault_party(market.vault)
    build = AtomicTransaction(payer)
    build.move(payer, market.vault.address, market.receipt_asset, receipts)
    build.move(vault, payer.change, market.coin, amount)
    return perform(user, 'lend_withdraw', f'Took out {money(amount, market.coin)}', build)


# ---------- Reading loans ----------

@dataclass(frozen=True)
class LoanState:
    """What a loan owes now. Values are in EVR, and None when a coin has no current price."""

    loan: Loan
    interest: Decimal
    debt_value: Decimal | None
    collateral_value: Decimal | None

    @property
    def debt(self):
        return self.loan.principal + self.interest

    @property
    def health(self):
        """Below 1 the loan is unsafe."""
        if self.debt_value is None or self.collateral_value is None:
            return None
        return self.collateral_value * self.loan.market.liquidation_limit / (self.debt_value * 100)

    @property
    def is_unsafe(self):
        return self.health is not None and self.health < 1


def loan_states(loans):
    """Work out several loans, asking once for each coin."""
    units, prices, now = {}, {}, timezone.now()

    def value(amount, coin, market):
        key = market.elsewhere and market.elsewhere.site, coin
        if key not in prices:
            prices[key] = current_price(coin, market)
        return None if prices[key] is None else amount * prices[key]

    states = []
    for loan in loans:
        coin = loan.market.coin
        if coin not in units:
            units[coin] = coin_units(coin)
        interest = interest_due(loan, units[coin], now)
        states.append(LoanState(
            loan, interest,
            value(loan.principal + interest, coin, loan.market),
            value(loan.collateral_amount, loan.collateral_coin, loan.market),
        ))
    return states


def active_loans():
    return Loan.objects.filter(
        status=Loan.STATUS_ACTIVE, market__network_mode=get_current_network_mode(),
    ).select_related(
        'market__vault', 'market__open_action', 'escrow', 'open_action',
    )


def held_loans(user):
    """Open loans whose ticket is in this person's wallet, whoever borrowed them."""
    tickets = {
        name
        for address in user_addresses(user)
        for name in call('listassetbalancesbyaddress', address) or {}
        if '#LOAN-' in name
    }
    if not tickets:
        return []
    return loan_states([*active_loans().filter(ticket_asset__in=tickets), *elsewhere.loans(key__in=tickets)])


def unsafe_loans():
    """Loans anyone may pay off, the most unsafe first."""
    loans = [
        *active_loans().filter(open_action__status=ChainAction.STATUS_CONFIRMED),
        *(loan for loan in elsewhere.loans() if loan.open_action.status == ChainAction.STATUS_CONFIRMED),
    ]
    return sorted((state for state in loan_states(loans) if state.is_unsafe), key=lambda state: state.health)


# ---------- Borrowing ----------

@dataclass(frozen=True)
class BorrowTerms:
    market: LendingMarket
    amount: Decimal
    collateral_coin: str
    collateral_amount: Decimal
    rate: Decimal
    # In EVR. The loan is unsafe once the collateral is worth less than unsafe_below.
    collateral_value: Decimal
    unsafe_below: Decimal
    # Admission limit only, never part of the settlement terms of the ticket.
    protected: bool = False
    borrow_limit: Decimal | None = None
    history_hours: int | None = None


def _require_no_more_of(coin):
    """A coin that somebody can make more of is no security: they could make a pile for a few EVR and borrow the whole pot with it.

    Coins whose administrator token lies with this site are fine.
    """
    if coin == EVR or not int(coin_data(coin).get('reissuable') or 0):
        return
    holders = [address for address, amount in (call('listaddressesbyasset', f'{coin}!') or {}).items() if amount]
    if not WalletAddress.objects.filter(address__in=holders, wallet__user__username='system', network_mode=get_current_network_mode()).exists():
        raise ChainError(f'{market_symbol(coin)} can\'t be locked up, because its creator can make more of it at any time. Use EVR or a coin with a fixed supply.')


def quote_borrow(market, amount, collateral_coin, collateral_amount):
    """Check a loan against the pot, the prices and the limit. Returns its BorrowTerms."""
    return _quote_borrow(market, amount, collateral_coin, collateral_amount)


def _quote_borrow(market, amount, collateral_coin, collateral_amount, *, check_settled=True):
    _require_open(market)
    amount = parse_amount(amount, market.coin, 'The amount to borrow')
    collateral_coin = normalize_coin(collateral_coin)
    if collateral_coin == market.coin:
        raise ChainError('Lock up a different coin from the one you borrow.')
    collateral_amount = parse_amount(collateral_amount, collateral_coin, 'The amount to lock up')
    coins = risk.risk_coins(market, collateral_coin)
    now = timezone.now()
    safeguards = {coin: risk.assess(coin, now=now) for coin in sorted(coins)}
    loan_risk, collateral_risk = safeguards.get(market.coin), safeguards.get(collateral_coin)
    loan_price, collateral_price = _price(market.coin, market), _price(collateral_coin, market)
    if not market.elsewhere:  # the other site checks that itself
        _require_no_more_of(collateral_coin)
    # Keep the original adverse bounds as a floor on safety as well as the new
    # confirmed TWAP guard. An older/unconfirmed reported price can only
    # restrict admission, never expand it past confirmed town-credit bounds.
    highest = _price_range(market.coin, market)[1]
    lowest = _price_range(collateral_coin, market)[0]
    if loan_risk:
        highest = max(highest, loan_risk.high)
    if collateral_risk:
        lowest = min(lowest, collateral_risk.low)
    value = collateral_amount * (lowest if coins else collateral_price)
    limit = min(market.borrow_limit, risk.ltv_percent()) if coins else market.borrow_limit
    if amount * highest * 100 > collateral_amount * lowest * limit:
        most = round_down(collateral_amount * lowest * limit / (highest * 100), market.coin)
        raise ChainError(
            f'With {money(collateral_amount, collateral_coin)} locked up you can borrow at most {money(most, market.coin)}.'
        )
    # The recording callback repeats admission before broadcast, but must
    # never refresh/resubmit other transactions from inside that DB transaction.
    state = _usable_state(market) if check_settled else market_state(market)
    if amount > state.cash:
        raise ChainError(f'Only {money(state.cash, market.coin)} is left to borrow right now.')
    if coins:
        risk.check_capacity(state, amount, collateral_amount, loan_risk, collateral_risk)
    rate = rate_at(market, (state.lent + amount) / state.total).quantize(Decimal('0.01'), rounding=ROUND_CEILING)
    return BorrowTerms(
        market, amount, collateral_coin, collateral_amount, rate,
        value, amount * loan_price * 100 / market.liquidation_limit, bool(coins), limit,
        min((each.history_hours for each in safeguards.values()), default=None),
    )


def borrow(user, market, amount, collateral_coin, collateral_amount, max_rate=None):
    """Lock collateral, receive the coins and a loan ticket, all in one transaction."""
    terms = quote_borrow(market, amount, collateral_coin, collateral_amount)
    if max_rate is not None and terms.rate > max_rate:
        raise ChainError(f'The yearly rate is now {terms.rate}%, more than you agreed to. Look at the new numbers.')
    if market.elsewhere:
        # The least a rate can be is not zero in a form, so a free loan still names a limit.
        most_rate = max(terms.rate if max_rate is None else max_rate, Decimal('0.01'))
        return elsewhere.ask(
            user, market.elsewhere, 'borrow',
            {'amount': terms.amount, 'coin': terms.collateral_coin, 'locked': terms.collateral_amount, 'most_rate': most_rate},
            summary=(
                f'Borrowed {money(terms.amount, market.coin)}, '
                f'with {money(terms.collateral_amount, terms.collateral_coin)} locked up'
            ),
            gives={terms.collateral_coin: terms.collateral_amount}, gets={market.coin: terms.amount}, ticket='#LOAN-',
        )
    issuer = require_issuer()
    payer, escrow = user_party(user), new_vault()
    ticket = new_name(issuer, '#LOAN-{}')
    start = timezone.now().replace(microsecond=0)
    borrowed = money(terms.amount, market.coin)
    locked = money(terms.collateral_amount, terms.collateral_coin)
    cid = publish_metadata(
        ticket, name=f'Loan ticket: {borrowed}', type='Loan ticket', kind='unique',
        use='A loan in the Counting House of Quib Frontier. Whoever holds it can pay the loan back and take the locked coins.',
        description=f'A loan of {borrowed} with {locked} locked up. Whoever holds this ticket can pay it back and take the locked coins.',
        terms={
            'loan_coin': market.coin, 'principal': f'{terms.amount:f}', 'yearly_rate_percent': str(terms.rate),
            'interest': 'Simple interest per second, over a year of 365 days, rounded up.',
            'collateral_coin': terms.collateral_coin, 'collateral_amount': f'{terms.collateral_amount:f}',
            'collateral_address': escrow.address, 'market_vault': market.vault.address,
            'receipt_asset': market.receipt_asset, 'started_at': start.isoformat(),
            'liquidation_limit_percent': str(market.liquidation_limit),
            'liquidation_bonus_percent': str(market.liquidation_bonus),
            'how_to_repay': (
                'The holder of this ticket sends the principal and interest to market_vault, and the ticket to the '
                "network's burn address. The collateral comes back in the same transaction."
            ),
            'liquidation': (
                'When the debt is worth more than liquidation_limit_percent of the collateral, anyone can pay it off for '
                'collateral of the same value plus liquidation_bonus_percent. The rest goes to the holder of this ticket.'
            ),
        },
    )
    build = AtomicTransaction(payer)
    build.move(payer, escrow.address, terms.collateral_coin, terms.collateral_amount)
    build.move(vault_party(market.vault), payer.change, market.coin, terms.amount)
    build.issue_asset('unique', ticket, payer.change, metadata_cid=cid, owner=treasury_party(issuer))

    def record(action):
        # A quote is not a reservation. Count exposure again under a lock,
        # including other markets using the same town coin, and repeat the
        # read-only price/depth checks immediately before saving and sending.
        coins = risk.risk_coins(market, terms.collateral_coin)
        if coins:
            risk.lock_town_coins(coins)
            current = LendingMarket.objects.select_for_update().select_related('vault', 'open_action').get(pk=market.pk)
            repeated = _quote_borrow(
                current, terms.amount, terms.collateral_coin, terms.collateral_amount, check_settled=False,
            )
            if repeated.rate > terms.rate:
                raise ChainError('The lending rate changed while this loan was being prepared. Check the new terms.')
        Loan.objects.create(
            market=market, borrower=user, ticket_asset=ticket, escrow=escrow,
            collateral_coin=terms.collateral_coin, collateral_amount=terms.collateral_amount,
            principal=terms.amount, interest_from=start, rate=terms.rate, metadata_cid=cid, open_action=action,
        )
    return perform(user, 'borrow', f'Borrowed {borrowed}, with {locked} locked up', build, record=record)


@undo_for('borrow')
def _undo_borrow(action):
    Loan.objects.filter(open_action=action).update(status=Loan.STATUS_FAILED)


# ---------- Paying back ----------

def _change_loan(loan, **changes):
    """Save changes, unless someone else changed the loan since it was read."""
    changed = Loan.objects.filter(
        pk=loan.pk, status=Loan.STATUS_ACTIVE, principal=loan.principal,
        unpaid_interest=loan.unpaid_interest, interest_from=loan.interest_from,
    ).update(**changes)
    if not changed:
        raise ChainError('This loan just changed. Look at it again and retry.')


def _open_loan(loan):
    """The loan as it is now, or a refusal when it has ended."""
    if loan.elsewhere:
        if loan.open_action.status != ChainAction.STATUS_CONFIRMED:
            raise ChainError('This loan is waiting for the next block. Try again in about a minute.')
        return loan
    _require_settled(loan.market)
    current = active_loans().filter(pk=loan.pk).first()
    if current is None:
        raise ChainError('This loan has already ended.')
    if current.open_action.status != ChainAction.STATUS_CONFIRMED:
        raise ChainError('This loan is waiting for the next block. Try again in about a minute.')
    return current


def repay(user, loan, amount=None, *, everything=False):
    """Pay interest first, then the loan itself. The person must hold the ticket.

    Every repayment also spends the ticket and the locked coins, even when they only go
    back to where they were. So the network accepts just one of two repayments, or of a
    repayment and a sale, that were worked out from the same debt.
    """
    loan = _open_loan(loan)
    market = loan.market
    if not everything:
        amount = parse_amount(amount, market.coin)
    if not holds(user_addresses(user), loan.ticket_asset):
        raise ChainError(
            'Your wallet does not have this loan ticket ready to use. If it just arrived, wait for the next block.'
        )
    # Whole seconds, so that no part of a second is lost between two repayments.
    now = timezone.now().replace(microsecond=0)
    interest = interest_due(loan, coin_units(market.coin), now)
    debt = loan.principal + interest
    is_full = everything or amount >= debt
    amount = debt if is_full else amount
    interest_paid = min(amount, interest)
    principal_paid = amount - interest_paid
    summary = f'Paid back {money(amount, market.coin)}'
    if is_full:
        summary += f' and got {money(loan.collateral_amount, loan.collateral_coin)} back'
    if loan.elsewhere:
        # Interest grows until the other copy works it out.
        later = loan.principal + interest_due(loan, coin_units(market.coin), now + elsewhere.INTEREST_AHEAD)
        gives, gets = {market.coin: later if is_full else amount}, {}
        # Part of a loan shows the ticket, which has to come back.
        gives[loan.ticket_asset] = Decimal(1)
        gets |= {loan.collateral_coin: loan.collateral_amount} if is_full else {loan.ticket_asset: Decimal(1)}
        return elsewhere.ask(
            user, loan.elsewhere, 'repay', {} if is_full else {'amount': amount}, summary=summary, gives=gives, gets=gets,
        )

    payer, escrow = user_party(user), vault_party(loan.escrow)
    build = AtomicTransaction(payer)
    build.move(payer, market.vault.address, market.coin, amount)
    if is_full:
        build.move(escrow, payer.change, loan.collateral_coin, loan.collateral_amount)
        build.move(payer, _resolve_burn_address('global_burn_address'), loan.ticket_asset, 1)
    else:
        build.move(escrow, loan.escrow.address, loan.collateral_coin, loan.collateral_amount)
        build.move(payer, payer.change, loan.ticket_asset, 1)

    def record(action):
        LoanPayment.objects.create(
            loan=loan, action=action, interest_paid=interest_paid, principal_paid=principal_paid,
            previous_unpaid_interest=loan.unpaid_interest, previous_interest_from=loan.interest_from,
        )
        closing = {'status': Loan.STATUS_REPAID, 'close_action': action} if is_full else {}
        _change_loan(
            loan, principal=loan.principal - principal_paid,
            unpaid_interest=interest - interest_paid, interest_from=now, **closing,
        )
    return perform(user, 'repay', summary, build, record=record)


@undo_for('repay')
def _undo_repay(action):
    """Take one repayment out of the loan's history, also when a later one built on it."""
    payment = LoanPayment.objects.select_related('loan').get(action=action)
    loan = payment.loan
    before = {'unpaid_interest': payment.previous_unpaid_interest, 'interest_from': payment.previous_interest_from}
    later = loan.payments.filter(pk__gt=payment.pk).order_by('pk').first()
    if later:
        later.previous_unpaid_interest = payment.previous_unpaid_interest
        later.previous_interest_from = payment.previous_interest_from
        later.save(update_fields=('previous_unpaid_interest', 'previous_interest_from'))
        before = {}
    Loan.objects.filter(pk=loan.pk).update(principal=F('principal') + payment.principal_paid, **before)
    _reopen(action)
    payment.delete()


def _reopen(action):
    Loan.objects.filter(close_action=action).update(status=Loan.STATUS_ACTIVE, close_action=None, shortfall=0)


# ---------- Paying off an unsafe loan ----------

@dataclass(frozen=True)
class LiquidationTerms:
    """debt: what the loan owes. pay: what the buyer pays into the pot, less than debt when the locked coins no
    longer cover it. shortfall: what the lenders lose then."""

    loan: Loan
    debt: Decimal
    pay: Decimal
    pay_value: Decimal
    receive: Decimal
    receive_value: Decimal
    rest: Decimal

    @property
    def shortfall(self):
        return self.debt - self.pay


def _round_up(amount, coin):
    return amount.quantize(Decimal(1).scaleb(-coin_units(coin)), rounding=ROUND_CEILING)


def quote_liquidation(loan):
    """What someone pays and gets for an unsafe loan. Refuses while it is safe.

    Every price of the wait before counts in the borrower's favour: the debt at the lowest price of the borrowed
    coin, the locked coins at the highest price of theirs. So a loan is only sold once it has been unsafe at every
    price for that long, and never for less than it was worth at the best of them.

    When the locked coins are worth less than the debt and the reward, the buyer gets all of them and pays only
    what they are worth without the reward. The rest of the debt is lost to the lenders, as a shortfall. Otherwise
    nobody would pay such a loan off, it would keep counting in the pot at its full value, and the last lenders to
    take out their coins would bear all of the loss.
    """
    loan = _open_loan(loan)
    market = loan.market
    # Raises without a price now.
    _price(market.coin, market), _price(loan.collateral_coin, market)
    current = loan_states([loan])[0]
    loan_price = _recent_range(market.coin, market)[0]
    collateral_price = _recent_range(loan.collateral_coin, market)[1]
    debt, collateral = current.debt, loan.collateral_amount
    if collateral * collateral_price * market.liquidation_limit >= debt * loan_price * 100:
        if current.is_unsafe:
            raise ChainError(
                f'This loan is unsafe at the newest price, but not at every price of the last {wait_minutes()} '
                'minutes. It can be paid off once it stays unsafe that long, so that one wrong price report '
                "can't take the borrower's locked coins."
            )
        raise ChainError('This loan is safe again, so its locked coins are not for sale.')
    wanted = debt * loan_price * (100 + market.liquidation_bonus) / (collateral_price * 100)
    if wanted <= collateral:
        receive, pay = round_down(wanted, loan.collateral_coin), debt
    else:
        receive = collateral
        worth = collateral * collateral_price * 100 / (loan_price * (100 + market.liquidation_bonus))
        pay = min(debt, _round_up(worth, market.coin))
    if not receive or not pay:
        raise ChainError('This loan is too small to pay off for a reward.')
    return LiquidationTerms(
        loan, debt, pay, pay * loan_price,
        receive, receive * collateral_price, collateral - receive,
    )


def _rest_address(loan):
    """Where the borrower's side of a sale goes: to the ticket, or to the borrower if it is lost."""
    holders = call('listaddressesbyasset', loan.ticket_asset) or {}
    lost = _resolve_burn_address('global_burn_address')
    for address in holders:
        # A ticket for sale on this site waits at one of the site's own addresses.
        is_site = WalletAddress.objects.filter(address=address, wallet=loan.escrow.wallet).exists()
        if address != lost and not is_site:
            return address
    return user_party(loan.borrower).change


def liquidate(user, loan, min_receive=0):
    """Pay off someone's unsafe loan for collateral of the same value plus a reward."""
    terms = quote_liquidation(loan)
    loan, market = terms.loan, terms.loan.market
    if terms.receive < min_receive:
        raise ChainError('You would now get less than you agreed to. Look at the new numbers.')
    summary = f'Paid off a loan of {money(terms.debt, market.coin)} for {money(terms.receive, loan.collateral_coin)}'
    if terms.shortfall:
        summary = (
            f'Paid {money(terms.pay, market.coin)} for {money(terms.receive, loan.collateral_coin)}, all that was locked '
            f'up for a loan of {money(terms.debt, market.coin)}'
        )
    if loan.elsewhere:
        later = loan.principal + interest_due(loan, coin_units(market.coin), timezone.now() + elsewhere.INTEREST_AHEAD)
        least = max(Decimal(min_receive), Decimal(1).scaleb(-coin_units(loan.collateral_coin)))
        return elsewhere.ask(
            user, loan.elsewhere, 'liquidate', {'least': least},
            summary=summary, gives={market.coin: later}, gets={loan.collateral_coin: least},
        )
    payer, escrow = user_party(user), vault_party(loan.escrow)
    build = AtomicTransaction(payer)
    build.move(payer, market.vault.address, market.coin, terms.pay)
    build.move(escrow, payer.change, loan.collateral_coin, terms.receive)
    if terms.rest:
        build.move(escrow, _rest_address(loan), loan.collateral_coin, terms.rest)

    def record(action):
        _change_loan(loan, status=Loan.STATUS_LIQUIDATED, close_action=action, shortfall=terms.shortfall)
    return perform(user, 'liquidate', summary, build, record=record)


@undo_for('liquidate')
def _undo_liquidate(action):
    _reopen(action)
