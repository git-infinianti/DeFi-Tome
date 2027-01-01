"""The Quibery as the central bank of the quib games: the Quibery rate that the site's admins set.

A central bank sets one rate, and the rates that banks pay and charge move with it. Here the admins set the Quibery rate, and
each game that opened with its rates following it adds a margin of its own, chosen when the game opened:

    town savings and loans (Frontier/granary.py)     Quibery rate + margin_low / margin_middle / margin_high
    fixed savings in a town (Frontier/certificates)  Quibery rate + term_margin_<days>, for the lengths the town offers
    Quibloom interest (Quibloom/interest.py)         Quibery rate + interest_margin_<days of good care>

A rate never goes below 0. The default, 4%, gives the same rates as the games' own defaults did before there was a Quibery
rate, so a game that follows it changes nothing until an admin moves it.

What makes the rate trustworthy is the record: every change is a document with the rate, when, why and the digest of the change
before it (document()), kept here, published on IPFS when it is there, and written into the site's money record (Chain.ledger,
the record of coins made and burned and of rule changes) when that exists. A town gets each change as a deed in its own record,
so its guards replay it with the rate that was in force (Frontier.granary.follow).

Old games keep their own fixed rates: following is an option that games from before it don't have (missing = no).
"""
import hashlib
import json
import logging
from datetime import datetime, timezone as datetime_timezone
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from Tome.rpc_client import get_current_network_mode

from .models import ReferenceRate

logger = logging.getLogger(__name__)

DEFAULT = Decimal('4.00')
LOWEST, HIGHEST = Decimal(0), Decimal(50)
PLACES = Decimal('0.01')
# How far one change can move the rate. A central bank moves in small steps, so that nobody's loan doubles overnight.
MOST_STEP = Decimal(5)
KIND = 'quibery_rate'


class BankError(ValueError):
    """The message is shown to the admin."""


def read_percent(value):
    """A rate typed into a form, as a Decimal with 2 places."""
    try:
        number = Decimal(str(value if value is not None else '').strip().rstrip('%').strip())
    except InvalidOperation:
        raise BankError('Enter the rate as a number, like 4.25.') from None
    if not number.is_finite() or not LOWEST <= number <= HIGHEST:
        raise BankError(f'Enter a rate from {LOWEST:f} to {HIGHEST:f}%.')
    if number != number.quantize(PLACES):
        raise BankError('Use at most 2 decimal places.')
    return number.quantize(PLACES)


def _seconds(moment):
    if moment is None:
        return None
    if isinstance(moment, datetime):
        return moment.timestamp()
    return float(moment)


def changes(network=None):
    return ReferenceRate.objects.filter(network_mode=network or get_current_network_mode())


def latest(network=None):
    return changes(network).order_by('-set_at', '-id').first()


def reference_rate(coin=None, at=None, network=None):
    """The Quibery rate in percent a year (Decimal, 2 places).

    coin: accepted for later; today one rate counts for all coins, like one policy rate for one economy.
    at: a datetime or unix seconds, for the rate in force then. network: 'mainnet' or 'testnet', the one in use if left out.
    """
    rows = changes(network)
    if at is not None:
        rows = rows.filter(set_at__lte=datetime.fromtimestamp(_seconds(at), tz=datetime_timezone.utc))
    row = rows.order_by('-set_at', '-id').first()
    return DEFAULT if row is None else row.percent


def rate_history(network=None):
    """[(unix seconds, percent)], oldest first. Empty while nobody has set the rate (then it is DEFAULT)."""
    return [(int(row.set_at.timestamp()), row.percent) for row in changes(network).order_by('set_at', 'id')]


def plus(reference, margin):
    """A game's rate: the Quibery rate and its margin, never below 0."""
    return max(Decimal(0), (Decimal(reference) + Decimal(margin)).quantize(PLACES))


def digest(document):
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def document(percent, before, at, reason, network):
    """What is written down for one change. It names no person: only that the site's admins set it."""
    previous = before.percent if before else DEFAULT
    return {
        'kind': KIND, 'version': 1, 'network': network,
        'percent': f'{percent:f}', 'previous_percent': f'{previous:f}', 'set_at': at.isoformat(), 'reason': reason,
        'before': before.digest if before else '',
        'followed_by': {
            'town_savings_and_loans': 'rate + margin_low, margin_middle, margin_high of the town',
            'town_fixed_savings': 'rate + term_margin_<days> of the town',
            'quibloom_interest': 'rate + interest_margin_<days> of the game',
        },
    }


def _publish(doc):
    """On IPFS, when it is there. Returns the CID or ''. The change stands either way: the digest chain is kept here."""
    try:
        from Media.asset_metadata import StorageUnavailable, store_asset_metadata
    except ImportError:
        return ''
    try:
        return store_asset_metadata({'symbol': 'QUIBERY_RATE', **doc})
    except (StorageUnavailable, ValueError, OSError):
        logger.warning('The Quibery rate change could not be published on IPFS; it is kept in the database.', exc_info=True)
        return ''


def _money_record(row, user):
    """Into the site's record of money (coins made, burned and rule changes), where that exists."""
    try:
        from Chain import ledger
    except ImportError:
        return
    write = getattr(ledger, 'record_rule_change', None)
    if write is None:
        return
    try:
        write(
            game='quibery', subject='quibery_rate', user=user,
            before=row.document['previous_percent'], after=row.document['percent'],
            reason=row.reason, details={'digest': row.digest, 'cid': row.cid},
        )
    except Exception:  # noqa: BLE001 - the rate stands; its own record is kept here
        logger.warning('The Quibery rate change could not be added to the money record.', exc_info=True)


def set_rate(percent, user, reason='', network=None, now=None):
    """Set the Quibery rate. Every game that follows it gets the new rate; towns as a deed in their record.

    Returns the new ReferenceRate. Raises BankError for a rate that can't be set.
    """
    percent = read_percent(percent)
    reason = ' '.join(str(reason or '').split())[:200]
    if not reason:
        raise BankError('Say in a few words why the rate changes. It is written down with the change.')
    network = network or get_current_network_mode()
    at = now or timezone.now()
    with transaction.atomic():
        before = changes(network).select_for_update().order_by('-set_at', '-id').first()
        previous = before.percent if before else DEFAULT
        if percent == previous:
            raise BankError(f'The Quibery rate is {previous:f}% already.')
        if abs(percent - previous) > MOST_STEP:
            raise BankError(f'Move the rate by at most {MOST_STEP:f} points at a time, so that nobody\'s terms jump overnight.')
        doc = document(percent, before, at, reason, network)
        row = ReferenceRate.objects.create(
            network_mode=network, percent=percent, set_at=at, set_by=user, reason=reason, document=doc, digest=digest(doc),
        )
    cid = _publish(doc)
    if cid:
        ReferenceRate.objects.filter(pk=row.pk).update(cid=cid)
        row.cid = cid
    _money_record(row, user)
    logger.warning('User %s set the Quibery rate to %s%% (%s).', getattr(user, 'pk', None), percent, network)
    pass_on(network)
    return row


def pass_on(network=None):
    """Give every open town that follows the rate the one in force now. Towns also catch up by themselves (town_catch_up)."""
    from Frontier.models import Land
    for land in Land.objects.filter(network_mode=network or get_current_network_mode(), status=Land.STATUS_OPEN):
        try:
            town_catch_up(land)
        except Exception:  # noqa: BLE001 - one town that can't take a turn now catches up the next time it is looked at
            logger.warning('Town %s could not take the new Quibery rate now.', land.pk, exc_info=True)


def town_catch_up(land):
    """If a town follows the Quibery rate and has an older one, write the new one into its record. Returns True if it did."""
    from Frontier import granary
    from Frontier.turn import take_turn
    if not land.rules.get('follows_reference'):
        return False
    row = latest(land.network_mode)
    if row is None or granary.followed_rate(land) == row.percent:
        return False
    data = {'percent': f'{row.percent:f}', 'digest': row.digest, 'cid': row.cid}
    with take_turn(land, deed=('quibery_rate', data)) as turn:
        granary.follow(turn, data)
    return True


def town_rate(turn):
    """The Quibery rate as a town has it in its record, for code inside a turn (so that guards replay it). None if it doesn't follow."""
    from Frontier import granary
    return granary.followed_rate(turn.land)


def for_quibloom(garden):
    """The rate a Quibloom game's interest follows now, or None when it keeps its own fixed rates."""
    if not garden.rules.get('interest_follows_reference'):
        return None
    return reference_rate(network=garden.network_mode)


def lending_average(markets=None):
    """What borrowers pay on average in the Counting House (ledger.quibery_rate), next to the rate the admins set."""
    from .ledger import market_rate
    return market_rate(markets)


def latest_reason(network=None):
    """Why the rate was last changed and when, in words for the game, or '' while it is the default."""
    row = latest(network)
    return '' if row is None else f'Set on {row.set_at:%b %d, %Y}: {row.reason}'


def followers(network=None):
    """The open games that follow the Quibery rate, with their rates now: [{'game', 'title', 'rates'}]."""
    from Frontier import granary
    from Frontier.models import Land
    from Quibloom import interest
    from Quibloom.models import Garden
    network = network or get_current_network_mode()
    found = []
    for land in Land.objects.filter(network_mode=network, status=Land.STATUS_OPEN).order_by('id'):
        rules = land.rules
        if rules.get('follows_reference'):
            low, middle, high = granary.rates_of(rules, granary.followed_rate(land))
            found.append({'game': 'Quib Frontier', 'title': land.title,
                          'rates': f'savings and loans {low:f}% to {middle:f}% (80% lent) and {high:f}% (all lent)'})
    for garden in Garden.objects.filter(network_mode=network, status=Garden.STATUS_OPEN).order_by('id'):
        if garden.rules.get('interest_follows_reference'):
            values = interest.values_for(garden)
            found.append({'game': 'Quibloom', 'title': garden.title,
                          'rates': f'interest {values["interest_evr_0"]:f}% at the start, {values["interest_evr_365"]:f}% after a year of good care'})
    return found
