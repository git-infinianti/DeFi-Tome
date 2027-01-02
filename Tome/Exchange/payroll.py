"""A company's optional, real wage pool, separate from its stock and EVR earnings.

Managers contribute their own company currency and EVR for network fees. A
confirmed contribution is an earmarked pool for the upcoming earnings days,
never a guaranteed wage or a mint. Exact work points divide what is available.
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

from .models import Company, Payout, WageFunding

logger = logging.getLogger(__name__)
SENT_AT_ONCE = 400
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


def plan(company, term, wages, is_last=False):
    """Return backed wage payout reservations and report, or None if final settlement must wait.

    Called before the earnings-day commit, which persists the term and every
    ordinary/payroll payout together; nothing is reserved twice.
    """
    if not company.payroll_vault_id:
        return [], {}
    if _waiting(company):
        return None if is_last else ([], {})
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
    if wages:
        kind, parts = Payout.WORKER, _split(available, wages, step)
    elif is_last:
        kind, parts = Payout.REFUND, _refunds(company, available, spent)
    else:
        kind, parts = Payout.WORKER, {}
    if parts:
        fee_outputs = _outputs(company, EVR)
        receivers = len(set(parts) | set(pending.values_list('address', flat=True)))
        if sum(one.sats for one in fee_outputs) < _fee_need(outputs, fee_outputs, receivers):
            return None if is_last else ([], {})
    elif is_last and available:
        return None
    payouts = [Payout(term=term, kind=kind, address=address, coin=coin, sats=sats, payroll=True)
               for address, sats in parts.items()]
    report = {'coin': coin, 'worker': str(sum(parts.values()) if kind == Payout.WORKER else 0),
              'refund': str(sum(parts.values()) if kind == Payout.REFUND else 0)}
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
        return {'coin': coin, 'available': 0, 'owed': 0, 'evr': 0}
    coin = company.payroll_coin
    rows = _rows(company).filter(coin=coin)
    deposited = _sum(_funds(company), 'root_sats')
    owed = _sum(rows.filter(action=None))
    actual = sum(one.sats for one in _outputs(company, coin))
    return {
        'coin': coin, 'deposited': to_amount(deposited),
        'available': to_amount(max(0, min(deposited - _sum(rows), actual - owed))),
        'owed': to_amount(owed), 'evr': to_amount(sum(one.sats for one in _outputs(company, EVR))),
        'paid': to_amount(_sum(rows.filter(action__status=ChainAction.STATUS_CONFIRMED, kind=Payout.WORKER))),
        'in_flight': to_amount(_sum(rows.filter(action__status__in=WAITING))),
        'pending': to_amount(_sum(company.wage_fundings.filter(action__status__in=WAITING), 'root_sats')),
        'closed': company.payroll_closed, 'vault': company.payroll_vault.address,
        'legacy_currency': coin != company.coin,
    }
