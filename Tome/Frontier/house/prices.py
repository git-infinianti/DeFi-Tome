"""Prices in EVR, reported by people over Evrmore's own messaging.

A price source is a person who holds a message channel asset. The network only accepts a
message on a channel from the address that holds it, so nobody else can report in their
name. A report is a small file on IPFS whose hash is that message.

All prices are in EVR per coin, because the network knows no other money.
"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from statistics import median

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from Media.asset_metadata import fetch_metadata_json
from Tome.rpc_client import get_current_network_mode
from Wallet.rpc import TRANSACTION_ABSENT, lookup_transaction

from Frontier.house.models import LendingMarket, PriceReport, PriceSource, TokenPool
from Chain import service_fees
from Chain.actions import perform, undo_for
from Chain.chain import EVR, AtomicTransaction, ChainError, call, normalize_coin, parse_amount, spendable_outputs, user_party
from Chain.issuer import new_name, publish_metadata, require_issuer, treasury_party
from Chain.models import ChainAction

VALID_FOR = timedelta(hours=24)
# Evrmore allows 12 characters after the ~, and new_name fills in 8 of them.
CHANNEL_PATTERN = '~PRC_{}'
# A report further from what is known than this part of it is probably a typing mistake.
UNUSUAL_CHANGE = Decimal('0.5')


class UnusualPrice(ChainError):
    """The price is far from what is known, so the reporter has to say that it is right."""


@dataclass(frozen=True)
class PriceSummary:
    """What the active sources say about one coin now, beside its live pool price."""

    coin: str
    reports: tuple = ()
    pool_price: Decimal | None = None

    @property
    def price(self):
        return combine(self.reports)

    @property
    def lowest(self):
        return min(report.price_evr for report in self.reports)

    @property
    def highest(self):
        return max(report.price_evr for report in self.reports)

    @property
    def updated_at(self):
        return max(report.created_at for report in self.reports)

    @property
    def expires_at(self):
        """When there is no price left, unless someone reports again."""
        return max(report.expires_at for report in self.reports)

    @property
    def confidence(self):
        count = len(self.reports)
        if count == 1:
            return 'Only one source, so nobody has confirmed this price.'
        spread = (self.highest - self.lowest) / self.price * 100
        if spread == 0:
            return f'{count} sources report the same price.'
        size = 'less than 0.1' if spread < Decimal('0.1') else f'{spread:.1f}'
        if spread <= 5:
            return f'{count} sources agree closely. They are {size}% apart.'
        return f'{count} sources differ. They are {size}% apart.'


def plain(price):
    """A price as text, without trailing zeros."""
    return f'{Decimal(price).normalize():f}'


# ---------- Current prices ----------

def combine(reports):
    """The middle price, so that one wrong report among several can't move it far."""
    return median(report.price_evr for report in reports) if reports else None


def live_reports(coin=None):
    """The newest unexpired report of each active source, by coin."""
    reports = PriceReport.objects.filter(
        source__network_mode=get_current_network_mode(), source__is_active=True, expires_at__gt=timezone.now(),
    ).exclude(action__status=ChainAction.STATUS_FAILED).select_related('source')
    if coin:
        reports = reports.filter(coin=coin)
    newest = {}
    for report in reports.order_by('id'):
        newest.setdefault(report.coin, {})[report.source_id] = report
    return {name: tuple(by_source.values()) for name, by_source in newest.items()}


def sources_needed():
    """How many sources must have reported a coin before lending decides anything with its price."""
    return max(1, int(getattr(settings, 'COUNTING_HOUSE_MIN_PRICE_SOURCES', 1) or 1))


def trusted_price(coin):
    """EVR per coin, for deciding who can borrow. Raises ChainError without enough current reports."""
    if coin == EVR:
        return Decimal(1)
    reports = live_reports(coin).get(coin) or ()
    if not reports:
        raise ChainError(f'Nobody has reported a price for {coin} in the last 24 hours.')
    needed = sources_needed()
    if len(reports) < needed:
        raise ChainError(
            f'Only {len(reports)} of the {needed} price sources this site needs have reported {coin} in the last '
            '24 hours, so its price is not used for lending yet.'
        )
    return combine(reports)


def price_range(coin, since=None):
    """The lowest and highest combined price of a coin since a moment, and the price now.

    Without since: over the last 24 hours, for new loans. A loan has to be covered at both. So a wrong or stolen
    report can't empty a lending pot at once, and there is a day to notice it.
    With since: every combined price that counted at some time from then on, also the one that counted at since.
    Paying off someone's loan uses this, so that a report that was only briefly wrong can't take their coins.
    """
    if coin == EVR:
        return Decimal(1), Decimal(1)
    now = timezone.now()
    reports = _reports().filter(coin=coin, expires_at__gt=since or now).exclude(
        action__status=ChainAction.STATUS_FAILED,
    ).select_related('source')
    changes = combined_history(reports, now)
    if since is None:
        known = [change.price for change in changes]
    else:
        before = [change for change in changes if change.at <= since]
        known = [change.price for change in before[-1:] + [change for change in changes if change.at > since]]
    known = [price for price in known if price is not None]
    # Raises when there is no price now.
    known.append(trusted_price(coin))
    return min(known), max(known)


def live_pool_price(coin):
    from .pools import pool_price
    return pool_price(coin)


def _pool_coins():
    """Coins that can be swapped for EVR."""
    pairs = TokenPool.objects.here().filter(Q(coin_a=EVR) | Q(coin_b=EVR)).values_list('coin_a', 'coin_b')
    return {coin for pair in pairs for coin in pair if coin != EVR}


def _reports():
    return PriceReport.objects.filter(source__network_mode=get_current_network_mode())


def _reported_coins():
    return set(_reports().order_by().values_list('coin', flat=True).distinct())


def list_prices():
    """A PriceSummary for each coin that was ever reported or has an EVR pool."""
    live, pools = live_reports(), _pool_coins()
    return [
        PriceSummary(coin, live.get(coin, ()), live_pool_price(coin) if coin in pools else None)
        for coin in sorted(_reported_coins() | pools)
    ]


def suggested_coins():
    """Coins of the Counting House that a price would be useful for."""
    coins = _reported_coins() | _pool_coins() | set(LendingMarket.objects.here().values_list('coin', flat=True))
    return sorted(coins - {EVR})


# ---------- Sources ----------

def active_source(user):
    return PriceSource.objects.here().filter(reporter=user, is_active=True).select_related('open_action').first()


def _refuse_second_source(user):
    # With two sources, one person would count twice in the combined price.
    if active_source(user):
        raise ChainError('Each person can only have one price source that is turned on.')


def register_source(user, name, description='', *, fee_quote=None):
    """Issue a message channel to the reporter's own wallet. Returns the ChainAction."""
    name, description = str(name or '').strip(), str(description or '').strip()
    if not 1 <= len(name) <= 60:
        raise ChainError('Give the price source a name of up to 60 characters.')
    if len(description) > 500:
        raise ChainError('Use up to 500 characters for the description.')
    if PriceSource.objects.here().filter(name__iexact=name).exists():
        raise ChainError('Another price source already has that name. Choose a different one.')
    _refuse_second_source(user)
    issuer = require_issuer()
    service_fee = service_fees.quote(issuer).check(fee_quote)
    party = user_party(user)
    channel = new_name(issuer, CHANNEL_PATTERN)
    cid = publish_metadata(
        channel, name=name, type='Price source', kind='channel',
        use='A price channel of the Counting House of Quib Frontier. Its holder reports prices, and each one runs out.',
        description=description or f'Whoever holds this channel reports coin prices as {name}.',
        terms={
            'purpose': 'price reports',
            'source': name,
            'issued_to': party.change,
            'price_unit': 'EVR per coin',
            'report_valid_hours': str(int(VALID_FOR.total_seconds()) // 3600),
        },
    )
    build = AtomicTransaction(party)
    service_fee.add_to(build)
    build.issue_asset('channel', channel, party.change, metadata_cid=cid, owner=treasury_party(issuer))

    def record(action):
        # Again, in case the form was sent twice.
        _refuse_second_source(user)
        PriceSource.objects.create(
            name=name, reporter=user, channel_asset=channel, metadata_cid=cid, open_action=action,
        )
    return perform(user, 'price_source', f'Registered the price source {name}', build, details=service_fee.details(), record=record)


@undo_for('price_source')
def _undo_source(action):
    PriceSource.objects.filter(open_action=action).delete()


def set_source_active(source, is_active):
    """Turn a source on or off. Prices from one that is off no longer count."""
    if is_active and not source.is_active:
        _refuse_second_source(source.reporter)
    source.is_active = is_active
    source.save(update_fields=['is_active'])


# ---------- Reporting ----------

def _refuse_unusual(coin, price):
    known = {
        'the current price': combine(live_reports(coin).get(coin)),
        'the price in the swap pool': live_pool_price(coin) if coin in _pool_coins() else None,
    }
    for label, value in known.items():
        if value and abs(price - value) > value * UNUSUAL_CHANGE:
            raise UnusualPrice(
                f'{plain(price)} EVR is far from {label}, {plain(round(value, 8))} EVR. '
                'Check it, then confirm that it is right.'
            )


def report_price(user, coin, price, *, accept_unusual=False):
    """Publish a price on the reporter's channel. Returns the ChainAction."""
    coin = normalize_coin(coin)
    if coin == EVR:
        raise ChainError('Prices are in EVR, so EVR itself always costs 1. Choose another coin.')
    price = parse_amount(price, EVR, 'The price')
    source = active_source(user)
    if source is None:
        raise ChainError('Register a price source first, or turn yours on.')
    channel = source.channel_asset
    if not call('getassetdata', channel):
        raise ChainError('Your price source is not in a block yet. Try again in about a minute.')
    if not accept_unusual:
        _refuse_unusual(coin, price)

    party = user_party(user)
    held = spendable_outputs(party.addresses, channel)
    if not held:
        raise ChainError(f'Your wallet no longer holds {channel}, so you cannot report prices with it.')
    reported_at = timezone.now().replace(microsecond=0)
    expires_at = reported_at + VALID_FOR
    cid = publish_metadata(
        channel, name='Price report', type='Price report', kind='channel',
        use='One price report, sent as the message of a transfer of its channel. It runs out at expires_at.',
        description=f'{source.name} reports that 1 {coin} is worth {plain(price)} EVR.',
        terms={
            'coin': coin,
            'price_evr': plain(price),
            'reported_at': reported_at.isoformat(),
            'expires_at': expires_at.isoformat(),
            'source': source.name,
        },
    )
    build = AtomicTransaction(party)
    # Evrmore only recognizes a message when the channel returns to the address it was at.
    build.move(party, held[0].address, channel, 1, message=cid, expires=expires_at.timestamp())

    def record(action):
        PriceReport.objects.create(
            source=source, coin=coin, price_evr=price, metadata_cid=cid, action=action, expires_at=expires_at,
        )
    return perform(user, 'price_report', f'Reported {coin} at {plain(price)} EVR', build, record=record)


@undo_for('price_report')
def _undo_report(action):
    PriceReport.objects.filter(action=action).delete()


# ---------- History ----------

@dataclass(frozen=True)
class PriceChange:
    """The combined price from a moment on. report is None when a report ran out instead."""

    at: datetime
    price: Decimal | None
    report: PriceReport | None


def combined_history(reports, now):
    """Every change of the combined price, oldest first, worked out from the reports.

    Only sources that are on now count, so a source that was turned off no longer shows.
    """
    counted = [report for report in reports if report.source.is_active]
    events = [(report.created_at, 1, report.pk, report) for report in counted]
    events += [(report.expires_at, 0, report.pk, report) for report in counted if report.expires_at <= now]
    current, changes = {}, []
    for at, starts, _pk, report in sorted(events, key=lambda event: event[:3]):
        if starts:
            current[report.source_id] = report
        elif current.get(report.source_id) == report:
            del current[report.source_id]
        else:
            continue
        changes.append(PriceChange(at, combine(current.values()), report if starts else None))
    return changes


def coin_history(coin, limit=100):
    """The newest reports of a coin, and how the combined price changed over that time."""
    reports = _reports().filter(coin=coin).select_related('source', 'action')
    shown = list(reports[:limit])
    if not shown:
        return [], []
    start = shown[-1].created_at
    # Older reports that were still valid at the start count towards the first prices.
    counted = reports.filter(expires_at__gt=start)
    return shown, [change for change in combined_history(counted, timezone.now()) if change.at >= start]


# ---------- Checking a report on the network ----------

@dataclass(frozen=True)
class Finding:
    """One thing that was compared with the network."""

    label: str
    here: str
    found: str

    @property
    def matches(self):
        return self.here == self.found


def verify_report(report):
    """Read a report's transaction and file again, and compare them with what the site shows.

    Raises ChainError when the network or the file can't be read, which proves nothing.
    """
    if lookup_transaction(report.action.txid) == TRANSACTION_ABSENT:
        return [Finding('Transaction', report.action.txid, 'Not on the network')]
    channel = report.source.channel_asset
    sent = call('getrawtransaction', report.action.txid, True)
    output = _channel_output(sent, channel)
    asset = output.get('asset') or {}
    findings = [
        Finding('Channel', channel, asset.get('name') or 'Not in this transaction'),
        Finding('Sent by the holder of the channel', _address(output) or 'Nobody', _channel_origin(sent, channel)),
        Finding('Message', report.metadata_cid, asset.get('message') or 'None'),
        Finding('Valid until', _utc(report.expires_at), _utc(_from_unix(asset.get('expire_time')))),
    ]
    try:
        terms = fetch_metadata_json(asset.get('message') or report.metadata_cid).get('practice')
    except ValueError as exc:
        raise ChainError('The report is on the network, but its file could not be loaded from IPFS. Try again later.') from exc
    terms = terms if isinstance(terms, dict) else {}
    return findings + [
        Finding('Coin', report.coin, str(terms.get('coin') or 'None')),
        Finding('Price in EVR', plain(report.price_evr), str(terms.get('price_evr') or 'None')),
        Finding('Source', report.source.name, str(terms.get('source') or 'None')),
    ]


def _channel_output(sent, channel):
    """The script of the output that holds the channel asset, or an empty one."""
    for output in sent['vout']:
        script = output['scriptPubKey']
        if (script.get('asset') or {}).get('name') == channel:
            return script
    return {}


def _channel_origin(sent, channel):
    """The address the channel asset was at before this transaction."""
    for spent in sent['vin']:
        before = call('getrawtransaction', spent['txid'], True)
        script = before['vout'][spent['vout']]['scriptPubKey']
        if (script.get('asset') or {}).get('name') == channel:
            return _address(script)
    return 'Unknown'


def _address(script):
    return (script.get('addresses') or [''])[0]


def _from_unix(seconds):
    return datetime.fromtimestamp(int(seconds), UTC) if seconds else None


def _utc(moment):
    return f'{moment.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC' if moment else 'No end'
