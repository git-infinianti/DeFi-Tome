"""Pools, lending, savings and prices on every copy of DeFi Tome.

Each copy lists what it has in a few notes on the relays (DeFi/shared_swaps.py), and shows what the others list.
What is in a pool or a pot is read from this site's own node. Loans, rates and prices are what the other copy says.

Using something of another copy works without a public address, because everything goes over the relays:

1. This copy asks, and names the addresses of the person and the limits they agreed to.
2. The other copy works it out with the same code as for its own people, and answers with the transaction, unsigned.
3. This copy looks up every coin in it. If the person gives and gets what they agreed to, it signs their part.
4. The other copy checks that this is the very transaction it made, adds its own signatures, sends it and says so.

Neither side trusts the other with a transaction. But the copy that has a pool, pot or desk holds its keys, as it does
for its own people, so the pages say whose it is.
"""
import hashlib
import hmac
import json
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from DeFi import shared_swaps
from DeFi.shared_swaps import NodeAway
from Lightning import nostr, relays
from Settings.networks import site_network
from Tome.rpc_client import (
    RPC,
    BroadcastBlockedError,
    assert_broadcast_allowed,
    get_current_network_mode,
    using_network_mode,
)
from Wallet.models import WalletAddress

from .actions import Prepared, refresh_actions
from .chain import (
    EVR,
    ISSUE_COSTS,
    MIN_TOLL,
    PracticeError,
    balance,
    call,
    coin_data,
    parse_amount,
    spendable_outputs,
    to_amount,
    to_sats,
    toll_for,
    user_addresses,
    user_party,
)
from .models import ChainAction, OutsideEntry, OutsidePerson, OutsideRequest, SharedItem
from Frontier.house.models import LendingMarket, Loan, PriceSource, SavingsBond, SavingsDesk, TokenPool

logger = logging.getLogger(__name__)

VERSION = 1
TOPIC = 'defi-tome-pools'
MAX_NOTE_CHARS, MAX_NOTES = 20_000, 12
MAX_OWN = 1500
MAX_FROM_ONE_SITE, MAX_SITES = 2000, 200
SHOWN = 40  # of each kind on a page
CHECK_SECONDS = 10
VAULTS = (SharedItem.POOL, SharedItem.MARKET, SharedItem.DESK, SharedItem.CLUB)

MAX_ADDRESSES = 40
MAX_WAITING = 200  # transactions that wait for a signature here
# A request that makes a new item also makes an address and a file here, so there are fewer of those.
MAX_REQUESTS, MAX_NEW_ITEMS, LIMIT_SECONDS = 40, 10, 300
MAX_REQUESTS_ALL, MAX_NEW_ITEMS_ALL = 300, 60
# How long interest may grow between agreeing to a payment and sending it.
INTEREST_AHEAD = timedelta(minutes=10)


# ---------- What this copy tells the others ----------

def _plain(amount):
    return f'{Decimal(amount).normalize():f}'


def _seconds(moment):
    return int(moment.timestamp())


def _statement(site, network, kind, key, address):
    """What the key of a vault signs, so that nobody else can show it as theirs."""
    return '\n'.join(('DeFi Tome vault 1', site, network, kind, key, address))


def _proof(kind, record):
    cached = f'practice-proof-{kind}-{record.pk}-{record.vault.address}'
    proof = cache.get(cached)
    if proof is None:
        text = _statement(shared_swaps._site(), record.network_mode, kind, str(record.pk), record.vault.address)
        proof = shared_swaps._ask('signmessagewithprivkey', record.vault.wif, text)
        cache.set(cached, proof, 24 * 3600)
    return proof


def _vault_of(kind, record):
    return {'kind': kind, 'key': str(record.pk), 'vault': record.vault.address, 'proof': _proof(kind, record)}


def _own_items():
    """Everything on this copy that people elsewhere can use, on the network in use."""
    from Frontier.house import lending, prices, savings
    items, confirmed = [], ChainAction.STATUS_CONFIRMED
    for pool in TokenPool.objects.here().filter(open_action__status=confirmed).select_related('vault')[:MAX_OWN]:
        items.append({
            **_vault_of(SharedItem.POOL, pool), 'coin_a': pool.coin_a, 'coin_b': pool.coin_b,
            'fee': _plain(pool.fee_percent), 'share': pool.share_asset,
        })
    for market in LendingMarket.objects.here().filter(open_action__status=confirmed).select_related('vault', 'open_action')[:MAX_OWN]:
        items.append({
            **_vault_of(SharedItem.MARKET, market), 'coin': market.coin, 'receipt': market.receipt_asset, 'open': market.is_open,
            **{name: _plain(getattr(market, name)) for name in MARKET_NUMBERS},
        })
    for desk in SavingsDesk.objects.here().select_related('vault')[:MAX_OWN]:
        items.append({
            **_vault_of(SharedItem.DESK, desk), 'coin': desk.coin, 'open': desk.is_open, 'rates': desk.rates,
            'promised': _plain(savings.promised(desk)),
        })
    for loan in lending.active_loans()[:MAX_OWN]:
        items.append({
            'kind': SharedItem.LOAN, 'key': loan.ticket_asset, 'market': str(loan.market_id),
            'locked_coin': loan.collateral_coin, 'locked': _plain(loan.collateral_amount),
            'principal': _plain(loan.principal), 'interest': _plain(loan.unpaid_interest),
            'since': _seconds(loan.interest_from), 'rate': _plain(loan.rate),
            'final': loan.open_action.status == confirmed,
        })
    for bond in SavingsBond.objects.filter(
        status=SavingsBond.STATUS_ACTIVE, desk__network_mode=get_current_network_mode(),
    )[:MAX_OWN]:
        items.append({
            'kind': SharedItem.BOND, 'key': bond.certificate_asset, 'desk': str(bond.desk_id),
            'principal': _plain(bond.principal), 'interest': _plain(bond.interest), 'rate': _plain(bond.rate),
            'days': bond.term_days, 'end': _seconds(bond.matures_at),
        })
    for coin, reports in prices.live_reports().items():
        try:
            lowest, highest = prices.price_range(coin)
        except PracticeError:
            continue  # too few sources: this site doesn't lend with it, so others shouldn't either
        items.append({
            'kind': SharedItem.PRICE, 'key': coin, 'price': _plain(round(prices.combine(reports), 8)),
            'low': _plain(round(lowest, 8)), 'high': _plain(round(highest, 8)), 'sources': len(reports),
            'txid': reports[-1].action.txid,
            'at': _seconds(max(report.created_at for report in reports)),
            'end': _seconds(max(report.expires_at for report in reports)),
        })
    from Clubs.sharing import own_clubs
    for club in own_clubs()[:MAX_OWN]:
        items.append({
            **_vault_of(SharedItem.CLUB, club), 'badge': club.badge, 'title': club.title, 'about': club.about,
            'joining': club.joining, 'price': _plain(club.price),
        })
    return items


def _newest_change():
    """Changes whenever something in _own_items() does, except for a price that ran out."""
    from Clubs.sharing import own_clubs
    here = ChainAction.objects.here()
    return repr((
        here.aggregate(Max('updated_at'), Max('id')), here.filter(status__in=ChainAction.OPEN_STATUSES).count(),
        list(SavingsDesk.objects.here().values_list('id', 'rates', 'is_open')),
        list(LendingMarket.objects.here().values_list('id', 'is_open')),
        list(PriceSource.objects.here().values_list('id', 'is_active')),
        [(club.pk, club.updated_at) for club in own_clubs()],
    ))


def _notes(items):
    """Spread the items over notes that every relay accepts."""
    notes, size = [[]], 0
    for item in items:
        length = len(json.dumps(item, separators=(',', ':')))
        if notes[-1] and size + length > MAX_NOTE_CHARS:
            notes.append([])
            size = 0
        notes[-1].append(item)
        size += length
    if len(notes) > MAX_NOTES:
        logger.warning('Practice: there is more on this site than its notes to other copies can hold.')
    return notes[:MAX_NOTES]


def own_events():
    """The notes about what is on this site when they are due, and what to call with the ids that arrived."""
    nothing = [], lambda accepted: None
    network = site_network()
    if not shared_swaps.can_send(network) or shared_swaps._is_resting(network):
        return nothing  # nobody could use it
    told_key, count_key = f'practice-told-{network}', f'practice-notes-{network}'
    with using_network_mode(network):
        if cache.add('practice-refresh', 1, 20):
            refresh_actions()  # what people elsewhere started, nobody here looks after
        change = _newest_change()
        if cache.get(told_key) == change:
            return nothing
        try:
            items = _own_items()
        except (NodeAway, PracticeError) as exc:
            shared_swaps._rest(network, exc)
            return nothing
    before = cache.get(count_key, 0)
    if not items and not before:
        cache.set(told_key, change, shared_swaps.PUBLISH_AGAIN.total_seconds())
        return nothing
    notes = _notes(items) if items else []
    count = len(notes)
    notes += [[]] * (before - count)  # empty ones take the place of those that are no longer needed
    # Of two notes from the same second, a relay may keep the older one.
    at = max(time.time(), cache.get('practice-told-at', 0) + 2)
    events = [
        nostr.make_event(
            shared_swaps.site_key(), shared_swaps.KIND_SWAP,
            json.dumps({'v': VERSION, 'network': network, 'items': part}, separators=(',', ':')),
            [['d', f'defi-tome/pools/{network}/{number}'], ['t', TOPIC], ['client', 'defi-tome']], created_at=at,
        ) for number, part in enumerate(notes)
    ]

    def arrived(accepted):
        if all(event['id'] in accepted for event in events):
            cache.set(told_key, change, shared_swaps.PUBLISH_AGAIN.total_seconds())
            cache.set(count_key, count, shared_swaps.OFFER_LIFETIME.total_seconds())
            cache.set('practice-told-at', at, 3600)
    return events, arrived


# ---------- What the others tell this copy ----------

NUMBER = shared_swaps.PRICE
MARKET_NUMBERS = (
    'base_rate', 'optimal_use', 'slope_low', 'slope_high', 'borrow_limit', 'liquidation_limit', 'liquidation_bonus',
)


def _is_number(value, least=Decimal(0), most=shared_swaps.MAX_AMOUNT):
    return isinstance(value, str) and NUMBER.fullmatch(value) is not None and least <= Decimal(value) <= most


def _above_zero(value):
    return _is_number(value) and Decimal(value) > 0


def _is_percent(value):
    return _is_number(value, most=Decimal(1000)) and -Decimal(value).as_tuple().exponent <= 2


def _is_coin(value):
    return value == EVR or _is_asset(value) and '#' not in value and '~' not in value


def _is_asset(value):
    return isinstance(value, str) and len(value) <= 32 and shared_swaps._is_name(value)


def _is_key(value):
    return isinstance(value, str) and re.fullmatch('[0-9]{1,18}', value) is not None


def _is_time(value):
    return type(value) is int and 0 < value < 32_503_680_000  # the year 3000


def _is_flag(value):
    return type(value) is bool


def _is_count(value):
    return type(value) is int and 0 < value < 100_000


def _is_rates(value):
    from Frontier.house.savings import DEFAULT_RATES
    return isinstance(value, dict) and set(value) <= set(DEFAULT_RATES) and all(map(_is_percent, value.values()))


def _is_ticket(value):
    return _is_asset(value) and '#' in value


def _is_address(value):
    return isinstance(value, str) and re.fullmatch('[1-9A-HJ-NP-Za-km-z]{26,36}', value) is not None


def _is_proof(value):
    return isinstance(value, str) and 0 < len(value) <= 120


def _is_badge(value):
    return isinstance(value, str) and re.fullmatch(r'#[A-Z0-9._]{3,30}', value) is not None


def _is_text(least, most):
    return lambda value: isinstance(value, str) and least <= len(value) <= most and all(
        char.isprintable() or char in '\r\n' for char in value
    )


VAULT = {'key': _is_key, 'vault': _is_address, 'proof': _is_proof}
FORMS = {
    SharedItem.POOL: {**VAULT, 'coin_a': _is_coin, 'coin_b': _is_coin, 'fee': _is_percent, 'share': _is_asset},
    SharedItem.MARKET: {
        **VAULT, 'coin': _is_coin, 'receipt': _is_asset, 'open': _is_flag, **dict.fromkeys(MARKET_NUMBERS, _is_percent),
    },
    SharedItem.DESK: {**VAULT, 'coin': _is_coin, 'open': _is_flag, 'rates': _is_rates, 'promised': _is_number},
    SharedItem.LOAN: {
        'key': _is_ticket, 'market': _is_key, 'locked_coin': _is_coin, 'locked': _above_zero, 'principal': _above_zero,
        'interest': _is_number, 'since': _is_time, 'rate': _is_percent, 'final': _is_flag,
    },
    SharedItem.BOND: {
        'key': _is_ticket, 'desk': _is_key, 'principal': _above_zero, 'interest': _is_number, 'rate': _is_percent,
        'days': _is_count, 'end': _is_time,
    },
    SharedItem.PRICE: {
        'key': _is_coin, 'price': _above_zero, 'low': _above_zero, 'high': _above_zero, 'sources': _is_count,
        'txid': lambda value: nostr.is_hex(value, 64), 'at': _is_time, 'end': _is_time,
    },
    SharedItem.CLUB: {
        **VAULT, 'badge': _is_badge, 'title': _is_text(1, 60), 'about': _is_text(0, 500),
        'joining': lambda value: value in ('open', 'ask', 'closed'), 'price': _is_number,
    },
}


def _read_item(item):
    """The fields this version knows, or None when something is wrong. A newer copy may send more."""
    if not isinstance(item, dict) or item.get('kind') not in list(FORMS):
        return None
    form = FORMS[item['kind']]
    if not all(name in item and is_right(item[name]) for name, is_right in form.items()):
        return None
    if item['kind'] == SharedItem.POOL and item['coin_a'] == item['coin_b']:
        return None
    if item['kind'] == SharedItem.MARKET and not (
        0 < Decimal(item['optimal_use']) < 100 and 0 < Decimal(item['liquidation_limit']) <= 100
    ):
        return None
    return {'kind': item['kind'], **{name: item[name] for name in form}}


def parse_note(text):
    """The network and the items of a note, or None when its form is wrong. Items that make no sense are left out."""
    try:
        note = json.loads(text) if len(text) <= 2 * MAX_NOTE_CHARS else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(note, dict) or note.get('v') != VERSION or note.get('network') not in shared_swaps.NETWORKS:
        return None
    if not isinstance(note.get('items'), list):
        return None
    items = [item for item in map(_read_item, note['items']) if item]
    return note['network'], list({(item['kind'], item['key']): item for item in items}.values())


def _is_true(item, site, network):
    """Whether this site's own node agrees: the coins exist, and the site has the key of the vault."""
    if item['kind'] not in VAULTS:
        return True
    names = [item[name] for name in ('coin', 'coin_a', 'coin_b', 'share', 'receipt') if item.get(name, EVR) != EVR]
    known = 'practice-true-' + hashlib.sha256(repr((site, network, item['key'], item['vault'], item['proof'], names)).encode()).hexdigest()
    if (answer := cache.get(known)) is not None:
        return answer
    statement = _statement(site, network, item['kind'], item['key'], item['vault'])
    try:
        answer = RPC.verifymessage(item['vault'], item['proof'], statement) is True
    except Exception:  # not even a signature, or no answer: then the next question fails too
        shared_swaps._ask('getblockcount')
        answer = False
    for name in names if answer else ():
        found = shared_swaps._ask('getassetdata', name)
        answer = answer and isinstance(found, dict) and found.get('name') == name
    if answer and item['kind'] == SharedItem.CLUB:
        # Nobody can show someone else's badge as their club.
        held = shared_swaps._ask('listassetbalancesbyaddress', item['vault'])
        answer = isinstance(held, dict) and Decimal(str(held.get(item['badge'], 0))) >= 1
    cache.set(known, answer, 6 * 3600 if answer else 120)
    return answer


def remember(events):
    """Keep the newest version of each note of other copies."""
    now, network, seen, until = time.time(), site_network(), set(), time.monotonic() + CHECK_SECONDS
    for event in events:  # newest first
        tag = next((tag[1] for tag in event['tags'] if len(tag) > 1 and tag[0] == 'd'), '')
        site, found = event['pubkey'], re.fullmatch(f'defi-tome/pools/{network}/([0-9]{{1,2}})', tag)
        if site == shared_swaps._site() or not found or (site, tag) in seen or event['created_at'] > now + 600:
            continue
        seen.add((site, tag))
        note, at = parse_note(event['content']), datetime.fromtimestamp(event['created_at'], tz=UTC)
        latest = f'practice-note-{site}-{tag}'
        if note is None or note[0] != network or cache.get(latest, 0) >= event['created_at']:
            continue
        if shared_swaps._is_resting(network) or time.monotonic() > until:
            return  # it comes by again
        number, all_ = int(found[1]), SharedItem.objects.filter(network_mode=network)
        if not all_.filter(site=site).exists() and all_.values('site').distinct().count() >= MAX_SITES:
            continue
        with using_network_mode(network):
            try:
                items = [item for item in note[1] if _is_true(item, site, network)]
            except NodeAway as exc:
                shared_swaps._rest(network, exc)
                return
        room = MAX_FROM_ONE_SITE - all_.filter(site=site).exclude(note=number).count()
        with transaction.atomic():
            kept = []
            for item in items[:max(room, 0)]:
                # The same row as before, because forms and links name it.
                record, _created = SharedItem.objects.update_or_create(
                    site=site, network_mode=network, kind=item['kind'], key=item['key'],
                    defaults={'note': number, 'data': item, 'seen_at': at},
                )
                kept.append(record.pk)
            all_.filter(site=site, note=number).exclude(pk__in=kept).delete()
        cache.set(latest, event['created_at'], 3600)
    SharedItem.objects.filter(seen_at__lt=timezone.now() - timedelta(days=1)).delete()


# ---------- Reading what is elsewhere, in the same form as what is here ----------

def items(kind, **match):
    """What copies told about a short while ago. A copy that has gone quiet can't answer."""
    if not relays.is_configured():
        return SharedItem.objects.none()
    return SharedItem.objects.here().filter(
        kind=kind, seen_at__gte=timezone.now() - shared_swaps.OFFER_LIFETIME, **match,
    )


def exists():
    return items(SharedItem.POOL).exists() or items(SharedItem.MARKET).exists() or items(SharedItem.DESK).exists()


def find(kind, ref, missing):
    """The SharedItem that a form names."""
    item = items(kind).filter(pk=str(ref)[1:]).first() if is_ref(ref) else None
    if item is None:
        raise PracticeError(missing)
    return item


def is_ref(ref):
    return re.fullmatch('x[0-9]{1,18}', str(ref)) is not None


def _vault(item):
    return WalletAddress(address=item.data['vault'], network_mode=item.network_mode)


def _placed(record, item):
    record.elsewhere = item
    return record


def _confirmed(is_final=True):
    return ChainAction(status=ChainAction.STATUS_CONFIRMED if is_final else ChainAction.STATUS_SENT)


def pool_of(item):
    data = item.data
    return _placed(TokenPool(
        network_mode=item.network_mode, coin_a=data['coin_a'], coin_b=data['coin_b'], fee_percent=Decimal(data['fee']),
        share_asset=data['share'], vault=_vault(item), open_action=_confirmed(),
    ), item)


def market_of(item):
    data = item.data
    return _placed(LendingMarket(
        network_mode=item.network_mode, coin=data['coin'], receipt_asset=data['receipt'], vault=_vault(item),
        is_open=data['open'], open_action=_confirmed(), **{name: Decimal(data[name]) for name in MARKET_NUMBERS},
    ), item)


def desk_of(item):
    data = item.data
    return _placed(SavingsDesk(
        network_mode=item.network_mode, coin=data['coin'], vault=_vault(item), rates=data['rates'], is_open=data['open'],
    ), item)


def _loan_of(item, market):
    data = item.data
    return _placed(Loan(
        market=market, ticket_asset=item.key, collateral_coin=data['locked_coin'], collateral_amount=Decimal(data['locked']),
        principal=Decimal(data['principal']), unpaid_interest=Decimal(data['interest']), rate=Decimal(data['rate']),
        interest_from=datetime.fromtimestamp(data['since'], tz=UTC), open_action=_confirmed(data['final']),
    ), item)


def pools():
    return [pool_of(item) for item in items(SharedItem.POOL)[:SHOWN]]


def markets():
    return [market_of(item) for item in items(SharedItem.MARKET)[:SHOWN]]


def desks():
    return [desk_of(item) for item in items(SharedItem.DESK)[:SHOWN]]


def loans(market=None, **match):
    """Open loans elsewhere, of one market or of all."""
    if market is not None:
        return [_loan_of(item, market) for item in items(SharedItem.LOAN, site=market.elsewhere.site, data__market=market.elsewhere.key)]
    found = {(item.site, item.key): market_of(item) for item in items(SharedItem.MARKET)}
    return [
        _loan_of(item, found[item.site, item.data['market']]) for item in items(SharedItem.LOAN, **match)
        if (item.site, item.data['market']) in found
    ]


def bonds(**match):
    found = {(item.site, item.key): desk_of(item) for item in items(SharedItem.DESK)}
    bonds_ = []
    for item in items(SharedItem.BOND, **match):
        data, desk = item.data, found.get((item.site, item.data['desk']))
        if desk:
            bonds_.append(_placed(SavingsBond(
                desk=desk, certificate_asset=item.key, principal=Decimal(data['principal']),
                interest=Decimal(data['interest']), rate=Decimal(data['rate']), term_days=data['days'],
                matures_at=datetime.fromtimestamp(data['end'], tz=UTC),
            ), item))
    return bonds_


@dataclass(frozen=True)
class OutsidePrice:
    """What the price sources of another copy say. It only counts for loans there."""

    elsewhere: SharedItem
    price: Decimal
    lowest: Decimal
    highest: Decimal
    updated_at: datetime
    expires_at: datetime

    @property
    def coin(self):
        return self.elsewhere.key


def prices(**match):
    found = []
    for item in items(SharedItem.PRICE, **match):
        data = item.data
        price = OutsidePrice(
            item, Decimal(data['price']), Decimal(data['low']), Decimal(data['high']),
            datetime.fromtimestamp(data['at'], tz=UTC), datetime.fromtimestamp(data['end'], tz=UTC),
        )
        if price.expires_at > timezone.now():
            found.append(price)
    return found


def price_at(site, coin):
    """(price, lowest, highest) that another copy counts with."""
    if coin == EVR:
        return Decimal(1), Decimal(1), Decimal(1)
    found = prices(site=site, key=coin)
    if not found:
        raise PracticeError(f'The site that has this has no current price for {coin}.')
    return found[0].price, found[0].lowest, found[0].highest


# ---------- Asking another copy ----------

NOT_REACHED = 'The other site could not be reached. Try again later.'


def _person(user):
    """What the other copy calls this person: always the same, and it doesn't say who they are."""
    return hmac.digest(shared_swaps.site_key().encode(), f'practice person {user.pk}'.encode(), 'sha256').hex()


def ask(user, item, kind, with_, *, summary, gives, gets, ticket='', details=None):
    """Ask the copy that has item to do something for this person. Returns the OutsideRequest.

    gives: coin -> the most that may leave their wallet. gets: coin -> the least that must arrive.
    ticket: part of the name of the new one-of-a-kind item they must get, such as '#LOAN-'.
    What the network charges comes on top, in EVR.
    """
    network = item.network_mode
    if network != site_network() or network != get_current_network_mode():
        raise PracticeError('This is on the other network.')
    try:
        assert_broadcast_allowed('sendrawtransaction', network)
    except BroadcastBlockedError as exc:
        raise PracticeError(str(exc)) from exc
    if OutsideRequest.objects.filter(user=user, status__in=OutsideRequest.OPEN_STATUSES).exists():
        raise PracticeError('You already asked another site for something. Give it a moment, and look at your history.')
    party = user_party(user)
    addresses = [party.change]
    # The other copy sees no more addresses than this needs.
    for coin in dict.fromkeys([*gives, EVR]):
        outputs = spendable_outputs(party.addresses, coin)
        held = to_amount(sum(output.sats for output in outputs))
        least = gives.get(coin, Decimal(0)) + (ISSUE_COSTS['unique'][1] // 10 ** 8 if ticket and coin == EVR else 0)
        if held < least or not held:
            raise PracticeError(
                f'You need {_plain(least)} {coin} for this and have {_plain(held)} ready to spend.' if least
                else 'You need a little EVR for the network fee.'
            )
        addresses += [output.address for output in outputs]
    addresses = list(dict.fromkeys(addresses))[:MAX_ADDRESSES]
    request = OutsideRequest.objects.create(
        network_mode=network, user=user, site=item.site, kind=kind, summary=summary[:255], ticket=ticket,
        gives={coin: _plain(amount) for coin, amount in gives.items()},
        gets={coin: _plain(amount) for coin, amount in gets.items()},
        details=details or {}, address=party.change,
    )
    text = json.dumps({
        'v': VERSION, 'ask': str(request.number), 'network': network, 'do': kind, 'on': item.key,
        'with': {name: value if isinstance(value, str) else _plain(value) for name, value in with_.items()},
        'person': _person(user), 'addresses': addresses,
    })
    if not relays.exchange([shared_swaps._message(item.site, text)], []).accepted:
        _end(request, OutsideRequest.STATUS_FAILED, NOT_REACHED)
        raise PracticeError(NOT_REACHED)
    return request


def _end(request, status, error='', action=None):
    OutsideRequest.objects.filter(pk=request.pk).update(
        status=status, error=error[:300], updated_at=timezone.now(), **({'action': action} if action else {}),
    )
    request.status, request.error = status, error


class _NotAgreed(Exception):
    """The other copy made something else than the person agreed to."""


def _check(raw, request, party):
    """Refuse to sign unless this person gives at most, and gets at least, what they agreed to.

    The other copy wrote it. The keys sign every coin that is theirs, so each one is looked up.
    """
    try:
        made = shared_swaps._decode(raw)
    except shared_swaps.SharedSwapError as exc:
        raise _NotAgreed(str(exc)) from exc
    change, mine, total_in, before = {}, set(party.addresses), Decimal(0), {}
    for spent in made.get('vin') or []:
        output = shared_swaps._ask('gettxout', spent.get('txid'), spent.get('vout'), True) if spent.get('txid') else None
        if not output:
            raise NodeAway('A coin of the transaction is not known here yet.')
        total_in += Decimal(str(output.get('value') or 0))
        address, coin, amount = shared_swaps._coin_of(output, is_spent=True)
        before[address, coin] = before.get((address, coin), 0) + amount
        if not mine & set((output.get('scriptPubKey') or {}).get('addresses') or []):
            continue
        if address not in mine:
            raise _NotAgreed('It takes something that is not an ordinary coin.')
        if coin != EVR and coin not in request.gives:
            # Even if it came back: a control token or a badge that is only shown lets them make more coins,
            # or badges, in this person's name.
            raise _NotAgreed(f'It uses your {coin}, which has nothing to do with this.')
        change[coin] = change.get(coin, 0) - amount
        if coin != EVR:
            change[EVR] = change.get(EVR, 0) - Decimal(str(output.get('value') or 0))
    tickets, total_out, tolls, marks = 0, Decimal(0), Decimal(0), []
    for output in made.get('vout') or []:
        total_out += Decimal(str(output.get('value') or 0))
        script = output.get('scriptPubKey') or {}
        if script.get('type') == 'nullassetdata':
            marks.append(script.get('asset_data') or {})
            continue
        # A new item counts for whoever it goes to.
        address, coin, amount = shared_swaps._coin_of(output, is_spent=True)
        if coin not in (None, EVR) and not coin.endswith('!'):
            # The network only counts what an address gets beyond what it put in.
            tolls += _most_toll(coin, amount - before.get((address, coin), 0))
        if address not in mine:
            continue
        if script.get('type') == 'new_asset' and request.ticket and request.ticket in coin:
            tickets += 1
            continue
        change[coin] = change.get(coin, 0) + amount
    if request.ticket and tickets != 1:
        raise _NotAgreed('It does not bring the new item.')
    if tag := request.details.get('tag'):
        what = 'removing qualifier' if tag['remove'] else 'adding qualifier'
        found = {
            mark.get('address') for mark in marks if (mark.get('asset_name'), mark.get('qualifier_type')) == (tag['badge'], what)
        }
        if len(marks) != len(tag['addresses']) or found != set(tag['addresses']):
            raise _NotAgreed('It does not change your badge the way you agreed to.')
    # What the network costs: the price of a new item, tolls, and a fee for the size.
    from Wallet.rpc import _estimate_signed_tx_size_bytes, _resolve_fee_satoshis
    spends, outputs = made['vin'], made['vout']
    fee = to_amount(_resolve_fee_satoshis(
        None, len(spends), len(outputs), tx_size_bytes=_estimate_signed_tx_size_bytes(raw, len(spends)),
    ))
    if total_in - total_out > 2 * fee:
        raise _NotAgreed('Its network fee is too high.')
    costs = 2 * fee + tolls + (to_amount(ISSUE_COSTS['unique'][1]) if request.ticket else 0)
    for coin in {*change, *request.gives, *request.gets}:
        least = Decimal(request.gets.get(coin, 0)) - Decimal(request.gives.get(coin, 0)) - (costs if coin == EVR else 0)
        if change.get(coin, Decimal(0)) < least:
            raise _NotAgreed(f'It would cost you more {coin}, or bring you less, than you agreed to.')


def _most_toll(coin, amount):
    if amount <= 0:
        return Decimal(0)
    try:
        toll = to_sats(coin_data(coin).get('toll_amount') or 0)
    except PracticeError:
        return Decimal(0)  # new, so it has none
    return to_amount(max(MIN_TOLL, toll_for(to_sats(amount), toll))) if toll > 0 else Decimal(0)


def _sign(request, raw):
    """Sign this person's part of what the other copy made. Returns the message to send, or None to look again later."""
    with using_network_mode(request.network_mode):
        party = user_party(request.user)
        try:
            assert_broadcast_allowed('sendrawtransaction', request.network_mode)
            _check(raw, request, party)
            made = shared_swaps._ask('decoderawtransaction', raw)
            used = set()
            for spent in made['vin']:
                output = shared_swaps._ask('gettxout', spent['txid'], spent['vout'], True) or {}
                used |= set((output.get('scriptPubKey') or {}).get('addresses') or []) & set(party.addresses)
            signed = shared_swaps._ask('signrawtransaction', raw, None, [party.keys[address] for address in sorted(used)], 'ALL')
        except (_NotAgreed, BroadcastBlockedError) as exc:
            logger.warning('Practice: request %s was not signed: %s', request.number, exc)
            _end(request, OutsideRequest.STATUS_FAILED, f'We did not sign what the other site sent. {exc}')
            return None
    half = signed.get('hex') if isinstance(signed, dict) else None
    if not half or len(half) > shared_swaps.MAX_TX_CHARS:
        _end(request, OutsideRequest.STATUS_FAILED, 'Your coins are in too many small pieces for this. Try a smaller amount.')
        return None
    # Saved before it leaves, and only once: two signed answers to one request could both be sent.
    if not OutsideRequest.objects.filter(pk=request.pk, status=OutsideRequest.STATUS_ASKED).update(
        status=OutsideRequest.STATUS_SIGNED, half=half, updated_at=timezone.now(),
    ):
        return None
    return {'v': VERSION, 'ask': str(request.number), 'tx': half}


def _complete(request, txid):
    """Put what happened into the person's history."""
    with using_network_mode(request.network_mode):
        signed = shared_swaps._ask('getrawtransaction', txid)
        spent = shared_swaps._ask('decoderawtransaction', signed)
        paid = sum(
            Decimal(str((shared_swaps._ask('getrawtransaction', one['txid'], True)['vout'][one['vout']]).get('value') or 0))
            for one in spent['vin']
        ) - sum(Decimal(str(output.get('value') or 0)) for output in spent['vout'])
        with transaction.atomic():
            if not OutsideRequest.objects.filter(pk=request.pk, action=None).update(
                status=OutsideRequest.STATUS_DONE, error='', updated_at=timezone.now(),
            ):
                return
            action, _created = ChainAction.objects.get_or_create(txid=txid, defaults={
                'user': request.user, 'kind': 'elsewhere', 'summary': request.summary, 'signed_tx': signed,
                'fee_evr': paid, 'status': ChainAction.STATUS_SENT, 'details': {'request': str(request.number)},
            })
            OutsideRequest.objects.filter(pk=request.pk).update(action=action)
            if 'entry' in request.details:
                _set_entry(request.user, request.details['share'], request.details['entry'])


def _set_entry(user, share_asset, value):
    if value is None:
        OutsideEntry.objects.filter(user=user, share_asset=share_asset).delete()
    else:
        OutsideEntry.objects.update_or_create(user=user, share_asset=share_asset, defaults={'share_value': Decimal(value)})


def _read_news(site, message):
    """An answer to something asked here. Returns (whether it was dealt with, the message to send back or None)."""
    from Listings import shared_markets
    try:
        request = OutsideRequest.objects.select_related('user').filter(site=site, number=uuid.UUID(message['ask'])).first()
    except ValueError:
        return True, None
    if request is None:
        return True, None
    if isinstance(message.get('raw'), str):
        if request.status != OutsideRequest.STATUS_ASKED:
            return True, None
        return True, _sign(request, message['raw'])
    if isinstance(message.get('txid'), str) and request.half and request.action_id is None:
        with using_network_mode(request.network_mode):
            try:
                if not shared_markets._is_same(request.half, message['txid']):
                    return False, None
            except shared_markets.CannotTell:
                return False, None
        _complete(request, message['txid'])
    elif isinstance(message.get('error'), str) and request.status != OutsideRequest.STATUS_DONE:
        reason = ''.join(char for char in message['error'] if char.isprintable())[:220]
        _end(request, OutsideRequest.STATUS_FAILED, f'The other site said: {reason}')
    return True, None


def follow_requests(now):
    """Give up on silent sites, and find out what became of signed requests without a good answer."""
    from Listings import shared_markets
    OutsideRequest.objects.filter(
        status__in=OutsideRequest.OPEN_STATUSES, created_at__lt=now - shared_swaps.ANSWER_PATIENCE,
    ).update(
        status=OutsideRequest.STATUS_UNANSWERED, updated_at=now,
        error='The other site did not confirm this. If it still goes through, that shows here.',
    )
    loose = OutsideRequest.objects.filter(
        action=None, created_at__gte=now - shared_swaps.WATCH_UNANSWERED,
    ).exclude(half='').exclude(status=OutsideRequest.STATUS_DONE).select_related('user')
    until = time.monotonic() + shared_swaps.MESSAGE_SECONDS
    for request in loose[:50]:
        network = request.network_mode
        if time.monotonic() > until:
            return
        if shared_swaps._is_resting(network) or not cache.add(f'practice-look-{request.pk}', 1, 60):
            continue
        with using_network_mode(network):
            try:
                txid = shared_markets._fate(request.half, request.address)
                if txid:
                    _complete(request, txid)
            except shared_markets.CannotTell:
                pass
            except NodeAway as exc:
                shared_swaps._rest(network, exc)


def requests_to_show(user):
    """What a page tells about: requests on their way, and those that just went wrong."""
    recent = timezone.now() - timedelta(minutes=15)
    return [
        request for request in OutsideRequest.objects.here().filter(user=user, updated_at__gte=recent)[:5]
        if request.status != OutsideRequest.STATUS_DONE
    ]


# ---------- Answering another copy ----------

_doers = {}
_waiting = {}  # (site, number) -> (Prepared, network, until when by the clock of this process)
_waiting_lock = threading.Lock()


def doer(name, *, makes_item=False):
    """Register what another copy can ask for. The function gets (user, key, values) and returns what perform() did.

    user is an account without a wallet or a password, whose coins are at the addresses that came with the request.
    """
    def register(function):
        _doers[name] = (function, makes_item)
        return function
    return register


def _own(model, key):
    return model.objects.here().get(pk=int(key))


def _amount(values, name, coin):
    return parse_amount(values.get(name), coin)


@doer('swap')
def _swap(user, key, values):
    from Frontier.house import pools as pools_
    pool = _own(TokenPool, key)
    coin = values.get('coin')
    if coin not in (pool.coin_a, pool.coin_b):
        raise PracticeError('That coin is not in this pool.')
    other = pool.coin_b if coin == pool.coin_a else pool.coin_a
    return pools_.swap(user, pool, coin, _amount(values, 'amount', coin), _amount(values, 'least', other))


@doer('pool_deposit')
def _pool_deposit(user, key, values):
    from Frontier.house import pools as pools_
    pool = _own(TokenPool, key)
    return pools_.deposit(
        user, pool, _amount(values, 'a', pool.coin_a), _amount(values, 'b', pool.coin_b), _amount(values, 'least', EVR),
    )


@doer('pool_remove')
def _pool_remove(user, key, values):
    from Frontier.house import pools as pools_
    pool = _own(TokenPool, key)
    return pools_.remove(
        user, pool, _amount(values, 'shares', EVR), _amount(values, 'a', pool.coin_a), _amount(values, 'b', pool.coin_b),
    )


@doer('lend')
def _lend(user, key, values):
    from Frontier.house import lending
    return lending.deposit(user, _own(LendingMarket, key), values.get('amount'), _amount(values, 'least', EVR))


@doer('lend_withdraw')
def _lend_withdraw(user, key, values):
    from Frontier.house import lending
    return lending.withdraw(user, _own(LendingMarket, key), values.get('amount'), everything='amount' not in values)


@doer('borrow', makes_item=True)
def _borrow(user, key, values):
    from Frontier.house import lending
    market = _own(LendingMarket, key)
    coin = values.get('coin')
    if balance(user_addresses(user), str(coin)) < parse_amount(values.get('locked'), coin):
        raise PracticeError(f'Not enough {coin} is ready to spend.')
    return lending.borrow(
        user, market, values.get('amount'), coin, values.get('locked'), max_rate=_amount(values, 'most_rate', EVR),
    )


def _own_loan(key):
    from Frontier.house import lending
    loan = lending.active_loans().filter(ticket_asset=key).first()
    if loan is None:
        raise PracticeError('This loan has already ended.')
    return loan


@doer('repay')
def _repay(user, key, values):
    from Frontier.house import lending
    return lending.repay(user, _own_loan(key), values.get('amount'), everything='amount' not in values)


@doer('liquidate')
def _liquidate(user, key, values):
    from Frontier.house import lending
    loan = _own_loan(key)
    return lending.liquidate(user, loan, _amount(values, 'least', loan.collateral_coin))


@doer('savings_buy', makes_item=True)
def _savings_buy(user, key, values):
    from Frontier.house import savings
    desk = _own(SavingsDesk, key)
    if balance(user_addresses(user), desk.coin) < _amount(values, 'amount', desk.coin):
        raise PracticeError(f'Not enough {desk.coin} is ready to spend.')
    return savings.buy_bond(user, desk, values.get('amount'), values.get('days'), min_rate=_amount(values, 'least_rate', EVR))


@doer('savings_redeem')
def _savings_redeem(user, key, _values):
    from Frontier.house import savings
    bond = SavingsBond.objects.select_related('desk__vault').filter(
        certificate_asset=key, desk__network_mode=get_current_network_mode(),
    ).first()
    if bond is None:
        raise PracticeError('This certificate is not from here.')
    return savings.redeem_bond(user, bond)


@doer('savings_fund')
def _savings_fund(user, key, values):
    from Frontier.house import savings
    return savings.fund_desk(user, _own(SavingsDesk, key), values.get('amount'))


def _count(name, most):
    """Count something against a limit for LIMIT_SECONDS."""
    key = f'practice-limit-{name}'
    cache.add(key, 0, LIMIT_SECONDS)
    try:
        return cache.incr(key) <= most
    except ValueError:  # it ran out in between
        return True


def _read_question(message):
    """The parts of a request from another copy, or PracticeError when its form is wrong."""
    wrong = PracticeError('That request could not be read. The other site may have another version.')
    values, addresses = message.get('with'), message.get('addresses')
    if message.get('do') not in list(_doers) or not isinstance(message.get('on'), str) or len(message['on']) > 32:
        raise wrong
    if not isinstance(values, dict) or len(values) > 10 or not all(
        isinstance(value, str) and len(value) <= 40 and value.isascii() for value in values.values()
    ):
        raise wrong
    if not nostr.is_hex(message.get('person'), 64) or not isinstance(addresses, list):
        raise wrong
    if not 1 <= len(addresses) <= MAX_ADDRESSES or not all(map(_is_address, addresses)):
        raise wrong
    return values, list(dict.fromkeys(addresses))


def _account(site, network, person, addresses):
    """The account of someone from another copy. Nobody can sign in to it."""
    from Listings.dec_service import _ensure_system_user, _ensure_wallet
    if WalletAddress.objects.filter(address__in=addresses, wallet=_ensure_wallet(_ensure_system_user())).exists():
        # The coins of pools and pots are there. This site signs for those.
        raise PracticeError('One of these addresses belongs to this site.')
    known = OutsidePerson.objects.filter(site=site, network_mode=network, person=person).select_related('user').first()
    if known is None:
        name = 'elsewhere_' + hashlib.sha256(f'{site}{network}{person}'.encode()).hexdigest()[:20]
        with transaction.atomic():
            user = get_user_model()(username=name, is_active=False)
            user.set_unusable_password()
            user.save()
            known = OutsidePerson.objects.create(user=user, site=site, network_mode=network, person=person, addresses=addresses)
    elif known.addresses != addresses:
        known.addresses = addresses
        known.save()
    return known.user


def _prepare(site, message):
    """Make the transaction that another copy asks for, without signing it."""
    network = site_network()
    if message.get('network') != network or not shared_swaps.can_send(network):
        raise PracticeError('This site is on the other network, or can\'t send anything right now.')
    values, addresses = _read_question(message)
    with _waiting_lock:
        if (site, message['ask']) in _waiting:  # it came by a second time
            return _waiting[site, message['ask']][0].raw
    function, makes_item = _doers[message['do']]
    if not _count(site, MAX_REQUESTS) or not _count('all', MAX_REQUESTS_ALL) or makes_item and not (
        _count(f'{site}-new', MAX_NEW_ITEMS) and _count('all-new', MAX_NEW_ITEMS_ALL)
    ):
        raise PracticeError('This site gets too many requests right now. Try again in a few minutes.')
    with using_network_mode(network):
        user = _account(site, network, message['person'], addresses)
        try:
            prepared = function(user, message['on'], values)
        except (TokenPool.DoesNotExist, LendingMarket.DoesNotExist, SavingsDesk.DoesNotExist, ValueError) as exc:
            raise PracticeError('This is no longer here.') from exc
    if not isinstance(prepared, Prepared):
        # Only when all coins came from this site, which the check of the addresses rules out.
        raise RuntimeError('A request from another copy was sent without their signature.')
    if len(prepared.raw) > shared_swaps.MAX_TX_CHARS:
        raise PracticeError('The coins are in too many small pieces for this. Try a smaller amount.')
    now = time.monotonic()
    with _waiting_lock:
        for old in [key for key, (*_rest, until) in _waiting.items() if until < now]:
            del _waiting[old]
        if len(_waiting) >= MAX_WAITING:
            raise PracticeError('This site gets too many requests right now. Try again in a few minutes.')
        _waiting[site, message['ask']] = prepared, network, now + shared_swaps.ORDER_LIFETIME.total_seconds()
    return prepared.raw


def _body(transaction_):
    """Everything in a transaction except its signatures."""
    return (
        transaction_.get('version'), transaction_.get('locktime'),
        [(spent.get('txid'), spent.get('vout'), spent.get('sequence')) for spent in transaction_.get('vin') or []],
        [(str(output.get('value')), (output.get('scriptPubKey') or {}).get('hex')) for output in transaction_.get('vout') or []],
    )


def _finish(site, number, half):
    """Add this site's signatures to a transaction it made, once the person elsewhere has signed. Returns its id."""
    from Wallet.rpc import signed_transaction_id
    with _waiting_lock:
        prepared, network, until = _waiting.pop((site, number), (None, None, 0))
    if prepared is None or time.monotonic() > until:
        raise PracticeError('This took too long, so nothing was sent. Start again.')
    if not shared_swaps.can_send(network):
        raise PracticeError('This site can\'t send anything right now.')
    if len(half) > shared_swaps.MAX_TX_CHARS or not re.fullmatch('([0-9a-f]{2})+', half):
        raise PracticeError('The signature could not be read.')
    with using_network_mode(network):
        if _body(call('decoderawtransaction', half)) != _body(call('decoderawtransaction', prepared.raw)):
            raise PracticeError('That is not the transaction this site made.')
        signed, is_complete = _keys_sign(half, prepared.keys)
        if not is_complete:
            raise PracticeError('The signature is missing or wrong.')
        return prepared.send(signed, signed_transaction_id(signed)).txid


def _keys_sign(half, keys):
    """Sign with these keys and nothing else: never with a wallet the node may have."""
    signed = shared_swaps._ask('signrawtransaction', half, None, keys, 'ALL')
    return signed['hex'], signed.get('complete') is True


def read_message(site, message, is_old):
    """One private message about something here, or about something asked elsewhere.

    Returns (whether it was dealt with, the message to send back or None).
    """
    if 'do' not in message and 'tx' not in message:
        return _read_news(site, message)
    if is_old:
        return True, None  # they may have given up by now
    answer = {'v': VERSION, 'ask': message['ask']}
    if not re.fullmatch('[0-9a-f-]{36}', message['ask']):
        return True, None
    try:
        if 'do' in message:
            answer['raw'] = _prepare(site, message)
        elif isinstance(message['tx'], str):
            answer['txid'] = _finish(site, message['ask'], message['tx'])
        else:
            return True, None
    except (PracticeError, shared_swaps.SharedSwapError, BroadcastBlockedError) as exc:
        answer['error'] = str(exc)[:220]
    except NodeAway:
        answer['error'] = 'The other site can\'t reach its Evrmore node right now.'
    except Exception:
        logger.exception('Practice: a request of another copy failed.')
        answer['error'] = 'The other site has a problem. Try again later.'
    return True, answer


def is_busy():
    """Whether something is on its way that another round of work could finish."""
    return bool(_waiting) or OutsideRequest.objects.filter(status__in=OutsideRequest.OPEN_STATUSES).exists()


def is_listening():
    """Whether another copy could ask for something, or an answer is still to come."""
    return cache.get(f'practice-notes-{site_network()}', 0) > 0 or is_busy()
