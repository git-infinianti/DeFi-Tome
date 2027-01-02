"""Earnings days: what a company earned is read from its vault, divided, and paid out.

What lies in the vault came from the fee on trades and from lunches. Nothing is ever made for it. It goes to the quibs that worked,
and to everybody who had the coin, on this site or not, by how much they had on average. The shareholders decide how much
of their part goes into growth: that buys the coin on the market, and what was bought is shared out on the next earnings day.

First the parts are fixed in the database, which reserves them. Then they are sent, many in one transaction. The network fee comes
out of the earnings. A part that is too small to send waits until it is larger.
"""
import logging
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal

from django.db import transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Sum
from django.utils import timezone

from Listings.fills import begin_fill, mark_fill_uncertain, release_fill, settle_fill
from Listings.models import MarketFillSettlement, OrderExecution, TradingPair
from Chain.actions import perform, undo_for
from Chain.chain import (
    EVR,
    MAX_INPUTS_PER_COIN,
    AtomicTransaction,
    Party,
    ChainError,
    call,
    spendable_outputs,
    to_amount,
    to_sats,
)
from Chain.models import ChainAction
from Quibloom.coin import fee_for
from Wallet.addresses import public_address
from Wallet.models import WalletAddress
from Wallet.rpc import _resolve_burn_address

from . import fees, payroll, rules, work
from .models import Company, Job, Payout, Purchase, Term
from .notices import tell, tell_about_control

logger = logging.getLogger(__name__)

LEAST_SHARE, LEAST_TOTAL = to_sats('0.001'), to_sats('0.02')
SENT_AT_ONCE = 400
INPUT_SIZE, EVR_OUTPUT, COIN_OUTPUT = 150, 34, 90
# Paying out lunches costs EVR. It waits when that would take more than this part of what the company earned, in percent.
MOST_FOR_COINS = 20
# Growth only buys near the usual price, and only where there is one that no single person made up.
GROWTH_DAYS, GROWTH_LONG, GROWTH_TRADES, GROWTH_PEOPLE, GROWTH_ABOVE = 14, 30, 3, 3, Decimal('1.05')
# Trades for less EVR say nothing about the price, because they cost next to nothing to make up.
LEAST_TRADE, GROWTH_PERCENT, GROWTH_RISE = Decimal(1), 25, Decimal('1.5')
GROWTH_FEE, LEAST_PURCHASE = to_sats('0.03'), to_sats('0.05')


def market_of(company):
    return TradingPair.objects.filter(
        network_mode=company.network_mode, base_token=company.coin, quote_token=EVR, is_active=True,
    ).first()


def own_trades(company):
    """Trades between two people of this site. What somebody elsewhere paid says little about the price."""
    return OrderExecution.objects.filter(
        trading_pair__network_mode=company.network_mode, trading_pair__base_token=company.coin, trading_pair__quote_token=EVR,
        buyer__isnull=False, seller__isnull=False,
    ).order_by('-created_at', '-id')


def last_price(company):
    """The price of the latest trade in the market, or None. The same one that the page of the market shows."""
    return OrderExecution.objects.filter(
        trading_pair__network_mode=company.network_mode, trading_pair__base_token=company.coin, trading_pair__quote_token=EVR,
    ).order_by('-created_at', '-id').values_list('price', flat=True).first()


def traded(company, since, until):
    """[(price, EVR, buyer, seller)] of the trades in a time that were large enough to say something about the price."""
    return list(own_trades(company).filter(created_at__gt=since, created_at__lte=until).annotate(
        evr=ExpressionWrapper(F('price') * F('quantity'), output_field=DecimalField(max_digits=38, decimal_places=16)),
    ).filter(evr__gte=LEAST_TRADE).order_by('price').values_list('price', 'evr', 'buyer', 'seller'))


def middle(rows, percent=50):
    """The price below which so much of the EVR was traded. At 50, moving it costs the fee on as much as all others traded, at 25 on three times that."""
    enough, so_far = sum(row[1] for row in rows) * percent / 100, 0
    for price, evr, *_people in rows:
        so_far += evr
        if so_far >= enough:
            return price
    return None


# ---------- Who has the coin ----------

def shareholders(company):
    """address -> satoshis of the coin that people have. Not what lies in games, offers and vaults of this site, and nothing destroyed."""
    return _holders(company)[0]


def _holders(company):
    """(what shareholders gives, satoshis of all coins that are not destroyed)."""
    burn = _resolve_burn_address('global_burn_address')
    held = {address: to_sats(amount) for address, amount in (call('listaddressesbyasset', company.coin) or {}).items() if address != burn}
    own = _owners(held)
    people_ = {address: sats for address, sats in held.items() if sats > 0 and own.get(address, (None, None))[0] != company.vault.wallet_id}
    return people_, sum(held.values())


def _owners(addresses):
    """address -> (wallet, user) for those that belong to a wallet of this site."""
    addresses, found = list(addresses), {}
    for start in range(0, len(addresses), 500):
        rows = WalletAddress.objects.filter(address__in=addresses[start:start + 500]).values_list('address', 'wallet_id', 'wallet__user_id')
        found.update({address: (wallet, user) for address, wallet, user in rows})
    return found


def people(held):
    """[(address, user id or None, satoshis)], the largest first. Someone with a wallet here is one, however many addresses they use."""
    owners, parts = _owners(held), {}
    for address, sats in held.items():
        wallet, user = owners.get(address, (None, None))
        parts.setdefault(wallet or address, []).append((sats, address, user))
    # Paid to the address that has the most.
    return sorted(((max(some)[1], some[0][2], sum(one[0] for one in some)) for some in parts.values()), key=lambda one: (-one[2], one[0]))


def largest(found, everything):
    """Who has the most. everything: all coins there are, counted in the same way as those in found."""
    total = sum(sats for _address, _user, sats in found)
    if not total:
        return {}
    address, user, sats = found[0]
    return {'address': address, 'user': user, 'percent': f'{Decimal(sats * 10_000 // total) / 100:f}', 'has_most': sats * 2 > total and sats * 100 >= everything * rules.LEAST_OF_ALL}


def look(company):
    """See who has the coin and which quibs are still there, when it is time for that. Returns whether it was."""
    term, now = company.term, timezone.now()
    if term is None or term.next_look_at > now:
        return False
    held, everything = _holders(company)
    hands = sum(held.values())
    shares = {address: sats * rules.LOOK // hands for address, sats in held.items()}
    following = rules.next_look(now, term.ends_at) if now < term.ends_at else term.ends_at + timedelta(days=365)
    with transaction.atomic():
        # Two at the same moment count once.
        if not Term.objects.filter(pk=term.pk, ended_at=None, next_look_at=term.next_look_at).update(next_look_at=following, looks=F('looks') + 1):
            return False
        term.refresh_from_db()
        term.held = {address: str(int(term.held.get(address, 0)) + shares.get(address, 0)) for address in {*term.held, *shares}}
        for key, value in (('hands', hands), ('part', hands * rules.LOOK // everything if everything else 0)):
            term.seen[key] = str(int(term.seen.get(key, 0)) + value)
        term.save(update_fields=['held', 'seen'])
        company.largest = largest(people(held), everything)
        company.save(update_fields=['largest'])
    work.count_all(company, now)
    tell_about_control(company, term)
    return True


# ---------- The earnings day ----------

def owed(company, coin):
    """Satoshis in the vault that belong to somebody already."""
    return Payout.objects.filter(term__company=company, coin=coin, action=None, payroll=False).aggregate(sum=Sum('sats'))['sum'] or 0


def piece_cost():
    """What taking in one more piece of EVR costs."""
    return to_sats(fee_for(INPUT_SIZE * MAX_INPUTS_PER_COIN)) // MAX_INPUTS_PER_COIN


def _is_uncertain(company):
    """Whether nobody knows yet if a payment of the vault reached the network. Until then nothing in it can be counted."""
    sending = ChainAction.STATUS_SENDING
    return (
        Payout.objects.filter(term__company=company, action__status=sending, payroll=False).exists()
        or Purchase.objects.filter(term__company=company, action__status=sending).exists()
    )


def _in_vault(company, coin):
    """Without pieces of EVR that cost more to send than they are worth."""
    outputs = spendable_outputs([company.vault.address], coin)
    if coin == EVR:
        least = piece_cost()
        outputs = [one for one in outputs if one.sats > least]
    return outputs[:MAX_INPUTS_PER_COIN]


def new_term(company, now, number, days=None):
    """What the next one starts with. Asks the network for a block, so not inside a transaction."""
    block = str(call('getbestblockhash'))
    ends_at = now + timedelta(days=days or int(rules.term_value(company, 'days')))
    return Term(
        company=company, number=number, started_at=now, ends_at=ends_at, season=company_season(company, now),
        wanted=rules.wanted(block), block=block, next_look_at=rules.next_look(now, ends_at),
    )


def company_season(company, now):
    """Town wages depend on the town's own market, not the site-wide season."""
    if not company.town_id:
        return season_now(company.network_mode, now)
    week = timedelta(days=rules.SEASON_DAYS)
    after = middle(traded(company, now - week, now))
    before = middle(traded(company, now - 2 * week, now - week))
    return rules.season([after / before] if after and before else [])


def season_now(network, now):
    """From the real prices of all companies, this week and the week before."""
    changes = []
    for company in Company.objects.filter(network_mode=network).exclude(status=Company.CLOSED):
        week = timedelta(days=rules.SEASON_DAYS)
        after, before = middle(traded(company, now - week, now)), middle(traded(company, now - 2 * week, now - week))
        if after and before:
            changes.append(after / before)
    return rules.season(changes)


def _votes(company, found, efforts):
    """(percent for growth, the quib in charge). Each ballot counts by the coins that its shareholder had. Who did not vote wants the dividend."""
    weight = {user: sats for _address, user, sats in found if user}
    working = {effort.job.quib_id for effort in efforts if effort.job.ended_at is None}
    total, growth = sum(sats for _address, _user, sats in found), 0
    chiefs = {}
    for ballot in company.ballots.all():
        sats = weight.get(ballot.user_id, 0)
        growth += sats * ballot.growth_percent
        if sats and ballot.chief_id in working:
            chiefs[ballot.chief_id] = chiefs.get(ballot.chief_id, 0) + sats
    if not chiefs:
        # Nobody voted for one who works here, so it is whoever got the most done.
        for effort in efforts:
            if effort.points and effort.job.quib_id in working:
                chiefs[effort.job.quib_id] = chiefs.get(effort.job.quib_id, 0) + effort.points
    return (growth // total if total else 0), max(chiefs, key=lambda key: (chiefs[key], -key), default=None)


def close(company):
    """The earnings day, when it has come. Returns the term that ended, or None."""
    term, now = company.term, timezone.now()
    if term is None or term.ends_at > now or _is_uncertain(company):
        return None
    if not term.looks:
        Term.objects.filter(pk=term.pk).update(next_look_at=now - timedelta(seconds=1))
        look(company)
        term.refresh_from_db()
        company.refresh_from_db()
    else:
        work.count_all(company, now)
    found = people({address: int(sats) for address, sats in term.held.items() if int(sats)})
    efforts = list(term.efforts.filter(job__kind=Job.WORK, points__gt=0).select_related('job__user'))
    growth_percent, chief = _votes(company, found, efforts)
    is_last = company.status == Company.CLOSING
    if is_last or market_of(company) is None:
        growth_percent = 0
    shares, wages = {address: sats for address, _user, sats in found}, {}
    for effort in efforts:
        address = public_address(effort.job.user, company.network_mode)
        if address:
            wages[address] = wages.get(address, 0) + effort.points

    payroll_plan = payroll.plan(company, term, wages, is_last)
    if payroll_plan is None:
        # Do not close over an unresolved wage deposit or an unfunded final
        # payroll. A fee-only top-up remains possible while it is closing.
        return None
    wage_payouts, wage_report = payroll_plan

    # What is owed is read first: if something is sent in between, this counts too little and never too much.
    reserved = {coin: owed(company, coin) for coin in (EVR, company.coin)}
    outputs = {coin: _in_vault(company, coin) for coin in (EVR, company.coin)}
    have = {coin: max(0, sum(one.sats for one in outputs[coin]) - reserved[coin]) for coin in outputs}
    receivers = len(shares.keys() | wages.keys())
    transactions = -(-receivers // SENT_AT_ONCE)
    fee = to_sats(fee_for(200 * transactions + INPUT_SIZE * len(outputs[EVR]) + EVR_OUTPUT * receivers))
    fee_for_coins = to_sats(fee_for(200 * transactions + INPUT_SIZE * (len(outputs[company.coin]) + transactions) + COIN_OUTPUT * receivers))
    has_coins = have[company.coin] and fee_for_coins * 100 <= max(0, have[EVR] - fee) * MOST_FOR_COINS
    # What growth could not spend yet stays for growth. Once the shareholders want none of that any more, it is theirs.
    kept = min(company.growth_sats, have[EVR])
    returned = 0 if growth_percent else kept
    total = have[EVR] - (kept - returned) - fee - (fee_for_coins if has_coins else 0)
    if total < LEAST_TOTAL or not receivers:
        total, returned, has_coins = 0, 0, False
    kept -= returned
    percent = rules.workers_percent(company, term)
    payouts, parts = list(wage_payouts), {}
    growth = 0
    for coin, amount, step in ((EVR, total, 1), (company.coin, have[company.coin] if has_coins else 0, 10 ** (8 - company.units))):
        for_work = max(0, amount - (returned if coin == EVR else 0)) * percent // 100 if wages else 0
        for_growth = (amount - for_work) * growth_percent // 100 if coin == EVR else 0
        split = {
            Payout.WORKER: rules.share_out(for_work, wages, step),
            Payout.HOLDER: rules.share_out(amount - for_work - for_growth, shares, step),
        }
        growth += for_growth
        payouts += [
            Payout(term=term, kind=kind, address=address, coin=coin, sats=sats) for kind, some in split.items() for address, sats in some.items()
        ]
        parts['evr' if coin == EVR else 'coin'] = {kind: str(sum(some.values())) for kind, some in split.items()}
    trades = own_trades(company).filter(created_at__gte=term.started_at, created_at__lt=now)
    volume = trades.aggregate(sum=Sum(F('price') * F('quantity'), output_field=DecimalField(max_digits=30, decimal_places=8)))['sum'] or 0
    usual = usual_price(company)
    result = {
        'usual': str(usual) if usual else '',
        **parts, **({'root_payroll': wage_report} if wage_report else {}), 'growth': str(growth), 'growth_percent': growth_percent, 'workers_percent': percent, 'fees': str(fees.earned(term)),
        'lunches': term.efforts.filter(lunch__status__in=(ChainAction.STATUS_SENT, ChainAction.STATUS_CONFIRMED)).count(),
        'trades': trades.count(), 'volume': str(to_sats(volume)), 'holders': len(shares), 'workers': len({one.job.quib_id for one in efforts}),
        'price': str(trades.first().price) if trades.exists() else '', 'held': str(int(term.seen.get('hands', 0)) // max(1, term.looks)),
    }
    top = largest(found, sum(shares.values()) * rules.LOOK * term.looks // max(1, int(term.seen.get('part', 0))))
    if not is_last and _next_boss(company, top) != company.manager_id:
        # Whoever is not in charge any more does not decide about the time after that.
        company.next_terms = {}
    following = None if is_last else _next(company, now, term.number + 1)
    with transaction.atomic():
        if not Term.objects.filter(pk=term.pk, ended_at=None).update(ended_at=now, result=result):
            return None
        Payout.objects.bulk_create(payouts, batch_size=500)
        company.growth_sats, company.chief_id = kept + growth, chief
        if is_last:
            company.status = Company.CLOSED
            company.jobs.filter(ended_at=None).update(ended_at=now)
        else:
            if company.next_terms:
                company.terms, company.next_terms = company.next_terms, {}
            following.save()
            settle_control(company, top, following)
        company.save(update_fields=['growth_sats', 'chief', 'status', 'terms', 'next_terms', 'manager', 'stepped_down'])
    term.refresh_from_db()
    return term


def _next(company, now, number):
    """With the terms that start then."""
    changed = company.next_terms or company.terms
    return new_term(company, now, number, int(changed['days']))


def _next_boss(company, top):
    """More than half of the coins in people's hands, on average since the last earnings day, puts a person of this site in charge."""
    boss = top.get('user') if top.get('has_most') else None
    return boss if boss and boss != company.stepped_down_id else company.founder_id


def settle_control(company, top, term):
    """Put the right person in charge, and tell everybody whom that concerns. top: see largest."""
    boss = _next_boss(company, top)
    if company.stepped_down_id and top.get('user') != company.stepped_down_id:
        company.stepped_down = None
    if boss == company.manager_id:
        return
    old, company.manager_id = company.manager_id, boss
    key = f'control-{term.number}'
    if boss == company.founder_id:
        tell(company, [company.founder_id], key, f'You run {company.title} again. Nobody else has more than half of the coins any more.', urgent=True)
        tell(company, [old], key, f'You no longer run {company.title}, because you have less than half of the coins now.', urgent=True)
    else:
        tell(company, [boss], key, f'You run {company.title} now, because you have more than half of the coins. You set its terms from the next earnings day on.', urgent=True)
        tell(company, {old, company.founder_id} - {boss}, key, (
            f'{company.title} was taken over: somebody has more than half of the coins and sets its terms now. '
            + ('The coin itself is still yours. Nobody can take it. You can hand it over on the page of the company if you want to.' if old == company.founder_id
               else 'The coin itself stays with its creator.')
        ), urgent=True)


# ---------- Paying ----------

def _party(company):
    return Party(keys={company.vault.address: company.vault.wif}, change=company.vault.address)


def pay(company):
    """Send what is owed. Returns how many transactions were sent."""
    sent = 0
    for coin, least in ((EVR, LEAST_SHARE), (company.coin, 1)):
        while not _is_uncertain(company) and _send(company, coin, least):
            sent += 1
    return sent + payroll.pay(company)


def _send(company, coin, least):
    unpaid = Payout.objects.filter(term__company=company, coin=coin, action=None, payroll=False)
    ready = dict(
        unpaid.values('address').annotate(sum=Sum('sats')).filter(sum__gte=least).order_by('address').values_list('address', 'sum')[:SENT_AT_ONCE]
    )
    if not ready:
        return False
    payer = _party(company)
    build = AtomicTransaction(payer)
    for address, sats in ready.items():
        build.move(payer, address, coin, to_amount(sats))
    total = sum(ready.values())

    def record(action):
        rows = unpaid.filter(address__in=ready)
        if (rows.aggregate(sum=Sum('sats'))['sum'] or 0) != total:
            raise ChainError('This was just paid.')
        pks = list(rows.values_list('pk', flat=True))
        # Only rows nobody has claimed since: two payouts running at once may never both take the same row.
        if Payout.objects.filter(pk__in=pks, action=None).update(action=action) != len(pks):
            raise ChainError('This was just paid.')
    people_ = f'{len(ready)} {"person" if len(ready) == 1 else "people"}'
    perform(
        company.founder, 'exchange_payout', f'{company.title} paid {to_amount(total).normalize():f} {coin} to {people_}', build, record=record,
    )
    return True


@undo_for('exchange_payout')
def _undo_pay(action):
    """They are still owed it."""
    Payout.objects.filter(action=action).update(action=None)


def tidy(company):
    """Many small fees become one amount. A transaction can only take in so many pieces."""
    # Only pieces worth their own fee, or the payer would leave them out and split the rest in two, again and again.
    outputs = _in_vault(company, EVR)
    if len(outputs) < MAX_INPUTS_PER_COIN * 9 // 10 or _is_uncertain(company):
        return False
    # The payer takes in its largest pieces first.
    taken = outputs[:MAX_INPUTS_PER_COIN - 1]
    rest = sum(one.sats for one in taken) - to_sats(fee_for(INPUT_SIZE * len(taken) + 200))
    if rest <= 0:
        return False
    payer = _party(company)
    build = AtomicTransaction(payer)
    build.move(payer, company.vault.address, EVR, to_amount(rest))
    perform(company.founder, 'exchange_tidy', f'Put the earnings of {company.title} together', build)
    return True


# ---------- Growth ----------

def usual_price(company):
    """What growth goes by: a quarter of the EVR of the last two weeks was traded for less. Never more than that of the last month.

    It rises by at most half from one earnings day to the next. None where too few people traded. People who trade with themselves get a part of the fee back when the company buys from them, so
    the middle price would be worth making up.
    """
    now = timezone.now()
    rows = traded(company, now - timedelta(days=GROWTH_DAYS), now)
    everybody = {person for _price, _evr, *both in rows for person in both}
    if len(rows) < GROWTH_TRADES or len(everybody) < GROWTH_PEOPLE:
        return None
    found = min(middle(rows, GROWTH_PERCENT), middle(traded(company, now - timedelta(days=GROWTH_LONG), now), GROWTH_PERCENT))
    before = next((Decimal(past['usual']) for past in company.company_terms.exclude(ended_at=None).values_list('result', flat=True) if past.get('usual')), None)
    return min(found, before * GROWTH_RISE) if before else found


def grow(company):
    """Buy the coin from the cheapest order with what was kept for growth. One order at a time. Returns whether something was bought."""
    if company.growth_sats < LEAST_PURCHASE + GROWTH_FEE or _is_uncertain(company) or not payroll.can_grow(company):
        return False
    pair, usual = market_of(company), usual_price(company)
    if pair is None or usual is None:
        return False
    from Listings.views import _derive_user_wif_for_address, _get_user_primary_address, _opposite_orders
    free = sum(one.sats for one in _in_vault(company, EVR)) - owed(company, EVR)
    budget = min(company.growth_sats, free) - GROWTH_FEE
    step = Decimal(1).scaleb(-company.units)
    shares = fair_shares(company)
    # Nobody who decides about the company sells to it, and nobody who had none of its coins.
    orders = _opposite_orders(pair, 'buy', None, limit_price=usual * GROWTH_ABOVE).exclude(user__in=(company.founder_id, company.manager_id))
    for order in orders.filter(user__in=[user for user, sats in shares.items() if sats > 0]).select_related('user')[:10]:
        quantity = min(order.matchable_quantity, to_amount(max(0, min(budget, shares[order.user_id]))) / order.price).quantize(step, ROUND_DOWN)
        cost = to_sats(quantity * order.price)
        if quantity <= 0 or cost < LEAST_PURCHASE:
            continue
        address = _get_user_primary_address(order.user)
        seller = Party(keys={address: _derive_user_wif_for_address(order.user, address)}, change=address)
        payer = _party(company)
        build = AtomicTransaction(payer)
        build.move(payer, address, EVR, to_amount(cost))
        build.move(seller, company.vault.address, company.coin, quantity)
        try:
            _buy(company, pair, order, quantity, cost, build)
        except ChainError as exc:
            logger.info('Growth of company %s: order %s was left out: %s', company.pk, order.pk, exc)
            continue
        return True
    return False


def fair_shares(company):
    """user id -> satoshis of EVR that each person of this site may still get from growth in this term.

    Like a buyback offered to all holders alike: everybody may sell the company as much as their part of the coins, on average over
    the term that ended, of all that growth had when this term started. Somebody who made up the price with accounts of their own
    can then only take out their own part of what growth had, which they would have got as a dividend anyway. What nobody sells stays for growth.
    """
    ended = company.company_terms.exclude(ended_at=None).first()
    term = company.term
    if ended is None or term is None:
        return {}
    found = people({address: int(sats) for address, sats in ended.held.items() if int(sats)})
    total = sum(sats for _address, _user, sats in found)
    if not total:
        return {}
    bought = Purchase.objects.filter(term=term)
    pot = company.growth_sats + sum(one.evr_sats + GROWTH_FEE for one in bought)
    spent = {}
    for seller, sats in bought.values_list('settlement__seller', 'evr_sats'):
        spent[seller] = spent.get(seller, 0) + sats
    parts = {}
    for _address, user, sats in found:
        if user:
            parts[user] = parts.get(user, 0) + sats
    return {user: max(0, pot * sats // total - spent.get(user, 0)) for user, sats in parts.items()}


def _buy(company, pair, order, quantity, cost, build):
    spent = cost + GROWTH_FEE

    def record(action):
        payroll._lock(company)
        if not payroll.can_grow(company):
            raise ChainError('This company needs a 30-day payroll reserve before buying for growth.')
        settlement = begin_fill(
            trading_pair=pair, buyer=None, seller=order.user, price=order.price, quantity=quantity, seller_order=order,
            txid=action.txid, signed_tx=action.signed_tx,
        )
        if settlement is None:
            raise ChainError('Somebody else was faster.')
        if not Company.objects.filter(pk=company.pk, growth_sats__gte=spent).update(growth_sats=F('growth_sats') - spent):
            raise ChainError('This money was just used.')
        Purchase.objects.create(term=company.term, settlement=settlement, action=action, evr_sats=cost)
    action = perform(
        company.founder, 'exchange_growth', f'{company.title} bought {quantity.normalize():f} {company.coin} on the market', build, record=record,
    )
    settlement = Purchase.objects.get(action=action).settlement
    if action.status == ChainAction.STATUS_SENDING:
        mark_fill_uncertain(settlement, action.txid, 'The network has not answered yet.')
    else:
        settle_fill(settlement, action.txid)


@undo_for('exchange_growth')
def _undo_grow(action):
    purchase = Purchase.objects.select_related('settlement', 'term').get(action=action)
    if purchase.settlement.status in MarketFillSettlement.OPEN_STATUSES:
        release_fill(purchase.settlement, 'The purchase did not go through.')
    else:
        logger.error('Purchase %s was already counted as a trade, and did not go through.', purchase.pk)
    Company.objects.filter(pk=purchase.term.company_id).update(growth_sats=F('growth_sats') + purchase.evr_sats + GROWTH_FEE)
    purchase.delete()


# ---------- What the regular job does ----------

def refresh(company):
    """Bring a company up to date. Safe to run at any time."""
    if company.is_running:
        look(company)
        close(company)
        company.refresh_from_db()
    pay(company)
    if company.is_running:
        tidy(company)
        grow(company)
