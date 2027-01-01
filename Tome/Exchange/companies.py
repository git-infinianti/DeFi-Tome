"""Founding and running a company, and what only the owner of its coin can do.

Two things are kept apart. The coin belongs to whoever has its administrator token (COIN!), which nobody can take from them. The
company in the game is run by its manager: the founder, or whoever has more than half of the coins (earnings.settle_control).
"""
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from Listings.dec_views import _can_manage_dec_admin
from Listings.models import TradingPair
from Practice.actions import perform, undo_for
from Practice.chain import (
    EVR,
    AtomicTransaction,
    PracticeError,
    balance,
    call,
    coin_data,
    held_coins,
    new_vault,
    normalize_coin,
    parse_amount,
    user_addresses,
    user_party,
)
from Practice.models import ChainAction
from Quibloom.coin import MAX_SUPPLY, _is_making_more, _with_new_supply, is_reissuable
from Quibloom.models import Garden
from Tome.rpc_client import get_current_network_mode
from Wallet.addresses import public_address
from Wallet.models import WalletAddress

from . import earnings, rules
from .models import Ballot, Company, Handover, Job
from .notices import tell


# ---------- Whose coin it is ----------

def owns_coin(user, coin):
    """Whether the administrator token of a coin is in somebody's wallet."""
    addresses = user_addresses(user)
    return bool(addresses) and balance(addresses, f'{coin}!') >= 1


def is_of_this_site(coin):
    """Whether the site made it for a game and keeps its administrator token."""
    holders = [address for address, amount in (call('listaddressesbyasset', f'{coin}!') or {}).items() if amount]
    return WalletAddress.objects.filter(address__in=holders, wallet__user__username='system', network_mode=get_current_network_mode()).exists()


def may_found(user, coin):
    return owns_coin(user, coin) or (_can_manage_dec_admin(user) and is_of_this_site(coin))


def coins_to_found(user):
    """The coins in somebody's wallet that they could start a company for. Those of the site's games too, for admins."""
    addresses = user_addresses(user)
    taken = set(Company.objects.here().exclude(status=Company.CLOSED).values_list('coin', flat=True))
    tokens = {
        entry['assetName'][:-1] for entry in (call('getaddressbalance', {'addresses': addresses}, True) if addresses else ())
        if entry['balance'] > 0 and entry['assetName'].endswith('!')
    }
    if _can_manage_dec_admin(user):
        tokens |= {coin for coin in _game_coins() if coin not in tokens and is_of_this_site(coin)}
    return sorted(coin for coin in tokens - taken if not any(mark in coin for mark in '#~$'))


def _game_coins():
    from Frontier.models import Ware
    from Lucky.models import District, House
    network = get_current_network_mode()
    return {
        *Garden.objects.here().values_list('coin', flat=True), *House.objects.filter(network_mode=network).values_list('coin', flat=True),
        *Ware.objects.filter(land__network_mode=network).values_list('asset', flat=True),
    }


def used_in(company):
    """The games of this site where the coin already has a purpose: [(name, kind, number)]."""
    from Frontier.models import Land
    from Lucky.models import District, House
    here = {'network_mode': company.network_mode}
    return [
        *((one.title, 'quibloom', one.pk) for one in Garden.objects.filter(coin=company.coin, status=Garden.STATUS_OPEN, **here)),
        *((one.title, 'lucky', one.pk) for one in House.objects.filter(coin=company.coin, status=House.STATUS_OPEN, **here)),
        *((one.title, 'frontier', one.pk) for one in Land.objects.filter(ware__asset=company.coin, status=Land.STATUS_OPEN, **here).distinct()),
        # A casino that is the night district of a town, where chips of this coin move straight between the two.
        *((f'the night district of {one.land.title}', 'district', one.house_id) for one in District.objects.filter(
            house__coin=company.coin, house__status=House.STATUS_OPEN, is_open=True, house__network_mode=company.network_mode,
        ).select_related('land')),
    ]


# ---------- Founding ----------

def _read_text(title, about):
    title, about = ' '.join(str(title or '').split()), ' '.join(str(about or '').split())
    if not 3 <= len(title) <= 60 or not title.isprintable():
        raise PracticeError('Give the company a name of 3 to 60 letters.')
    if len(about) > 280 or not about.isprintable() and about:
        raise PracticeError('Describe the company in at most 280 letters.')
    return title, about


def found(user, coin, title, about, trade, terms):
    """Start a company around a coin. Costs nothing on the network. Only its creator can."""
    coin = normalize_coin(coin)
    if coin == EVR:
        raise PracticeError('Nobody owns EVR, so it can have no company.')
    title, about = _read_text(title, about)
    if trade not in dict(Company.TRADES):
        raise PracticeError('Choose what its quibs do.')
    if not may_found(user, coin):
        raise PracticeError(f'Only the creator of {coin} can start its company. The administrator token {coin}! has to be in your wallet.')
    units = int(coin_data(coin).get('units') or 0)
    company = Company(
        coin=coin, units=units, title=title, about=about, trade=trade, founder=user, manager=user, vault=new_vault(),
    )
    terms = {key: terms.get(key, '') for key in (one.key for one in rules.TERMS)}
    if not str(terms['lunch']).strip():
        terms['lunch'] = rules.suggested_lunch(earnings.last_price(company), units)
    company.terms = rules.read_terms(terms, units)
    first = earnings.new_term(company, timezone.now(), 1)
    try:
        with transaction.atomic():
            company.save()
            first.company = company
            first.save()
            _open_market(user, company)
    except IntegrityError as exc:
        raise PracticeError(f'{coin} has a company already.') from exc
    return company


def _open_market(user, company):
    """The coin is traded in the market of the site and nowhere else, so there has to be one. One that an admin closed stays closed."""
    from Listings.views import _market_instrument_type
    TradingPair.objects.get_or_create(
        network_mode=company.network_mode, base_token=company.coin, quote_token=EVR,
        defaults={'instrument_type': _market_instrument_type(company.coin), 'created_by': user, 'is_active': True},
    )


# ---------- Running ----------

def _require_manager(user, company):
    if user.pk != company.manager_id:
        raise PracticeError('Only whoever runs this company can do that.')
    if company.status != Company.OPEN:
        raise PracticeError('This company is closing.')


def change(user, company, about, terms):
    """New terms start after the next earnings day, so that nobody's change halfway."""
    _require_manager(user, company)
    _title, about = _read_text(company.title, about)
    terms = rules.read_terms(terms, company.units)
    Company.objects.filter(pk=company.pk).update(about=about, next_terms=terms if terms != company.terms else {})


def close_down(user, company):
    """Only the founder. Everything earned until then is paid out on the next earnings day."""
    if user.pk != company.founder_id:
        raise PracticeError('Only the founder can close the company.')
    if not Company.objects.filter(pk=company.pk, status=Company.OPEN).update(status=Company.CLOSING):
        raise PracticeError('This company is closing already.')


def step_down(user, company):
    """Whoever took a company over gives it back to its founder."""
    if user.pk != company.manager_id or user.pk == company.founder_id:
        raise PracticeError('Only somebody who took this company over can give it back.')
    Company.objects.filter(pk=company.pk).update(manager=company.founder, stepped_down=user, next_terms={})
    tell(company, [company.founder_id], f'back-{timezone.now():%Y%m%d%H%M%S}', f'You run {company.title} again. Whoever had taken it over gave it back.', urgent=True)


def step_up(user, company):
    """The same person wants it after all. The next earnings day decides, as for everybody."""
    if user.pk != company.stepped_down_id:
        raise PracticeError('You have not given this company back.')
    Company.objects.filter(pk=company.pk).update(stepped_down=None)


def can_claim(user, company):
    """Whether the coin came to somebody in another way, such as a swap for its administrator token."""
    return company.status == Company.OPEN and user.pk != company.founder_id and owns_coin(user, company.coin)


def claim(user, company):
    """Whoever owns the coin now becomes the founder of its company."""
    if not can_claim(user, company):
        raise PracticeError(f'Only whoever has the administrator token {company.coin}! can do that.')
    old = company.founder_id
    manager = {'manager': user, 'next_terms': {}} if company.manager_id == old else {}
    if not Company.objects.filter(pk=company.pk, founder=old).update(founder=user, **manager):
        raise PracticeError('This was just changed. Look again.')
    tell(company, [old], f'claim-{timezone.now():%Y%m%d%H%M%S}', f'{company.coin} has a new owner, who is the founder of {company.title} from now on.', urgent=True)


def heir(company):
    """The user with more than half of the coins, to whom the owner can hand over the coin itself. None when there is none."""
    top = company.largest
    if not top.get('has_most') or not top.get('user') or top['user'] == company.founder_id:
        return None
    from django.contrib.auth import get_user_model
    return get_user_model().objects.filter(pk=top['user'], is_active=True).first()


def hand_over(user, company, address, typed):
    """Give the administrator token of the coin away, for good. address: the one that the owner was shown."""
    if user.pk != company.founder_id:
        raise PracticeError('Only the founder can hand the coin over.')
    new = heir(company)
    if new is None or public_address(new, company.network_mode) != address:
        raise PracticeError('Somebody else has the most coins now, or nobody has more than half. Look again.')
    if str(typed or '').strip().upper() != company.coin:
        raise PracticeError(f'Type {company.coin} to confirm. This can\'t be undone.')
    if not owns_coin(user, company.coin):
        raise PracticeError(f'The administrator token {company.coin}! is not in your wallet, so you can\'t hand it over.')
    payer = user_party(user)
    build = AtomicTransaction(payer)
    build.move(payer, address, f'{company.coin}!', 1)

    def record(action):
        changed = Company.objects.filter(pk=company.pk, founder=user).update(founder=new, manager=new, stepped_down=None, **({} if company.manager_id == new.pk else {'next_terms': {}}))
        if not changed:
            raise PracticeError('This was just handed over.')
        Handover.objects.create(company=company, old=user, new=new, action=action)
    action = perform(user, 'exchange_handover', f'Handed over {company.coin}! to {address}', build, record=record)
    tell(company, [new.pk], f'heir-{action.pk}', (
        f'{company.coin} is yours now. Its creator handed you the administrator token {company.coin}!, and you are the founder of {company.title} from now on.'
    ), urgent=True)
    return action


@undo_for('exchange_handover')
def _undo_hand_over(action):
    past = Handover.objects.get(action=action)
    Company.objects.filter(pk=past.company_id, founder=past.new).update(founder=past.old, manager=past.old)
    past.delete()


# ---------- More of the coin ----------

def why_not_more(user, company, supply):
    """Why somebody can't make more of the coin, or ''."""
    if not is_reissuable(company.coin):
        return 'Its supply is fixed. Nobody can ever make more.'
    if not owns_coin(user, company.coin):
        return f'Only whoever has the administrator token {company.coin}! in a wallet can make more.'
    if supply >= MAX_SUPPLY:
        return 'There are as many as Evrmore allows.'
    return ''


def make_more(user, company, amount, typed):
    """The owner of the coin makes more of it for themselves. Every shareholder is told, because their part gets smaller."""
    data = coin_data(company.coin)
    supply = Decimal(str(data['amount']))
    if why := why_not_more(user, company, supply):
        raise PracticeError(why)
    amount = parse_amount(amount, company.coin)
    if supply + amount > MAX_SUPPLY:
        raise PracticeError(f'There can be at most {MAX_SUPPLY:,} of a coin.')
    if str(typed or '').strip().upper() != company.coin:
        raise PracticeError(f'Type {company.coin} to confirm. This can\'t be undone.')
    if _is_making_more(company.coin) or _under_way(company.coin).exists():
        raise PracticeError('More are being made right now. Wait for the next block.')
    holders = {holder for _address, holder, _sats in earnings.people(earnings.shareholders(company))}
    payer = user_party(user)
    cid = _with_new_supply(data, supply + amount, True)
    build = AtomicTransaction(payer)
    build.reissue_asset(company.coin, payer.change, amount, owner=payer, metadata_cid=cid, reissuable=True)

    def record(action):
        if _under_way(company.coin).exclude(pk=action.pk).exists():
            raise PracticeError('Someone was just ahead of you. Look again and retry.')
        if cid:
            Garden.objects.here().filter(coin=company.coin).exclude(metadata_cid='').update(metadata_cid=cid)
    plain = f'{amount.normalize():f}'
    action = perform(user, 'exchange_more', f'Made {plain} more {company.coin}', build, record=record, details={
        'coin': company.coin, 'amount': plain, 'metadata_cid': cid, 'metadata_before': data.get('ipfs_hash') or '',
    })
    part = (amount * 100 / supply).quantize(Decimal('0.01')) if supply else Decimal(100)
    tell(company, holders - {user.pk, None}, f'more-{action.pk}', (
        f'{plain} more {company.coin} were made, {part.normalize():f}% on top of what there was. Everybody else\'s part of {company.title} got smaller by that.'
    ))
    return action


@undo_for('exchange_more')
def _undo_more(action):
    if action.details['metadata_cid']:
        Garden.objects.filter(
            network_mode=action.network_mode, coin=action.details['coin'], metadata_cid=action.details['metadata_cid'],
        ).update(metadata_cid=action.details['metadata_before'])


def _under_way(coin):
    return ChainAction.objects.here().filter(kind='exchange_more', status__in=ChainAction.OPEN_STATUSES, details__coin=coin)


# ---------- Votes ----------

def vote(user, company, growth_percent, chief):
    """What a shareholder wants. How much it counts is looked up on the earnings day."""
    if not company.is_running:
        raise PracticeError('This company is closed.')
    if str(growth_percent) not in ('0', '25', '50', '75', '100'):
        raise PracticeError('Choose how much should go into growth.')
    if not any(name == company.coin for name, _amount in held_coins(user)):
        raise PracticeError(f'Only shareholders vote. Have some {company.coin} in your wallet first.')
    job = company.jobs.filter(ended_at=None, kind=Job.WORK, quib_id=chief if str(chief).isdecimal() else None).first()
    if chief and job is None:
        raise PracticeError('That quib does not work here any more.')
    return Ballot.objects.update_or_create(company=company, user=user, defaults={'growth_percent': int(growth_percent), 'chief': job and job.quib})
