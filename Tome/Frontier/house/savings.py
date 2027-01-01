"""Fixed-rate savings.

A desk is one address per coin. Savings and the interest promised on them are all at that
address before a certificate is issued, so a certificate can always be paid out. The
certificate is a one-of-a-kind asset, and whoever holds it at the end gets the money.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError
from django.utils import timezone

from Tome.rpc_client import get_current_network_mode
from Wallet.rpc import _resolve_burn_address

from Chain import elsewhere
from Chain.actions import perform, undo_for
from Chain.chain import (
    MAX_INPUTS_PER_COIN,
    AtomicTransaction,
    ChainError,
    call,
    coin_units,
    confirmations,
    new_vault,
    normalize_coin,
    parse_amount,
    round_down,
    spendable_outputs,
    to_amount,
    user_addresses,
    user_party,
    vault_party,
)
from Frontier.house.models import SavingsBond, SavingsDesk
from Chain.issuer import holds, new_name, publish_metadata, require_issuer, treasury_party
from Chain.models import ChainAction

# Days -> yearly rate in percent that a new desk starts with.
DEFAULT_RATES = {'30': '4.5', '90': '5.2', '180': '6.0', '365': '7.5'}
MAX_RATE = Decimal(100)
CERTIFICATE_PATTERN = '#BOND-{}'


def term_label(days):
    return '1 year' if int(days) == 365 else f'{days} days'


# ---------- Desks ----------

def read_rates(values):
    """Yearly rates someone typed, one for each length. values: days -> text."""
    rates = {}
    for days in DEFAULT_RATES:
        try:
            rate = Decimal(str(values.get(days) or '').strip())
        except InvalidOperation as exc:
            raise ChainError(f'The rate for {term_label(days)} must be a number.') from exc
        if not rate.is_finite() or not 0 < rate <= MAX_RATE or round(rate, 2) != rate:
            raise ChainError(
                f'The rate for {term_label(days)} must be more than 0 and at most {MAX_RATE}, with at most 2 decimal places.'
            )
        rates[days] = f'{rate:f}'
    return rates


def open_desk(user, coin, rates):
    """Start fixed-rate savings in one coin. Nothing happens on the network yet."""
    require_issuer()
    coin = normalize_coin(coin)
    rates = read_rates(rates)
    if SavingsDesk.objects.here().filter(coin=coin).exists():
        raise ChainError(f'There is already a savings desk for {coin}.')
    try:
        return SavingsDesk.objects.create(coin=coin, vault=new_vault(), rates=rates, opened_by=user)
    except IntegrityError as exc:
        raise ChainError(f'There is already a savings desk for {coin}.') from exc


def change_desk(desk, rates, is_open):
    """Set the rates of new certificates. Those already sold keep theirs."""
    desk.rates = read_rates(rates)
    desk.is_open = is_open
    desk.save(update_fields=['rates', 'is_open'])


def desk_funds(desk):
    """What the desk's address can spend in one transaction."""
    outputs = spendable_outputs([desk.vault.address], desk.coin)[:MAX_INPUTS_PER_COIN]
    return to_amount(sum(output.sats for output in outputs))


def promised(desk):
    """What the desk still has to pay out on all its certificates.

    A payout that the network does not know yet is still counted, because it could be
    refused, and then the certificate is due again.
    """
    if desk.elsewhere:
        return Decimal(desk.elsewhere.data['promised'])
    due = sum((bond.payout for bond in desk.bonds.filter(status=SavingsBond.STATUS_ACTIVE)), Decimal(0))
    leaving = desk.bonds.filter(
        status=SavingsBond.STATUS_REDEEMED, close_action__status__in=ChainAction.OPEN_STATUSES,
    ).select_related('close_action')
    return due + sum((bond.payout for bond in leaving if confirmations(bond.close_action.txid) is None), Decimal(0))


@dataclass(frozen=True)
class DeskState:
    """A desk as a page shows it. problem says why the network could not tell the rest."""

    desk: SavingsDesk
    interest_left: Decimal = Decimal(0)
    promised: Decimal = Decimal(0)
    step: str = ''
    problem: str = ''

    @property
    def terms(self):
        return [
            {'days': days, 'label': term_label(days), 'rate': self.desk.rates[days]}
            for days in DEFAULT_RATES if days in self.desk.rates
        ]


def desk_state(desk):
    try:
        due = promised(desk)
        return DeskState(
            desk, interest_left=max(desk_funds(desk) - due, Decimal(0)), promised=due,
            step=f'{Decimal(1).scaleb(-coin_units(desk.coin)):f}',
        )
    except ChainError as exc:
        return DeskState(desk, problem=str(exc))


def list_desks():
    """Every desk, also those on other copies of the site."""
    return [desk_state(desk) for desk in [*own_desks(), *elsewhere.desks()]]


def own_desks():
    return SavingsDesk.objects.here().select_related('vault')


def get_desk(ref):
    """A desk someone chose on a page."""
    if elsewhere.is_ref(ref):
        return elsewhere.desk_of(elsewhere.find(elsewhere.SharedItem.DESK, ref, 'This is not there any more, or its site has gone offline.'))
    desk = own_desks().filter(pk=ref if str(ref).isdecimal() else None).first()
    if desk is None:
        raise ChainError('Choose a coin.')
    return desk


def get_bond(ref):
    """A certificate someone chose on a page."""
    if elsewhere.is_ref(ref):
        item = elsewhere.find(elsewhere.SharedItem.BOND, ref, 'This was paid out already, or its site has gone offline.')
        bond = next(iter(elsewhere.bonds(pk=item.pk)), None)
    else:
        bond = SavingsBond.objects.select_related('desk__vault').filter(
            pk=ref if str(ref).isdecimal() else None, desk__network_mode=get_current_network_mode(),
        ).first()
    if bond is None:
        raise ChainError('Choose a certificate.')
    return bond


def fund_desk(user, desk, amount):
    """Give coins to a desk, from which it can promise interest."""
    amount = parse_amount(amount, desk.coin)
    summary = f'Gave {amount:f} {desk.coin} to the interest fund'
    if desk.elsewhere:
        return elsewhere.ask(
            user, desk.elsewhere, 'savings_fund', {'amount': amount}, summary=summary, gives={desk.coin: amount}, gets={},
        )
    payer = user_party(user)
    build = AtomicTransaction(payer)
    build.move(payer, desk.vault.address, desk.coin, amount)
    return perform(user, 'savings_fund', summary, build)


# ---------- Saving ----------

@dataclass(frozen=True)
class BondQuote:
    principal: Decimal
    days: int
    rate: Decimal
    interest: Decimal
    matures_at: datetime
    # What the desk's address held when this was worked out.
    funds: Decimal

    @property
    def payout(self):
        return self.principal + self.interest


def interest_for(principal, rate, days, coin):
    return round_down(principal * rate * days / 36500, coin)


def quote_bond(desk, amount, days):
    """What saving this much for this long pays, if the desk can promise it today."""
    if not desk.is_open:
        raise ChainError(f'New {desk.coin} certificates are not on sale at the moment.')
    if str(days) not in desk.rates:
        raise ChainError('Choose one of the lengths of time on the list.')
    days, rate = int(days), Decimal(desk.rates[str(days)])
    principal = parse_amount(amount, desk.coin)
    interest = interest_for(principal, rate, days, desk.coin)
    if interest <= 0:
        raise ChainError(f'That is too little {desk.coin} to earn any interest. Save more, or for longer.')
    # Promises first: a payout made in between then only makes this too careful.
    due = promised(desk)
    funds = desk_funds(desk)
    # The savings themselves are handed over in full, so only the interest has to be there.
    if due + interest > funds:
        raise ChainError(
            f'The {desk.coin} interest fund is too small to promise you that. '
            'Interest is only promised when it is already there. Save less, choose a shorter time, or try again later.'
        )
    return BondQuote(
        principal=principal, days=days, rate=rate, interest=interest, funds=funds,
        matures_at=timezone.now().replace(microsecond=0) + timedelta(days=days),
    )


def buy_bond(user, desk, amount, days, min_rate=0):
    """Hand over savings and get a certificate for them and the interest, in one step."""
    quote = quote_bond(desk, amount, days)
    if quote.rate < Decimal(min_rate):
        raise ChainError(f'The rate has dropped to {quote.rate:f}% a year. Look at the new numbers first.')
    summary = f'Saved {quote.principal:f} {desk.coin} for {term_label(quote.days)}'
    if desk.elsewhere:
        return elsewhere.ask(
            user, desk.elsewhere, 'savings_buy',
            {'amount': quote.principal, 'days': str(quote.days), 'least_rate': Decimal(min_rate) or quote.rate},
            summary=summary, gives={desk.coin: quote.principal}, gets={}, ticket='#BOND-',
        )
    issuer = require_issuer()
    certificate = new_name(issuer, CERTIFICATE_PATTERN)
    cid = publish_metadata(
        certificate, name=f'{desk.coin} savings certificate', type='Savings certificate', kind='unique',
        use='A fixed savings deposit in the Counting House of Quib Frontier. Whoever holds it is paid when it is due.',
        description=(
            f'Whoever holds this certificate on or after {quote.matures_at:%B %d, %Y %H:%M} UTC is paid '
            f'{quote.payout:f} {desk.coin} in exchange for it.'
        ),
        terms={
            'coin': desk.coin,
            'principal': f'{quote.principal:f}',
            'yearly_rate_percent': f'{quote.rate:f}',
            'interest': f'{quote.interest:f}',
            'payout': f'{quote.payout:f}',
            'start': (quote.matures_at - timedelta(days=quote.days)).isoformat(),
            'maturity': quote.matures_at.isoformat(),
            'vault': desk.vault.address,
            'paid_to': 'The holder of this certificate, who gives it up in the same transaction',
        },
    )
    buyer, vault = user_party(user), vault_party(desk.vault)
    build = AtomicTransaction(buyer)
    build.move(buyer, desk.vault.address, desk.coin, quote.principal)
    # Spending all the funds that were counted makes the network refuse a second
    # certificate that was promised the same interest.
    build.move(vault, desk.vault.address, desk.coin, quote.funds)
    build.issue_asset('unique', certificate, buyer.change, metadata_cid=cid, owner=treasury_party(issuer))

    def record(action):
        if promised(desk) + quote.interest > quote.funds:
            raise ChainError('Someone else was just ahead of you, so the numbers changed. Look again and retry.')
        SavingsBond.objects.create(
            desk=desk, buyer=user, certificate_asset=certificate, principal=quote.principal, interest=quote.interest,
            rate=quote.rate, term_days=quote.days, matures_at=quote.matures_at, metadata_cid=cid, open_action=action,
        )
    return perform(user, 'savings_buy', summary, build, record=record)


@undo_for('savings_buy')
def _undo_buy(action):
    SavingsBond.objects.filter(open_action=action).update(status=SavingsBond.STATUS_FAILED)


# ---------- Paying out ----------

def certificates_of(user):
    """Unpaid certificates in someone's wallet, whoever bought them."""
    names = {
        name
        for address in user_addresses(user)
        for name in call('listassetbalancesbyaddress', address) or {}
        if CERTIFICATE_PATTERN.format('') in name
    }
    own = SavingsBond.objects.filter(
        desk__network_mode=get_current_network_mode(), certificate_asset__in=names, status=SavingsBond.STATUS_ACTIVE,
    ).select_related('desk').order_by('matures_at', 'id')
    return sorted([*own, *elsewhere.bonds(key__in=names)], key=lambda bond: bond.matures_at)


def redeem_bond(user, bond):
    """Swap a certificate that is due for the savings and the interest."""
    if bond.status != SavingsBond.STATUS_ACTIVE:
        raise ChainError('This certificate has already been paid out.' if bond.status == SavingsBond.STATUS_REDEEMED
                            else 'This certificate was never issued, so there is nothing to pay out.')
    if not holds(user_addresses(user), bond.certificate_asset):
        raise ChainError('This certificate is not in your wallet. Only the person who holds it can be paid.')
    if timezone.now() < bond.matures_at:
        raise ChainError(
            f'This certificate pays out from {bond.matures_at:%B %d, %Y %H:%M} UTC. '
            'If you need the money sooner, you can sell or swap the certificate.'
        )
    desk = bond.desk
    summary = f'Paid out {bond.payout.normalize():f} {desk.coin} from savings'
    if bond.elsewhere:
        return elsewhere.ask(
            user, bond.elsewhere, 'savings_redeem', {}, summary=summary,
            gives={bond.certificate_asset: Decimal(1)}, gets={desk.coin: bond.payout},
        )
    holder = user_party(user)
    build = AtomicTransaction(holder)
    build.move(holder, _resolve_burn_address('global_burn_address'), bond.certificate_asset, 1)
    build.move(vault_party(desk.vault), holder.change, desk.coin, bond.payout)

    def record(action):
        changed = SavingsBond.objects.filter(pk=bond.pk, status=SavingsBond.STATUS_ACTIVE).update(
            status=SavingsBond.STATUS_REDEEMED, close_action=action,
        )
        if not changed:
            raise ChainError('This certificate has already been paid out.')
    return perform(user, 'savings_redeem', summary, build, record=record)


@undo_for('savings_redeem')
def _undo_redeem(action):
    SavingsBond.objects.filter(close_action=action).update(status=SavingsBond.STATUS_ACTIVE, close_action=None)
