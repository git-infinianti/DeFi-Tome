"""Token pools: two coins at one address, priced by how much of each is there.

A pool is a vault plus a share coin. Swapping puts one coin in and takes the other out,
so that the two amounts multiplied never get smaller. The fee stays in the vault, which
makes every share worth a little more. Shares are ordinary Evrmore assets: whoever holds
one owns that part of both coins.

Every change to a pool spends all of both coins in the vault (or the shares there, while it
is empty). Two transactions worked out from the same amounts can then never both happen.
"""
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal, InvalidOperation, localcontext

from django.db import IntegrityError, transaction

from Chain import elsewhere
from Chain import service_fees
from Chain.actions import perform, undo_for
from Chain.chain import (
    DUST,
    EVR,
    AtomicTransaction,
    ChainError,
    balance,
    coin_units,
    confirmations,
    normalize_coin,
    outstanding,
    to_amount,
    to_sats,
    user_addresses,
    user_party,
    vault_party,
)
from Frontier.house.models import PoolEntry, TokenPool
from Chain.issuer import new_name, new_vault, publish_metadata, require_issuer, treasury_party
from Chain.models import ChainAction, OutsideEntry

SHARE_SUPPLY = 10_000_000
FIRST_SHARES = Decimal(100)
MIN_FEE, MAX_FEE, DEFAULT_FEE = Decimal('0.05'), Decimal('5'), Decimal('0.30')
# How far the outcome may move between looking at the numbers and confirming.
SLIPPAGE_PERCENT = 1
# Fees are kept in hundredths of a percent.
WHOLE_FEE = 10_000
VALUE_PLACES = Decimal(1).scaleb(-18)
MOVED = 'The pool changed since you looked, and you would now get less than you agreed to. Check the new numbers.'


# ---------- Reading a pool ----------

@dataclass(frozen=True)
class PoolState:
    """What a pool holds right now, according to the network."""

    pool: TokenPool
    reserve_a: Decimal = Decimal(0)
    reserve_b: Decimal = Decimal(0)
    shares_out: Decimal = Decimal(0)
    is_ready: bool = False
    units_a: int = 8
    units_b: int = 8
    user_shares: Decimal = Decimal(0)

    @property
    def has_coins(self):
        """Whether anyone can swap here."""
        return self.shares_out > 0 and self.reserve_a > 0 and self.reserve_b > 0

    @property
    def price(self):
        """coin_a per coin_b."""
        return self.reserve_a / self.reserve_b if self.has_coins else None

    @property
    def price_b(self):
        """coin_b per coin_a."""
        return self.reserve_b / self.reserve_a if self.has_coins else None

    @property
    def depth_a(self):
        """Largest approximate input keeping the curve impact at or below 2%."""
        return size_for_impact(self.reserve_a, self.units_a, self.pool.fee_percent) if self.has_coins else None

    @property
    def depth_b(self):
        return size_for_impact(self.reserve_b, self.units_b, self.pool.fee_percent) if self.has_coins else None

    @property
    def share_value(self):
        return share_value(self.reserve_a, self.reserve_b, self.shares_out) if self.has_coins else None

    @property
    def user_percent(self):
        if not self.shares_out:
            return Decimal(0)
        return (self.user_shares / self.shares_out * 100).quantize(Decimal('0.01'))

    @property
    def user_a(self):
        return part_of(self.reserve_a, self.user_shares, self.shares_out, self.units_a)

    @property
    def user_b(self):
        return part_of(self.reserve_b, self.user_shares, self.shares_out, self.units_b)


def load_state(pool, user=None):
    """Read a pool from the network. A pool still being issued is empty and not ready."""
    if pool.open_action.status != ChainAction.STATUS_CONFIRMED and not confirmations(pool.open_action.txid):
        return PoolState(pool)
    return PoolState(
        pool=pool,
        reserve_a=balance(pool.vault.address, pool.coin_a),
        reserve_b=balance(pool.vault.address, pool.coin_b),
        shares_out=outstanding(pool.share_asset, pool.vault.address),
        is_ready=True,
        units_a=coin_units(pool.coin_a),
        units_b=coin_units(pool.coin_b),
        user_shares=balance(user_addresses(user), pool.share_asset) if user else Decimal(0),
    )


def _pools():
    return TokenPool.objects.here().select_related('vault', 'open_action')


def list_pools(user=None):
    """Every pool with its live amounts, also those on other copies of the site. With user, also how many shares they hold."""
    return [load_state(pool, user) for pool in [*_pools(), *elsewhere.pools()]]


def get_pool(pool_id):
    """A pool someone chose on a page."""
    if elsewhere.is_ref(pool_id):
        return elsewhere.pool_of(elsewhere.find(elsewhere.SharedItem.POOL, pool_id, 'This pool is not there any more, or its site has gone offline.'))
    try:
        return _pools().get(pk=int(pool_id))
    except (TypeError, ValueError, TokenPool.DoesNotExist) as exc:
        raise ChainError('Choose a pool first.') from exc


def pool_price(coin):
    """EVR for one of a coin, from its EVR pool. None when there is no such pool with coins in it."""
    if coin == EVR:
        return Decimal(1)
    pool = _pools().filter(coin_a=EVR, coin_b=coin).first()
    return load_state(pool).price if pool else None


def _usable_state(pool, user=None):
    state = load_state(pool, user)
    if not state.is_ready:
        raise ChainError('This pool is still being opened. Try again after the next block, in about a minute.')
    return state


def _swappable_state(pool, user=None):
    state = _usable_state(pool, user)
    if not state.has_coins:
        raise ChainError('This pool is empty. Someone has to put coins in first.')
    return state


# ---------- The arithmetic, in whole satoshis ----------

def _step(units):
    """The smallest amount of a coin with this many decimal places."""
    return 10 ** (8 - units)


def _floor(sats, units):
    return sats - sats % _step(units)


def _ceil(sats, units):
    return -(-sats // _step(units)) * _step(units)


def size_for_impact(reserve, units, fee_percent, percent=2):
    """Scale an indicative trade size with funded reserves; never a trading limit.

    The constant-product quote measures impact as net input / (reserve + net
    input). Solve for gross input, rounding down to a whole asset unit. Fees,
    transfer tolls, output rounding and quote slippage are separate.
    """
    if reserve <= 0 or not 0 < percent < 100:
        return Decimal(0)
    fee_rate = int(fee_percent * 100)
    sats = to_sats(reserve) * percent * WHOLE_FEE // ((100 - percent) * (WHOLE_FEE - fee_rate))
    return to_amount(_floor(sats, units))


def part_of(reserve, shares, shares_out, units):
    """What some shares are worth in one coin, rounded down to what can be sent."""
    if not shares_out:
        return Decimal(0)
    return to_amount(_floor(to_sats(reserve) * to_sats(shares) // to_sats(shares_out), units))


def share_value(reserve_a, reserve_b, shares_out):
    """Grows only through fees: a swap without a fee keeps reserve_a * reserve_b the same."""
    with localcontext(prec=60):
        value = (reserve_a * reserve_b).sqrt() / shares_out
        return value.quantize(VALUE_PLACES, rounding=ROUND_DOWN)


def _at_least(amount, units):
    """The least to accept for an amount that was shown."""
    sats = _floor(to_sats(amount) * (100 - SLIPPAGE_PERCENT) // 100, units)
    return to_amount(max(sats, _step(units)))


def _at_most(amount, units, limit=None):
    """The most to pay for an amount that was shown, never more than the person entered."""
    most = to_amount(_ceil(-(-to_sats(amount) * (100 + SLIPPAGE_PERCENT) // 100), units))
    return most if limit is None else min(most, limit)


def _check_left(coin, left):
    """EVR left in the vault must be none or enough for the network to accept. Only giving back every share takes all of it."""
    if coin == EVR and 0 < to_sats(left) < DUST:
        raise ChainError(
            f'This would leave too little EVR in the pool (under {to_amount(DUST).normalize():f} EVR), which the network '
            'does not accept. Use a smaller amount.'
        )


def _check_payout(coin, amount):
    """Evrmore cannot send nothing, and does not pass on less than 546 satoshis of EVR."""
    if amount <= 0 or (coin == EVR and to_sats(amount) < DUST):
        raise ChainError(f'This is too small: it comes to less {coin} than can be sent. Use a larger amount.')


# ---------- Working out what would happen ----------

@dataclass(frozen=True)
class SwapQuote:
    coin_in: str
    amount: Decimal
    coin_out: str
    receive: Decimal
    min_receive: Decimal
    fee: Decimal
    # In percent: how much less this pays than the price before the swap, apart from the fee.
    impact: Decimal


def quote_swap(state, coin_in, amount):
    pool = state.pool
    if coin_in == pool.coin_a:
        coin_out, reserve_in, reserve_out, units = pool.coin_b, state.reserve_a, state.reserve_b, state.units_b
    elif coin_in == pool.coin_b:
        coin_out, reserve_in, reserve_out, units = pool.coin_a, state.reserve_b, state.reserve_a, state.units_a
    else:
        raise ChainError('Choose one of the two coins in this pool.')
    fee_rate = int(pool.fee_percent * 100)
    # Both sides are multiplied by WHOLE_FEE to stay in whole numbers.
    kept = to_sats(amount) * (WHOLE_FEE - fee_rate)
    size = to_sats(reserve_in) * WHOLE_FEE + kept
    receive = to_amount(_floor(to_sats(reserve_out) * kept // size, units))
    _check_payout(coin_out, receive)
    _check_left(coin_out, reserve_out - receive)
    return SwapQuote(
        coin_in=coin_in, amount=amount, coin_out=coin_out, receive=receive,
        min_receive=_at_least(receive, units),
        fee=to_amount(-(-to_sats(amount) * fee_rate // WHOLE_FEE)),
        impact=(Decimal(kept) / size * 100).quantize(Decimal('0.01'), rounding=ROUND_CEILING),
    )


@dataclass(frozen=True)
class DepositQuote:
    amount_a: Decimal
    amount_b: Decimal
    shares: Decimal
    max_a: Decimal
    max_b: Decimal
    min_shares: Decimal
    is_first: bool


def quote_deposit(state, amount_a=None, amount_b=None):
    """What goes in and how many shares come back.

    amount_a, amount_b: the most the person wants to put in. After the first deposit one of
    them is enough, because both coins go in at the pool's current ratio.
    """
    pool = state.pool
    if not state.shares_out:
        if amount_a is None or amount_b is None:
            raise ChainError('The first deposit sets the price, so enter an amount for both coins.')
        for coin, amount in ((pool.coin_a, amount_a), (pool.coin_b, amount_b)):
            _check_payout(coin, amount)
        return DepositQuote(amount_a, amount_b, FIRST_SHARES, amount_a, amount_b, FIRST_SHARES, True)
    if amount_a is None and amount_b is None:
        raise ChainError('Enter how much of one of the coins you want to put in.')

    out = to_sats(state.shares_out)
    limits = [None if amount is None else to_sats(amount) for amount in (amount_a, amount_b)]
    reserves = [to_sats(state.reserve_a), to_sats(state.reserve_b)]
    units = [state.units_a, state.units_b]
    # The coin that comes in the coarsest steps, for this pool, is rounded down. The other
    # one then follows it closely, instead of someone paying a whole coin for a tenth of one.
    rough = 0 if _step(units[0]) * reserves[1] >= _step(units[1]) * reserves[0] else 1
    fine = 1 - rough
    options = [
        limit * reserves[rough] // reserves[index]
        for index, limit in enumerate(limits) if limit is not None
    ]
    amounts = [0, 0]
    amounts[rough] = _floor(min(options), units[rough])
    shares = amounts[rough] * out // reserves[rough]
    # What the shares, once rounded down, no longer stand for stays with the person.
    amounts[rough] = min(amounts[rough], _ceil(-(-shares * reserves[rough] // out), units[rough]))
    amounts[fine] = _ceil(shares * reserves[fine] // out + bool(shares * reserves[fine] % out), units[fine])
    names = (pool.coin_a, pool.coin_b)
    if not shares:
        least = f'{to_amount(_step(units[rough])).normalize():f} {names[rough]}'
        raise ChainError(f'This is too small. The smallest deposit here needs at least {least}.')
    paid_a, paid_b = (to_amount(sats) for sats in amounts)
    return DepositQuote(
        amount_a=paid_a, amount_b=paid_b, shares=to_amount(shares),
        max_a=_at_most(paid_a, state.units_a, amount_a), max_b=_at_most(paid_b, state.units_b, amount_b),
        min_shares=_at_least(to_amount(shares), 8), is_first=False,
    )


@dataclass(frozen=True)
class RemoveQuote:
    shares: Decimal
    amount_a: Decimal
    amount_b: Decimal
    min_a: Decimal
    min_b: Decimal


def quote_remove(state, shares):
    """What some shares pay out. Giving back every share empties the pool."""
    if shares > state.shares_out:
        raise ChainError('This pool does not have that many shares.')
    amount_a = part_of(state.reserve_a, shares, state.shares_out, state.units_a)
    amount_b = part_of(state.reserve_b, shares, state.shares_out, state.units_b)
    _check_payout(state.pool.coin_a, amount_a)
    _check_payout(state.pool.coin_b, amount_b)
    _check_left(state.pool.coin_a, state.reserve_a - amount_a)
    _check_left(state.pool.coin_b, state.reserve_b - amount_b)
    return RemoveQuote(
        shares, amount_a, amount_b,
        _at_least(amount_a, state.units_a), _at_least(amount_b, state.units_b),
    )


# ---------- Fees earned ----------

@dataclass(frozen=True)
class Fees:
    """What a holder's shares gained since they put coins in, and what claiming it pays."""

    state: PoolState
    shares: Decimal
    earned_a: Decimal
    earned_b: Decimal
    # None while it is too little to send.
    quote: RemoveQuote | None


def fees_for(user, state):
    """The fees a holder can claim. Counting starts now for someone who was given shares."""
    current = state.share_value
    if state.pool.elsewhere:
        entry, _created = OutsideEntry.objects.get_or_create(
            user=user, share_asset=state.pool.share_asset, defaults={'share_value': current},
        )
    else:
        entry, _created = PoolEntry.objects.get_or_create(
            pool=state.pool, user=user, defaults={'share_value': current},
        )
    with localcontext(prec=60):
        gained = max(Decimal(0), 1 - entry.share_value / current)
        shares = to_amount(to_sats(state.user_shares * gained))
    try:
        quote = quote_remove(state, shares)
    except ChainError:
        quote = None
    return Fees(
        state=state, shares=shares, quote=quote,
        earned_a=part_of(state.reserve_a, shares, state.shares_out, 8),
        earned_b=part_of(state.reserve_b, shares, state.shares_out, 8),
    )


def list_fees(user):
    return [fees_for(user, state) for state in list_pools(user) if state.has_coins and state.user_shares]


def _set_entry(action, pool, value):
    """Remember what this person's shares are worth now, and what was remembered before."""
    entry = PoolEntry.objects.filter(pool=pool, user=action.user)
    before = entry.values_list('share_value', flat=True).first()
    action.details = {**action.details, 'pool': pool.pk, 'entry': None if before is None else str(before)}
    action.save(update_fields=['details'])
    if value is None:
        entry.delete()
    else:
        PoolEntry.objects.update_or_create(pool=pool, user=action.user, defaults={'share_value': value})


ENTRY_KINDS = ('pool_deposit', 'pool_remove', 'pool_claim')


@undo_for('pool_deposit')
@undo_for('pool_remove')
@undo_for('pool_claim')
def _undo_entry(action):
    if 'entry' not in action.details:
        return
    pool_id, before = action.details['pool'], action.details['entry']
    # A later action started from what this one left behind. That one now starts from before.
    later = ChainAction.objects.filter(
        user=action.user, kind__in=ENTRY_KINDS, id__gt=action.pk, details__pool=pool_id,
    ).exclude(status=ChainAction.STATUS_FAILED).order_by('id').first()
    if later:
        later.details['entry'] = before
        later.save(update_fields=['details'])
    elif before is None:
        PoolEntry.objects.filter(pool_id=pool_id, user=action.user).delete()
    else:
        PoolEntry.objects.update_or_create(
            pool_id=pool_id, user=action.user, defaults={'share_value': Decimal(before)},
        )


# ---------- Changing a pool ----------

class PoolTransaction(AtomicTransaction):
    """A transaction worked out from one state of a pool, which only fits that state."""

    def __init__(self, payer, state):
        super().__init__(payer)
        self.state = state
        self.vault = vault_party(state.pool.vault)

    def hold(self, coin, reserve, units):
        """Spend all of a coin in the vault even though none has to leave it."""
        if reserve:
            self.move(self.vault, self.vault.change, coin, to_amount(_step(units)))

    def build(self):
        built = super().build()
        # Someone may have changed the pool after it was read and before its coins were picked.
        # After this check, that would spend the same coins and the network refuses it.
        now = load_state(self.state.pool)
        if (now.reserve_a, now.reserve_b, now.shares_out) != (
            self.state.reserve_a, self.state.reserve_b, self.state.shares_out,
        ):
            raise ChainError('Someone else was just ahead of you, so the numbers changed. Look again and retry.')
        return built


def _text(amount, coin):
    return f'{amount.normalize():f} {coin}'


def read_fee(value):
    """A pool fee someone typed, in percent."""
    try:
        fee = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ChainError('The fee must be a number.') from exc
    if not fee.is_finite() or not MIN_FEE <= fee <= MAX_FEE or fee != fee.quantize(Decimal('0.01')):
        raise ChainError(f'The fee must be from {MIN_FEE} to {MAX_FEE} percent, with at most 2 decimal places.')
    return fee.quantize(Decimal('0.01'))


def order_pair(first, second):
    """EVR always comes first, so that there is one pool per pair."""
    if first == second:
        raise ChainError('A pool needs two different coins.')
    return tuple(sorted((first, second), key=lambda coin: (coin != EVR, coin)))


def open_pool(user, first, second, fee_percent=DEFAULT_FEE, *, fee_quote=None):
    """Issue the shares of a new, empty pool into a vault of its own. Returns the TokenPool."""
    fee = read_fee(fee_percent)
    issuer = require_issuer()
    service_fee = service_fees.quote(issuer).check(fee_quote)
    coin_a, coin_b = order_pair(normalize_coin(first), normalize_coin(second))
    if TokenPool.objects.here().filter(coin_a=coin_a, coin_b=coin_b).exists():
        raise ChainError(f'There already is a pool for {coin_a} and {coin_b}.')
    payer = user_party(user)
    asset, vault = new_name(issuer, '/POOL_{}'), new_vault()
    cid = publish_metadata(
        asset, name=f'{coin_a} and {coin_b} pool share', type='Tokens', kind='sub',
        use='A share of a savings pool in the Counting House of Quib Frontier. Swaps there pay a fee that belongs to the shares.',
        description=(
            f'A share of the {coin_a} and {coin_b} kept at {vault.address}. Everyone who swaps there pays '
            f'{fee} percent, which stays in the pool and belongs to the shares.'
        ),
        terms={
            'agreement': 'token pool', 'coins': [coin_a, coin_b], 'fee_percent': str(fee),
            'vault': vault.address, 'supply': str(SHARE_SUPPLY),
            'share_value': (
                'Shares in circulation are the supply minus the shares at the vault. Each one is worth an equal part '
                'of both coins at the vault, and is exchanged for that part when it is given back.'
            ),
            'swap_price': 'received = reserve_out * paid * (1 - fee) / (reserve_in + paid * (1 - fee))',
        },
    )
    build = AtomicTransaction(payer)
    service_fee.add_to(build)
    build.issue_asset(
        'sub', asset, vault.address, quantity=SHARE_SUPPLY, units=8, metadata_cid=cid, owner=treasury_party(issuer),
        # Never more: a share is worth its part of the pool, and new shares would take that from everyone who holds one.
        reissuable=False,
    )
    opened = []

    def record(action):
        try:
            with transaction.atomic():
                opened.append(TokenPool.objects.create(
                    coin_a=coin_a, coin_b=coin_b, fee_percent=fee, share_asset=asset, vault=vault,
                    metadata_cid=cid, opened_by=user, open_action=action,
                ))
        except IntegrityError as exc:
            raise ChainError(f'There already is a pool for {coin_a} and {coin_b}.') from exc
    perform(user, 'pool_open', f'Opened a pool for {coin_a} and {coin_b}', build, details=service_fee.details(), record=record)
    return opened[0]


@undo_for('pool_open')
def _undo_open_pool(action):
    TokenPool.objects.filter(open_action=action).delete()


def swap(user, pool, coin_in, amount, min_receive):
    """Swap amount of coin_in for the pool's other coin, if that still pays min_receive."""
    state = _swappable_state(pool)
    quote = quote_swap(state, coin_in, amount)
    if quote.receive < min_receive:
        raise ChainError(MOVED)
    summary = f'Swapped {_text(amount, coin_in)} for {_text(quote.receive, quote.coin_out)}'
    if pool.elsewhere:
        return elsewhere.ask(
            user, pool.elsewhere, 'swap', {'coin': coin_in, 'amount': amount, 'least': min_receive},
            summary=summary, gives={coin_in: amount}, gets={quote.coin_out: min_receive},
        )
    person = user_party(user)
    build = PoolTransaction(person, state)
    build.move(person, pool.vault.address, coin_in, amount)
    build.move(build.vault, person.change, quote.coin_out, quote.receive)
    if coin_in == pool.coin_a:
        build.hold(coin_in, state.reserve_a, state.units_a)
    else:
        build.hold(coin_in, state.reserve_b, state.units_b)
    return perform(user, 'pool_swap', summary, build, details={'pool': pool.pk})


def deposit(user, pool, amount_a, amount_b, min_shares):
    """Put both coins in, at most amount_a and amount_b, for at least min_shares."""
    state = _usable_state(pool, user)
    quote = quote_deposit(state, amount_a, amount_b)
    if quote.shares < min_shares:
        raise ChainError(MOVED)
    held = state.user_shares
    current = share_value(
        state.reserve_a + quote.amount_a, state.reserve_b + quote.amount_b, state.shares_out + quote.shares,
    )

    def new_entry(entry):
        with localcontext(prec=60):
            value = (held * (current if entry is None else entry) + quote.shares * current) / (held + quote.shares)
            return value.quantize(VALUE_PLACES, rounding=ROUND_CEILING)
    summary = f'Put {_text(quote.amount_a, pool.coin_a)} and {_text(quote.amount_b, pool.coin_b)} into a pool'
    if pool.elsewhere:
        entry = OutsideEntry.objects.filter(user=user, share_asset=pool.share_asset).values_list('share_value', flat=True).first()
        most_a, most_b = amount_a or quote.max_a, amount_b or quote.max_b
        return elsewhere.ask(
            user, pool.elsewhere, 'pool_deposit', {'a': most_a, 'b': most_b, 'least': min_shares},
            summary=summary, gives={pool.coin_a: most_a, pool.coin_b: most_b}, gets={pool.share_asset: min_shares},
            details={'share': pool.share_asset, 'entry': str(new_entry(entry))},
        )
    person = user_party(user)
    build = PoolTransaction(person, state)
    build.move(person, pool.vault.address, pool.coin_a, quote.amount_a)
    build.move(person, pool.vault.address, pool.coin_b, quote.amount_b)
    build.move(build.vault, person.change, pool.share_asset, quote.shares)
    build.hold(pool.coin_a, state.reserve_a, state.units_a)
    build.hold(pool.coin_b, state.reserve_b, state.units_b)

    def record(action):
        entry = PoolEntry.objects.filter(pool=pool, user=user).values_list('share_value', flat=True).first()
        _set_entry(action, pool, new_entry(entry))
    return perform(user, 'pool_deposit', summary, build, record=record)


def _give_back(user, state, quote, min_a, min_b, kind, summary, record=None, details=None):
    """Exchange shares for their part of both coins. details: for a pool elsewhere, instead of record."""
    if quote.amount_a < min_a or quote.amount_b < min_b:
        raise ChainError(MOVED)
    pool = state.pool
    if pool.elsewhere:
        # For the other copy, collecting fees is the same as giving back so many shares.
        paid = f'{_text(quote.amount_a, pool.coin_a)} and {_text(quote.amount_b, pool.coin_b)}'
        return elsewhere.ask(
            user, pool.elsewhere, 'pool_remove', {'shares': quote.shares, 'a': min_a, 'b': min_b},
            summary=f'{summary} {paid}', gives={pool.share_asset: quote.shares},
            gets={pool.coin_a: min_a, pool.coin_b: min_b}, details=details,
        )
    person = user_party(user)
    build = PoolTransaction(person, state)
    build.move(person, pool.vault.address, pool.share_asset, quote.shares)
    build.move(build.vault, person.change, pool.coin_a, quote.amount_a)
    build.move(build.vault, person.change, pool.coin_b, quote.amount_b)
    paid = f'{_text(quote.amount_a, pool.coin_a)} and {_text(quote.amount_b, pool.coin_b)}'
    return perform(user, kind, f'{summary} {paid}', build, record=record)


def remove(user, pool, shares, min_a, min_b):
    """Give back shares for at least min_a and min_b."""
    state = _swappable_state(pool, user)
    if shares > state.user_shares:
        raise ChainError(f'You have {state.user_shares.normalize():f} shares of this pool.')
    quote = quote_remove(state, shares)

    def record(action):
        if shares == state.user_shares:
            _set_entry(action, pool, None)
    details = {'share': pool.share_asset, 'entry': None} if shares == state.user_shares else None
    return _give_back(user, state, quote, min_a, min_b, 'pool_remove', 'Took out', record, details)


def claim(user, pool, min_a, min_b):
    """Pay out the fees a person's shares earned. The rest stays worth what they put in."""
    state = _swappable_state(pool, user)
    fees = fees_for(user, state)
    if fees.quote is None:
        raise ChainError('There are no fees to collect yet, or too few to send.')
    current = state.share_value
    return _give_back(
        user, state, fees.quote, min_a, min_b, 'pool_claim', 'Collected fees of',
        lambda action: _set_entry(action, pool, current), {'share': pool.share_asset, 'entry': str(current)},
    )
