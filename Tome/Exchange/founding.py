"""Starting a company: with a new coin made for it, or with a coin that somebody made before.

Either way it costs a founding fee in EVR, paid in the same transaction that writes the details of the company into the coin's
metadata (Evrmore's asset metadata, see Media/asset_metadata.py). That is why only a coin that more can be made of can have a
company: Evrmore lets its metadata change only when it is reissued. A new coin is issued under the site's main asset, with its
whole first supply and its administrator token going to the founder, and it stays reissuable. For a coin made before, the
founder, or the site for a coin of its games, reissues none of it, and only the metadata changes.

The founder pays everything: the fee, what Evrmore burns for a new coin or a change, and the network fee. Change goes back to them.
"""
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from Chain import asset_guide
from Media.asset_metadata import build_asset_metadata, fetch_metadata_json, store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Chain import ledger
from Chain.actions import perform, undo_for
from Chain.chain import (
    CHANGE_COST,
    EVR,
    ISSUE_COSTS,
    AtomicTransaction,
    ChainError,
    balance,
    call,
    coin_data,
    new_vault,
    normalize_coin,
    to_amount,
    user_party,
    vault_party,
)
from Chain.issuer import METADATA_VERSION, get_issuer, require_issuer, treasury_party
from Chain.models import ChainAction
from Quibloom.coin import COIN_NAME, MAX_SUPPLY, _whole
from Quibloom.models import Garden
from Tome.rpc_client import get_current_network_mode
from Wallet.models import WalletAddress
from Wallet.rpc import tolls_work

from . import earnings, rules
from .models import Company
from .notices import tell

KIND = 'exchange_found'
AGREEMENT = 'company coin'


# ---------- What it costs ----------

def fee():
    """The founding fee in EVR, for the site."""
    return Decimal(str(settings.EXCHANGE_FOUNDING_FEE_EVR or 0))


def fee_address():
    """Where the founding fee goes: the address set for this network, or the site's address that holds its main asset."""
    network = get_current_network_mode()
    address = str(getattr(settings, f'EXCHANGE_FOUNDING_FEE_ADDRESS_{network.upper()}', '') or '').strip()
    if address:
        return address
    issuer = get_issuer()
    if issuer is None:
        raise ChainError('Starting a company is not possible yet. A site admin has to set up the site\'s main asset first.')
    return issuer.treasury.address


def network_cost(is_new):
    """What Evrmore burns: for a new coin, or for a change to the metadata of one that exists."""
    if is_new:
        return to_amount(ISSUE_COSTS['sub'][1])
    return to_amount(CHANGE_COST if tolls_work() else ISSUE_COSTS['reissue'][1])


def costs():
    """For the page: the fee, and what Evrmore burns each way. The network fee comes on top."""
    return {'fee': fee(), 'new_cost': network_cost(True), 'change_cost': network_cost(False)}


# ---------- Which coins ----------

def confirmed_root():
    issuer = get_issuer()
    if issuer and (issuer.action is None or issuer.action.status == ChainAction.STATUS_CONFIRMED):
        return issuer.root_name
    return None


def is_remintable(coin):
    """Whether Evrmore allows more of a coin to be made, and with that new metadata."""
    return coin != EVR and bool(int(coin_data(coin).get('reissuable') or 0))


def why_not_coin(coin):
    """Why a coin can't have a company, or ''."""
    if coin == EVR:
        return 'Nobody owns EVR, so it can have no company.'
    if coin == confirmed_root():
        return f'{coin} is the currency of the Counting House, not a company share coin.'
    if not is_remintable(coin):
        return (
            f'The supply of {coin} is fixed for good, so its metadata can never change and the details of a company can\'t be '
            'written into it. Only a coin that more can be made of can have a company.'
        )
    return ''


def setting_up(company):
    """Whether the transaction that started a company is not in a block yet."""
    return ChainAction.objects.filter(kind=KIND, status__in=ChainAction.OPEN_STATUSES, details__company=company.pk).exists()


# ---------- Founding ----------

def read_text(title, about):
    title, about = ' '.join(str(title or '').split()), ' '.join(str(about or '').split())
    if not 3 <= len(title) <= 60 or not title.isprintable():
        raise ChainError('Give the company a name of 3 to 60 letters.')
    if len(about) > 280 or not about.isprintable() and about:
        raise ChainError('Describe the company in at most 280 letters.')
    return title, about


def read_new_coin(issuer, name, supply, units):
    """The full name, the supply and the decimal places of a coin that does not exist yet."""
    name = str(name or '').strip().upper()
    if not COIN_NAME.fullmatch(name) or name.endswith('_') or '__' in name:
        raise ChainError('For the name of the coin, use 2 to 13 letters, numbers and single underscores, starting with a letter.')
    supply = _whole(supply, 'The number of coins', 1, MAX_SUPPLY)
    units = _whole(units, 'The number of decimal places', 0, 8)
    coin = f'{issuer.root_name}/{name}'
    if call('getassetdata', coin):
        raise ChainError(f'{coin} already exists. Choose another name.')
    return coin, supply, units


def _company(user, coin, units, title, about, trade, terms):
    """A company that is not saved yet, with its first term, once everything typed is right."""
    title, about = read_text(title, about)
    if trade not in dict(Company.TRADES):
        raise ChainError('Choose what its quibs do.')
    if Company.objects.here().filter(coin=coin).exclude(status=Company.CLOSED).exists():
        raise ChainError(f'{coin} has a company already.')
    company = Company(coin=coin, units=units, title=title, about=about, trade=trade, founder=user, manager=user, vault=new_vault())
    _take_over_control(company)
    terms = {key: terms.get(key, '') for key in (one.key for one in rules.TERMS)}
    if not str(terms['lunch']).strip():
        terms['lunch'] = rules.suggested_lunch(earnings.last_price(company), units)
    company.terms = rules.read_terms(terms, units)
    return company, earnings.new_term(company, timezone.now(), 1)


def _take_over_control(company):
    """Who runs a company from its first day: whoever has more than half of the coins already, as on any earnings day.

    So a founder who closed a company that was taken over, or any creator whose coin is mostly in somebody else's hands, does not
    get it back by starting again. Nothing for a new coin, which is all the founder's.
    """
    if not call('getassetdata', company.coin):
        return
    held, everything = earnings._holders(company)
    top = earnings.largest(earnings.people(held), everything)
    company.largest = top
    boss = top.get('user') if top.get('has_most') else None
    if boss and boss != company.founder_id:
        company.manager_id = boss


def _payer(user):
    payer = user_party(user)
    if None in payer.keys.values():
        raise ChainError('Start a company with a wallet of this site. On your own site you can start one there.')
    return payer


def company_details(company):
    """What the metadata of the coin says about its company."""
    return {
        'exchange': 'Quib Exchange',
        'name': company.title,
        'about': company.about,
        'trade': dict(Company.TRADES)[company.trade],
        'vault': company.vault.address,
        'terms': company.terms,
        'shares': 'There is no share asset. Whoever holds this coin is a shareholder, and it trades in the market of the site.',
        'control': (
            'Whoever has more than half of the coins in people\'s hands, and at least 20% of all there are, runs the company. '
            'The founder can close it only while nobody else does. Growth buys from each holder at most their part of the coins.'
        ),
        **({'town': town_details(company.town)} if company.town_id else {}),
    }


def town_details(land):
    """The town whose coin it is, as its own coin's metadata names it: so anybody can check that the company and the town agree."""
    return {
        'name': land.title, 'pot': land.pot.address, 'rules_hash': land.rules_hash,
        'why': 'The coin of this town of Quib Frontier. What lies in the town counts for no dividend and no vote: only coins in people\'s hands do.',
    }


def found_new(user, name, supply, units, title, about, trade, terms):
    """Start a company with a new coin, all of which goes to the founder. Returns the Company."""
    issuer = require_issuer()
    coin, supply, units = read_new_coin(issuer, name, supply, units)
    company, first = _company(user, coin, units, title, about, trade, terms)
    payer = _payer(user)
    details = {'name': company.title, 'type': 'Tokens', 'description': company.about or (
        f'The coin of {company.title}, a company in Quib Exchange. Whoever holds it is a shareholder, and earns from its trades.'
    )}
    try:
        metadata = build_asset_metadata(coin, details)
    except ValueError as exc:
        raise ChainError(str(exc)) from exc
    cid = _store({**metadata, 'practice': {
        'version': METADATA_VERSION, 'network': get_current_network_mode(), 'agreement': AGREEMENT,
        'supply': f'{supply}', 'more_can_be_made': True,
        'making_more': 'Whoever holds the owner token of this coin can make more of it.',
        'start': 'The whole first supply went to the founder of the company, who paid for it.',
        'company': company_details(company),
    }})
    build = AtomicTransaction(payer)
    _pay_fee(build, payer)
    build.issue_asset(
        'sub', coin, payer.change, quantity=supply, units=units, metadata_cid=cid, owner=treasury_party(issuer), reissuable=True,
    )
    minted = ledger.prepare(
        ledger.MINT, coin=coin, amount=supply, place='exchange', by=payer.change,
        what=f'Made the first {supply} {coin} for the founder of {company.title}', facts={'metadata': cid},
    )
    return _send(user, company, first, build, f'Started {company.title} with the new coin {coin}', cid, '', minted=minted)


def found_existing(user, coin, title, about, trade, terms, may_found, town_of=lambda coin: None):
    """Start a company with a coin that exists, and write its details into the coin's metadata. Returns the Company.

    may_found: whether user may start one for this coin (companies.may_found). town_of: the open town whose coin it is, or None
    (companies.town_of). The company of a town has the town in its metadata, with the hash of its rules.
    """
    coin = normalize_coin(coin)
    if coin == EVR:
        raise ChainError('Nobody owns EVR, so it can have no company.')
    if coin == confirmed_root():
        raise ChainError(f'{coin} is the currency of the Counting House, not a company share coin.')
    if not may_found(user, coin):
        raise ChainError(f'Only the creator of {coin} can start its company. The administrator token {coin}! has to be in your wallet.')
    if why := why_not_coin(coin):
        raise ChainError(why)
    data = coin_data(coin)
    company, first = _company(user, coin, int(data.get('units') or 0), title, about, trade, terms)
    company.town = town_of(coin)
    if company.town_id:
        first.season = earnings.company_season(company, first.started_at)
    payer = _payer(user)
    owner = _owner(payer, coin)
    before = data.get('ipfs_hash') or ''
    cid = _store(_merged(coin, before, company))
    build = AtomicTransaction(payer)
    _pay_fee(build, payer)
    build.reissue_asset(coin, owner.change, 0, owner=owner, metadata_cid=cid, reissuable=True)
    return _send(user, company, first, build, f'Started {company.title} for {coin}', cid, before)


def _pay_fee(build, payer):
    if fee():
        build.move(payer, fee_address(), EVR, fee())


def _owner(payer, coin):
    """Who holds the administrator token: the founder, or else the site for a coin of its games."""
    token = f'{coin}!'
    if balance(payer.addresses, token) >= 1:
        return payer
    holders = [address for address, amount in (call('listaddressesbyasset', token) or {}).items() if amount]
    held = WalletAddress.objects.filter(address__in=holders, wallet__user__username='system', network_mode=get_current_network_mode()).first()
    if held is None:
        raise ChainError(f'The administrator token {token} is not in a wallet of this site.')
    return vault_party(held)


def _merged(coin, before, company):
    """The metadata that the coin has, with the company in it. A coin without any gets the fields of the specification."""
    if before:
        try:
            metadata = fetch_metadata_json(before)
        except ValueError as exc:
            raise ChainError(
                f'The details that {coin} has now could not be read from file storage (IPFS), and they have to stay. '
                'Nothing was sent. Try again later.'
            ) from exc
        if not isinstance(metadata, dict):
            metadata = {}
    else:
        try:
            metadata = build_asset_metadata(coin, {'name': company.title, 'type': 'Tokens', **({'description': company.about} if company.about else {})})
        except ValueError as exc:
            raise ChainError(str(exc)) from exc
    terms = metadata.get('practice') if isinstance(metadata.get('practice'), dict) else {}
    return {**metadata, 'practice': {
        'version': METADATA_VERSION, 'network': get_current_network_mode(), 'agreement': AGREEMENT, **terms,
        'company': company_details(company),
    }}


def _store(metadata):
    try:
        return store_asset_metadata(asset_guide.finish(metadata, 'sub', (
            'The coin of a company on the Quib Exchange of Quib Frontier. It trades on the ordinary market of the site; the company '
            'earns from a fee on those trades and pays its holders.'
        ), game=asset_guide.FRONTIER, proof='"practice" holds the agreement of the company and its details.', strict=False))
    except StorageUnavailable as exc:
        raise ChainError(
            'The details of the company could not be written into the coin, because file storage (IPFS) is off. '
            'Nothing was sent. Try again later.'
        ) from exc


def _send(user, company, first, build, summary, cid, before, minted=None):
    def record(action):
        company.save()
        if minted:
            minted.place = f'exchange:{company.pk}'
            minted.write(action)
        first.company = company
        first.save()
        _open_market(user, company)
        if company.manager_id != company.founder_id:
            tell(company, [company.manager_id], 'control-1', (
                f'You run {company.title} from its first day, because you have more than half of the coins of {company.coin}. You set its terms from the next earnings day on.'
            ), urgent=True)
        Garden.objects.filter(network_mode=company.network_mode, coin=company.coin).exclude(metadata_cid='').update(metadata_cid=cid)
        action.details = {**action.details, 'company': company.pk}
        ChainAction.objects.filter(pk=action.pk).update(details=action.details)
    perform(user, KIND, summary, build, record=record, details={
        'coin': company.coin, 'fee': f'{fee():f}', 'metadata_cid': cid, 'metadata_before': before,
    })
    return Company.objects.get(pk=company.pk)


def _open_market(user, company):
    """The coin is traded in the market of the site and nowhere else, so there has to be one. One that an admin closed stays closed."""
    from Listings.models import TradingPair
    from Listings.views import _market_instrument_type
    TradingPair.objects.get_or_create(
        network_mode=company.network_mode, base_token=company.coin, quote_token=EVR,
        defaults={'instrument_type': _market_instrument_type(company.coin), 'created_by': user, 'is_active': True},
    )


@undo_for(KIND)
def _undo_found(action):
    """The company never started. It goes when nothing happened in it yet, and closes otherwise."""
    details = action.details
    if details.get('metadata_cid'):
        Garden.objects.filter(network_mode=action.network_mode, coin=details['coin'], metadata_cid=details['metadata_cid']).update(
            metadata_cid=details.get('metadata_before', ''),
        )
    company = Company.objects.filter(pk=details.get('company')).first()
    if company is None:
        return
    with transaction.atomic():
        busy = company.jobs.exists() or company.bets.exists() or company.handovers.exists() or company.company_terms.filter(
            payouts__isnull=False,
        ).exists() or company.company_terms.filter(fees__isnull=False).exists() or company.company_terms.filter(purchases__isnull=False).exists()
        if busy:
            company.company_terms.filter(ended_at=None).update(ended_at=timezone.now())
            Company.objects.filter(pk=company.pk).update(status=Company.CLOSED)
        else:
            company.company_terms.all().delete()
            company.delete()
