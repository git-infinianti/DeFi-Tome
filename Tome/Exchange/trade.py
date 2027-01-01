"""Buying and selling from inside the game. Everything goes through the market of the site (Listings): its orders, prices and trades."""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import ROUND_DOWN, ROUND_UP, Decimal

from django.db.models import F
from django.utils import timezone

from Listings.models import MarketFillSettlement
from Listings.views import MarketExecutionError, _check_stop_loss_triggers, _execute_market_order, _opposite_orders
from Frontier.house import lending
from Practice.chain import (
    EVR,
    PracticeError,
    balance,
    coin_units,
    parse_amount,
    to_amount,
    user_addresses,
)
from Frontier.house.models import LendingMarket, Loan
from Practice.models import ChainAction

from . import fees
from .earnings import market_of
from .models import Bet, Company, TradeFee

# EVR that stays in the wallet for network fees, for each company in a basket.
KEPT_FOR_FEES = Decimal('0.05')
LEAST_EACH = Decimal('0.1')
# Interest that comes up while somebody pays a loan back.
AHEAD = timedelta(minutes=30)


def _run(user, pair, side, quantity):
    try:
        done = _execute_market_order(user, pair, side, quantity)
    except (MarketExecutionError, ValueError) as exc:
        raise PracticeError(str(exc)) from exc
    _check_stop_loss_triggers(pair)
    return done


def _fees_of(done):
    settlements = MarketFillSettlement.objects.filter(taker_lock__market_order=done.market_order)
    return to_amount(sum(TradeFee.objects.filter(settlement__in=settlements).values_list('sats', flat=True)))


def trade(user, company, side, quantity):
    """Take the best orders on the market. Returns the MarketExecution, with fees."""
    if side not in ('buy', 'sell'):
        raise PracticeError('Choose whether to buy or to sell.')
    pair = market_of(company)
    if pair is None:
        raise PracticeError(f'There is no market for {company.coin} yet.')
    done = _run(user, pair, side, parse_amount(quantity, company.coin))
    done.fees = _fees_of(done)
    return done


def for_budget(user, pair, evr, units):
    """(how much of a coin so much EVR buys now, what it costs with the fee)."""
    step, left, quantity, cost = Decimal(1).scaleb(-units), evr, Decimal(0), Decimal(0)
    each = 1 + fees.rate(pair)
    for order in _opposite_orders(pair, 'buy', user):
        some = min(order.matchable_quantity, left / (order.price * each)).quantize(step, ROUND_DOWN)
        if some <= 0:
            break
        quantity, cost, left = quantity + some, cost + some * order.price * each, left - some * order.price * each
        if some < order.matchable_quantity:
            break
    return quantity, cost.quantize(Decimal('0.00000001'), ROUND_UP)


@dataclass
class Slice:
    company: Company
    quantity: Decimal = Decimal(0)
    cost: Decimal = Decimal(0)
    problem: str = ''
    # What the market did.
    got: Decimal = Decimal(0)
    paid: Decimal = Decimal(0)


@dataclass
class Basket:
    each: Decimal
    slices: list = field(default_factory=list)

    @property
    def cost(self):
        return sum((one.cost for one in self.slices), Decimal(0))


def basket(user, evr):
    """The same amount of EVR in every company, at the prices of now. Nothing is bought."""
    evr = parse_amount(evr, EVR, 'The amount of EVR')
    companies = list(Company.objects.here().filter(status=Company.OPEN))
    if not companies:
        raise PracticeError('There is no company yet.')
    each = (evr / len(companies)).quantize(Decimal('0.00000001'), ROUND_DOWN)
    if each < LEAST_EACH:
        raise PracticeError(f'Put in at least {LEAST_EACH * len(companies)} EVR, so that each company gets {LEAST_EACH}.')
    found = Basket(each)
    for company in companies:
        pair = market_of(company)
        quantity, cost = for_budget(user, pair, each, company.units) if pair else (Decimal(0), Decimal(0))
        problem = '' if quantity else 'Nobody sells this coin right now.' if pair else 'It has no market yet.'
        found.slices.append(Slice(company, quantity, cost, problem))
    return found


def buy_basket(user, evr):
    """Buy a slice of every company. Each is a trade of its own, and one that fails does not stop the others."""
    found = basket(user, evr)
    todo = [one for one in found.slices if one.quantity]
    if not todo:
        raise PracticeError('Nobody sells any of these coins right now.')
    need = found.cost + KEPT_FOR_FEES * len(todo)
    if balance(user_addresses(user), EVR) < need:
        raise PracticeError(f'You need about {need.normalize():f} EVR for this, network fees included.')
    for one in todo:
        try:
            done = trade(user, one.company, 'buy', one.quantity)
            one.got, one.paid, one.problem = done.filled_quantity, done.filled_quantity * done.average_price + done.fees, done.problem
        except PracticeError as exc:
            one.problem = str(exc)
        except Exception:  # what was bought before stays, and has to be shown
            one.problem = 'The market could not do this. Look at your orders before you try again.'
    return found


# ---------- Betting on a fall ----------

def lending_market(company):
    """Where the coin can be borrowed on this site, or None."""
    return LendingMarket.objects.filter(network_mode=company.network_mode, coin=company.coin, is_open=True).select_related('vault', 'open_action').first()


def quote_bet(company, amount, locked):
    """The loan behind a bet: what is borrowed, with EVR locked up. Raises PracticeError with the reason when it can't be."""
    market = lending_market(company)
    if market is None:
        raise PracticeError(f'Nobody lends {company.coin} on this site yet.')
    return lending.quote_borrow(market, amount, EVR, locked)


def start_bet(user, company, amount, locked, most_rate):
    """Borrow the coins. They can be sold once the loan is in a block."""
    if company.status != Company.OPEN:
        raise PracticeError('This company is closing.')
    if market_of(company) is None:
        raise PracticeError('This coin has no market, so it could not be sold.')
    terms = quote_bet(company, amount, locked)
    action = lending.borrow(user, terms.market, terms.amount, EVR, terms.collateral_amount, most_rate)
    return Bet.objects.create(company=company, user=user, loan=Loan.objects.get(open_action=action))


@dataclass(frozen=True)
class BetState:
    bet: Bet
    step: str  # wait, sell, buy, repay, over
    debt: Decimal = Decimal(0)
    missing: Decimal = Decimal(0)  # to buy back before the loan can be paid
    to_close: Decimal | None = None  # EVR that buying everything back takes now, None when too few are for sale
    result: Decimal | None = None  # what the bet makes or loses when it is closed now
    health: Decimal | None = None

    @property
    def loss(self):
        return -self.result

    @property
    def can_sell_rest(self):
        return self.step == 'buy' and not self.bet.bought and self.bet.sold < self.bet.loan.principal


def bet_state(bet):
    loan, company = bet.loan, bet.company
    if loan.status != Loan.STATUS_ACTIVE:
        return BetState(bet, 'over', result=bet.got_evr - bet.paid_evr)
    if loan.open_action.status != ChainAction.STATUS_CONFIRMED:
        return BetState(bet, 'wait')
    units = coin_units(company.coin)
    debt = loan.principal + lending.interest_due(loan, units, timezone.now() + AHEAD)
    have = balance(user_addresses(bet.user), company.coin)
    # Coins that they had anyway are theirs. Only what the bet bought back counts, and what was never sold.
    of_bet = min(have, max(Decimal(0), loan.principal - bet.sold) + bet.bought)
    missing = max(Decimal(0), debt - of_bet)
    pair, to_close = market_of(company), Decimal(0)
    if missing:
        to_close = cost_of(bet.user, pair, missing) if pair else None
    result = None if to_close is None else bet.got_evr - bet.paid_evr - to_close
    health = lending.loan_states([loan])[0].health
    step = 'sell' if not bet.sold else 'buy' if missing else 'repay'
    return BetState(bet, step, debt, missing, to_close, result, health)


def cost_of(user, pair, quantity):
    """EVR for buying so much now, with the fee. None when not enough is for sale."""
    left, cost = quantity, Decimal(0)
    for order in _opposite_orders(pair, 'buy', user):
        some = min(left, order.matchable_quantity)
        cost, left = cost + some * order.price * (1 + fees.rate(pair)), left - some
        if left <= 0:
            return cost.quantize(Decimal('0.00000001'), ROUND_UP)
    return None


def _my_bet(user, bet_id):
    bet = Bet.objects.filter(user=user, pk=bet_id if str(bet_id).isdecimal() else None).select_related(
        'company', 'loan__market', 'loan__open_action', 'user').first()
    if bet is None:
        raise PracticeError('This bet is not there.')
    return bet


def next_step(user, bet_id, step):
    """Do what the page offered: sell the borrowed coins, buy them back, or pay the loan. Returns what to tell the player."""
    bet = _my_bet(user, bet_id)
    state = bet_state(bet)
    if step != state.step and not (step == 'sell' and state.can_sell_rest):
        raise PracticeError('This bet has moved on. Look at it again.')
    company, coin = bet.company, bet.company.coin
    if step == 'sell':
        left = bet.loan.principal - bet.sold
        if left <= 0:
            raise PracticeError('Everything you borrowed is sold.')
        done = trade(user, company, 'sell', left)
        got = done.filled_quantity * done.average_price - done.fees
        Bet.objects.filter(pk=bet.pk).update(sold=F('sold') + done.filled_quantity, got_evr=F('got_evr') + got)
        return f'You sold {done.filled_quantity.normalize():f} {coin} for {got.normalize():f} EVR. {done.problem}'.strip()
    if step == 'buy':
        done = trade(user, company, 'buy', state.missing)
        paid = done.filled_quantity * done.average_price + done.fees
        Bet.objects.filter(pk=bet.pk).update(bought=F('bought') + done.filled_quantity, paid_evr=F('paid_evr') + paid)
        return f'You bought {done.filled_quantity.normalize():f} {coin} back for {paid.normalize():f} EVR. {done.problem}'.strip()
    if step == 'repay':
        lending.repay(user, bet.loan, everything=True)
        return 'You paid the loan back, and your locked EVR is on its way to your wallet.'
    raise PracticeError('There is nothing to do right now.')
