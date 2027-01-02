"""A company's optional, real wage pool, separate from its stock and EVR earnings.

Managers contribute their own company currency and EVR for network fees. The
weekly budget is a ceiling, not a guaranteed wage. A short 30-day runway
reduces future allocations; reserved wages are never reduced. Exact work
points divide the available budget, never a synthetic mint.
"""
import logging
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import F, Sum

from Chain.actions import perform
from Chain.chain import (
    DUST, EVR, MAX_INPUTS_PER_COIN, AtomicTransaction, ChainError, Party,
    coin_data, new_vault, spendable_outputs, to_amount, to_sats, user_party,
)
from Chain.models import ChainAction
from Quibloom.coin import fee_for
from Tome.rpc_client import get_current_network_mode
from Wallet.addresses import public_address
from Wallet.models import UserWallet

from .models import Company, Job, Payout, WageFunding

logger = logging.getLogger(__name__)
SENT_AT_ONCE = 400
RESERVE_DAYS = 30
WEEK_DAYS = 7
WAITING = (ChainAction.STATUS_SENDING, ChainAction.STATUS_SENT)


def _network(company):
    if company.network_mode != get_current_network_mode():
        raise ChainError('This company is on a different Evrmore network.')


def _town_coin(company):
    # The town link must name the actual town coin, never one of its goods.
    town = company.town
    ware = town.wares.get('coin')
    if town.network_mode != company.network_mode or ware is None or ware.asset != company.coin:
        raise ChainError('This company does not match the currency of its town.')
    return company.coin


def _coin(company):
    coin = _town_coin(company) if company.town_id else company.coin
    if not coin or coin == EVR or any(mark in coin for mark in '#~!$'):
        raise ChainError('The company currency is not an ordinary coin.')
    return coin


def _currency(company):
    coin = _coin(company)
    # Read the actual asset units; never silently round its fractions.
    data = coin_data(coin)
    units = data.get('units')
    if type(units) is not int or not 0 <= units <= 8:
        raise ChainError('The wage currency units are not known right now.')
    return coin, units


def _amount(value, units, label):
    try:
        amount = Decimal(str(value or '0').strip())
        if not amount.is_finite() or amount < 0 or amount > 21_000_000_000:
            raise ValueError
        if amount != amount.quantize(Decimal(1).scaleb(-units)):
            raise ChainError(f'{label} only comes in {units} decimal places.')
    except (InvalidOperation, ValueError) as exc:
        raise ChainError(f'Enter a valid {label.lower()} amount.') from exc
    return to_sats(amount)


def _may_fund(user, company, root):
    if user.pk != company.manager_id:
        raise ChainError('Only whoever runs this company may fund its wages.')
    if company.payroll_closed or (company.status != Company.OPEN and (root or not company.payroll_vault_id)):
        raise ChainError('This payroll cannot take new wage-currency contributions now.')


def _lock(company):
    # Write first, including on SQLite where select_for_update does not lock rows.
    Company.objects.filter(pk=company.pk).update(payroll_closed=F('payroll_closed'))
    company.refresh_from_db()


def fund(user, company, amount, fee_reserve):
    """Send actual payroll currency and/or EVR fees from the manager's own wallet."""
    _network(company)
    # Fee-only top-ups remain possible for settling a closing payroll, even if
    # its pinned asset is no longer its current company currency.
    if company.payroll_vault_id:
        coin, units = company.payroll_coin, company.payroll_units
    else:
        coin, units = _currency(company)
    root = _amount(amount, units, coin)
    evr = _amount(fee_reserve, 8, 'EVR')
    if not root and not evr:
        raise ChainError('Choose a wage-currency contribution or an EVR fee reserve top-up.')
    if evr and evr < DUST:
        raise ChainError('The EVR fee reserve is too small to send.')
    _may_fund(user, company, root)
    if root:
        current_coin, current_units = _currency(company)
        if (coin, units) != (current_coin, current_units):
            raise ChainError('This payroll uses a different currency or denomination.')

    payer = user_party(user)
    if not payer.keys or not all(payer.keys.values()) or payer.change not in payer.keys:
        raise ChainError("Fund wages from a wallet controlled by this site.")
    with transaction.atomic():
        _lock(company)
        _may_fund(user, company, root)
        if root and _coin(company) != coin:
            raise ChainError('This payroll uses a different currency or denomination.')
        if company.payroll_vault_id is None:
            # Recheck the currency after acquiring the company lock. Lock the
            # site's wallet row to serialize new company payroll vault allocations.
            current_coin, current_units = _currency(company)
            if (coin, units) != (current_coin, current_units):
                raise ChainError('This payroll uses a different currency or denomination.')
            UserWallet.objects.select_for_update().get(pk=company.vault.wallet_id)
            vault = new_vault()
            if (Company.objects.filter(vault=vault).exists()
                    or Company.objects.filter(payroll_vault=vault).exists()):
                raise ChainError('A distinct wage vault could not be opened.')
            company.payroll_vault = vault
            company.payroll_coin, company.payroll_units = coin, units
            company.save(update_fields=['payroll_vault', 'payroll_coin', 'payroll_units'])
        if (company.payroll_coin, company.payroll_units) != (coin, units):
            raise ChainError('This payroll was just opened with different terms. Look again.')
        if company.payroll_vault.network_mode != company.network_mode:
            raise ChainError('The payroll vault belongs to another network.')

    build = AtomicTransaction(payer)
    if root:
        build.move(payer, company.payroll_vault.address, coin, to_amount(root))
    if evr:
        build.move(payer, company.payroll_vault.address, EVR, to_amount(evr))

    def record(action):
        _lock(company)
        _may_fund(user, company, root)
        if root and (_coin(company) != coin or company.payroll_coin != coin):
            raise ChainError('This payroll uses a different currency or denomination.')
        WageFunding.objects.create(
            company=company, action=action, refund_address=payer.change, root_sats=root, evr_sats=evr,
        )
    return perform(user, 'exchange_wage_funding',
                   f'Funded wages at {company.title}: {to_amount(root).normalize():f} {coin}, '
                   f'{to_amount(evr).normalize():f} EVR fee reserve', build, record=record)


def _funds(company):
    return company.wage_fundings.filter(action__status=ChainAction.STATUS_CONFIRMED)


def _rows(company):
    return Payout.objects.filter(term__company=company, payroll=True)


def _sum(rows, field='sats'):
    return rows.aggregate(total=Sum(field))['total'] or 0


def _waiting(company):
    return (company.wage_fundings.filter(action__status__in=WAITING).exists()
            or _rows(company).filter(action__status__in=WAITING).exists())


def _outputs(company, coin):
    _network(company)
    if company.payroll_vault.network_mode != company.network_mode:
        raise ChainError('The payroll vault belongs to another network.')
    return list(spendable_outputs([company.payroll_vault.address], coin))


def _split(amount, weights, step):
    """Whole-unit largest remainder: an indivisible coin goes to the highest remainder."""
    weights = {address: weight for address, weight in weights.items() if weight > 0}
    total = sum(weights.values())
    if not total or amount < step:
        return {}
    units = amount // step
    parts = {address: units * points // total for address, points in weights.items()}
    order = sorted(weights, key=lambda address: (-(units * weights[address] % total), address))
    for address in order[:units - sum(parts.values())]:
        parts[address] += 1
    return {address: part * step for address, part in parts.items() if part}


def _refunds(company, amount, spent):
    """Unused confirmed payroll currency goes back to contributors, after consuming the earliest funding first."""
    left, found = amount, defaultdict(int)
    for one in _funds(company):
        used = min(spent, one.root_sats)
        spent -= used
        part = min(left, one.root_sats - used)
        found[one.refund_address] += part
        left -= part
        if not left:
            break
    return {address: sats for address, sats in found.items() if sats}


def _fee_need(outputs, evr_outputs, receivers):
    if not receivers:
        return 0
    transactions = max(1, -(-receivers // SENT_AT_ONCE), -(-len(outputs) // MAX_INPUTS_PER_COIN))
    return to_sats(fee_for(200 * transactions + 150 * (len(outputs) + len(evr_outputs) + 2 * transactions) + 90 * receivers))


def _term_budget(company, *, next_budget=False):
    """Return the agreed weekly budget (satoshis) and earnings-period length.

    The active terms were set before the period began. Next terms cannot reduce
    this period's allocation. A legacy company without a configured budget has
    no recurring payroll until it sets one; any previous reservations remain.
    """
    terms = (company.next_terms or company.terms) if next_budget else company.terms
    weekly = to_sats(Decimal(str(terms.get('weekly_payroll', '0'))))
    days = int(terms.get('days', WEEK_DAYS))
    return max(0, weekly), max(1, days)


def _reserve_target(weekly, step):
    return -(-weekly * RESERVE_DAYS // (WEEK_DAYS * step)) * step


def _allocation(weekly, days, available, step, *, final=False):
    """A period's budget, paced over 30 days when the reserve is short.

    Essential wages may draw down the runway; discretionary growth may not.
    An orderly closure has no future runway, but retains the agreed cap.
    """
    nominal = weekly * days // WEEK_DAYS
    if not final and available < _reserve_target(weekly, step):
        nominal = min(nominal, available * days // RESERVE_DAYS)
    return min(available, nominal) // step * step


def _available(company, outputs=None):
    coin = company.payroll_coin
    rows = _rows(company).filter(coin=coin)
    # All reserved, sent or confirmed amounts remain allocated. Actual UTXO
    # balance can lag reservations, so choose the lower of these two views.
    allocated = _sum(rows)
    funded = _sum(_funds(company), 'root_sats')
    if outputs is None:
        outputs = _outputs(company, coin)
    actual = sum(one.sats for one in outputs)
    return max(0, min(funded - allocated, actual - _sum(rows.filter(action=None))))


def _reserve_status(company, available, outputs, fees):
    weekly, days = _term_budget(company)
    next_weekly, next_days = _term_budget(company, next_budget=True)
    step = 10 ** (8 - (company.payroll_units if company.payroll_vault_id else company.units))
    # Protect the current AND any already announced future policy. Both are
    # independent of the company's EVR growth/dividend budget.
    target = _reserve_target(weekly, step)
    growth_target = max(target, _reserve_target(next_weekly, step))
    pending = _rows(company).filter(action=None, coin=company.payroll_coin) if company.payroll_vault_id else _rows(company).none()
    # A conservative fee forecast: at least one recipient, every present active
    # worker address, and all unpaid recipients. Existing claims get priority.
    active = company.jobs.filter(kind=Job.WORK, ended_at=None).values('user_id').distinct().count()
    receivers = max(1, active + pending.values('address').distinct().count())
    one_fee = _fee_need(outputs, fees, receivers) if growth_target else 0
    fee_target = max(-(-RESERVE_DAYS // days), -(-RESERVE_DAYS // next_days)) * one_fee if growth_target else 0
    if growth_target and pending.exists():
        fee_target = max(fee_target, one_fee)
    fee_held = sum(one.sats for one in fees)
    return {
        'weekly_budget': to_amount(weekly),
        'next_weekly_budget': to_amount(next_weekly),
        'term_budget': to_amount(weekly * days // WEEK_DAYS // step * step),
        'reserve_target': to_amount(target),
        'projected_wages': to_amount(_allocation(weekly, days, available, step)),
        'runway_days': str(Decimal(available * WEEK_DAYS // weekly)) if weekly else None,
        'fee_target': to_amount(fee_target),
        'reserve_shortfall': to_amount(max(0, growth_target - available)),
        'fee_shortfall': to_amount(max(0, fee_target - fee_held)),
        'growth_blocked': available < growth_target or fee_held < fee_target,
    }


def can_grow(company):
    """Do not fund discretionary buybacks while essential payroll is short."""
    try:
        weekly, _ = _term_budget(company)
        next_weekly, _ = _term_budget(company, next_budget=True)
        if not (weekly or next_weekly):
            return True
        if not company.payroll_vault_id:
            return False
        outputs = _outputs(company, company.payroll_coin)
        fees = _outputs(company, EVR)
        return not _reserve_status(company, _available(company, outputs), outputs, fees)['growth_blocked']
    except ChainError:
        return False


def plan(company, term, wages, is_last=False):
    """Return backed wage payout reservations and report, or None if final settlement must wait.

    Called before the earnings-day commit, which persists the term and every
    ordinary/payroll payout together; nothing is reserved twice.
    """
    if not company.payroll_vault_id:
        return [], {}
    if is_last and _waiting(company):
        return None
    coin = company.payroll_coin
    old = _rows(company).filter(coin=coin)
    spent = _sum(old)
    still_unallocated = max(0, _sum(_funds(company), 'root_sats') - spent)
    pending = old.filter(action=None)
    outputs = _outputs(company, coin)
    actual = max(0, sum(one.sats for one in outputs) - _sum(pending))
    # A closing fund must account for every confirmed contribution, not discard
    # a promise because the node is momentarily behind.
    if is_last and still_unallocated > actual:
        return None
    available = min(actual, still_unallocated)
    step = 10 ** (8 - company.payroll_units)
    weekly, days = _term_budget(company)
    worker = _split(_allocation(weekly, days, available, step, final=is_last), wages, step)
    wage_total = sum(worker.values())
    refunds = _refunds(company, available - wage_total, spent + wage_total) if is_last and available > wage_total else {}
    paid = wage_total + sum(refunds.values())
    if is_last and paid != available:
        return None
    if worker or refunds:
        fee_outputs = _outputs(company, EVR)
        receivers = len(set(worker) | set(refunds) | set(pending.values_list('address', flat=True)))
        if is_last and sum(one.sats for one in fee_outputs) < _fee_need(outputs, fee_outputs, receivers):
            return None
    # Once backed by confirmed wage currency, reserve the earned payroll even
    # if EVR fees are currently short. Fee-only top-ups can settle it later.
    payouts = [Payout(term=term, kind=kind, address=address, coin=coin, sats=sats, payroll=True)
               for kind, parts in ((Payout.WORKER, worker), (Payout.REFUND, refunds)) for address, sats in parts.items()]
    report = {'coin': coin, 'worker': str(wage_total), 'refund': str(sum(refunds.values())),
              'budget': str(weekly * days // WEEK_DAYS // step * step), 'reserve_target': str(_reserve_target(weekly, step)),
              'available_before': str(available), 'available_after': str(max(0, available - paid))}
    return payouts, report


def _party(company):
    vault = company.payroll_vault
    _network(company)
    if vault.network_mode != company.network_mode:
        raise ChainError('The payroll vault belongs to another network.')
    return Party(keys={vault.address: vault.wif}, change=vault.address)


def _send(company, coin):
    """One confirmed-input batch from the wage vault, including partial reservations."""
    unpaid = _rows(company).filter(coin=coin, action=None)
    ready = list(unpaid.values('address').annotate(total=Sum('sats')).order_by('address').values_list('address', 'total')[:SENT_AT_ONCE])
    if not ready:
        return False
    outputs = _outputs(company, coin)[:MAX_INPUTS_PER_COIN]
    capacity = sum(one.sats for one in outputs)
    if coin == EVR:
        capacity -= to_sats(fee_for(200 + 150 * len(outputs) + 34 * len(ready)))
    step = 1 if coin == EVR else 10 ** (8 - company.payroll_units)
    ready_amounts = {}
    for address, total in ready:
        part = min(total, max(0, capacity)) // step * step
        if part and (coin != EVR or part >= DUST):
            ready_amounts[address] = part
            capacity -= part
    if not ready_amounts:
        return False
    if coin != EVR:
        fees = _outputs(company, EVR)[:MAX_INPUTS_PER_COIN]
        if sum(one.sats for one in fees) < _fee_need(outputs, fees, len(ready_amounts)):
            return False
    payer = _party(company)
    build = AtomicTransaction(payer)
    for address, sats in ready_amounts.items():
        build.move(payer, address, coin, to_amount(sats))

    def record(action):
        _lock(company)
        if _waiting(company):
            raise ChainError('Another payroll transfer is still being confirmed.')
        for address, amount in ready_amounts.items():
            rows = list(unpaid.filter(address=address).order_by('pk'))
            if sum(one.sats for one in rows) < amount:
                raise ChainError('These wages have just been paid.')
            left = amount
            for one in rows:
                if not left:
                    break
                used = min(left, one.sats)
                if used == one.sats:
                    changed = Payout.objects.filter(pk=one.pk, action=None).update(action=action)
                else:
                    changed = Payout.objects.filter(pk=one.pk, action=None, sats=one.sats).update(sats=one.sats - used)
                    if changed:
                        Payout.objects.create(term=one.term, kind=one.kind, address=one.address, coin=coin,
                                              sats=used, action=action, payroll=True)
                if not changed:
                    raise ChainError('These wages have just been paid.')
                left -= used
    perform(company.founder, 'exchange_payout',
            f'{company.title} paid its payroll: {to_amount(sum(ready_amounts.values())).normalize():f} {coin}',
            build, record=record)
    return True


def _reserve_return(company, coin, amount, parts=None):
    if parts is None:
        address = public_address(company.founder, company.network_mode)
        parts = {address: amount} if address else {}
    term = company.company_terms.exclude(ended_at=None).first()
    if not parts or term is None:
        return False
    with transaction.atomic():
        _lock(company)
        if company.payroll_closed or _waiting(company) or _rows(company).filter(action=None).exists():
            return False
        Payout.objects.bulk_create([
            Payout(term=term, kind=Payout.REFUND, address=address, coin=coin, sats=sats, payroll=True)
            for address, sats in parts.items()
        ])
    return True


def _finish(company):
    """Return remaining fee reserves to contributors, and unsolicited wage currency to founder."""
    if company.status != Company.CLOSED or company.payroll_closed or _waiting(company) or _rows(company).filter(action=None).exists():
        return
    coin = company.payroll_coin
    root_outputs, fees = _outputs(company, coin), _outputs(company, EVR)[:MAX_INPUTS_PER_COIN]
    evr = sum(one.sats for one in fees)
    if root_outputs:
        amount = sum(one.sats for one in root_outputs)
        if evr >= _fee_need(root_outputs, fees, 1):
            _reserve_return(company, coin, amount)
        return
    # Share unused fees by the amount actually contributed. Tiny shares are
    # uneconomic on-chain and remain in the reserve for the other contributors.
    weights = {address: total for address, total in _funds(company).filter(evr_sats__gt=0)
               .values('refund_address').annotate(total=Sum('evr_sats')).values_list('refund_address', 'total')}
    if not weights:
        founder = public_address(company.founder, company.network_mode)
        if not founder and evr:
            return
        weights = {founder: 1} if founder else {}
    while weights:
        receivers = len(weights)
        # The estimate includes all chunks and fees. A single reservation can
        # be settled in batches by _send; the final dust is harmless.
        fee = to_sats(fee_for(200 * max(1, -(-receivers // SENT_AT_ONCE)) + 150 * len(fees) + 34 * receivers))
        parts = _split(max(0, evr - fee), weights, 1)
        eligible = {address: weight for address, weight in weights.items() if parts.get(address, 0) >= DUST}
        if eligible == weights:
            _reserve_return(company, EVR, sum(parts.values()), parts)
            return
        if not eligible:
            # If only small individual shares exist, don't leave a larger
            # spendable collective balance stranded: return it to the largest
            # contributor (ties by address).
            address = min(weights, key=lambda key: (-weights[key], key))
            if evr - to_sats(fee_for(200 + 150 * len(fees) + 34)) >= DUST:
                weights = {address: weights[address]}
                continue
        weights = eligible
    if not weights:
        # Any sub-fee/dust residue costs at least as much to send as it is worth.
        with transaction.atomic():
            _lock(company)
            if not _waiting(company) and not _rows(company).filter(action=None).exists():
                company.payroll_closed = True
                company.save(update_fields=['payroll_closed'])


def pay(company):
    """At most one wage-vault transfer until it is confirmed. Ordinary earnings keep going."""
    if not company.payroll_vault_id or company.payroll_closed or _waiting(company):
        return 0
    try:
        if _send(company, company.payroll_coin) or _send(company, EVR):
            return 1
        _finish(company)
    except ChainError as exc:
        # A refused payment's rows are released by the existing exchange_payout undo.
        logger.info('Payroll of company %s waits: %s', company.pk, exc)
    return 0


def shown(company):
    """The manager and workers see real deposits and what has been promised, not simulated wages."""
    if not company.payroll_vault_id:
        coin = _coin(company)
        return {'coin': coin, 'available': 0, 'owed': 0, 'evr': 0,
                **_reserve_status(company, 0, [], [])}
    coin = company.payroll_coin
    rows = _rows(company).filter(coin=coin)
    deposited = _sum(_funds(company), 'root_sats')
    owed = _sum(rows.filter(action=None))
    outputs = _outputs(company, coin)
    fee_outputs = _outputs(company, EVR)
    available = _available(company, outputs)
    return {
        'coin': coin, 'deposited': to_amount(deposited),
        'available': to_amount(available),
        'owed': to_amount(owed), 'evr': to_amount(sum(one.sats for one in fee_outputs)),
        **_reserve_status(company, available, outputs, fee_outputs),
        'paid': to_amount(_sum(rows.filter(action__status=ChainAction.STATUS_CONFIRMED, kind=Payout.WORKER))),
        'in_flight': to_amount(_sum(rows.filter(action__status__in=WAITING))),
        'pending': to_amount(_sum(company.wage_fundings.filter(action__status__in=WAITING), 'root_sats')),
        'closed': company.payroll_closed, 'vault': company.payroll_vault.address,
        'legacy_currency': coin != company.coin,
    }
