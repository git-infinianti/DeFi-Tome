"""Public EVR/USD market reference, independent of the selected chain.

Only the scheduled job contacts the providers. Web workers read one atomic
snapshot beside the site's database (both Docker services share that volume).
Nothing here is a wallet balance, price oracle, or settlement input.
"""
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

import requests
from decouple import config
from django.conf import settings

COINGECKO = 'coingecko'
COINMARKETCAP = 'coinmarketcap'
SOURCES = (COINMARKETCAP, COINGECKO)
FRESH_FOR = timedelta(minutes=30)
FUTURE_TOLERANCE = timedelta(minutes=5)
MAX_SPREAD = Decimal('0.10')
FILENAME = 'evr-usd-price.json'
TIMEOUT = (3, 5)


def snapshot_path():
    name = str(settings.DATABASES['default']['NAME'])
    if name == ':memory:' or name.startswith('file:memory'):
        return None
    return Path(name).parent / FILENAME


def _now():
    return datetime.now(timezone.utc)


def _stamp(value):
    if not isinstance(value, str):
        raise ValueError('Missing source timestamp')
    when = datetime.fromisoformat(value)
    if when.tzinfo is None:
        raise ValueError('Missing source timezone')
    return when.astimezone(timezone.utc)


def _quote(price, updated, now):
    value = Decimal(str(price))
    # Guard against malformed, non-finite and pathological upstream numbers.
    if not value.is_finite() or not Decimal('1e-18') <= value <= Decimal('1e9'):
        raise ValueError('Invalid EVR price')
    if updated > now + FUTURE_TOLERANCE:
        raise ValueError('Future source timestamp')
    return {'price': str(value), 'updated_at': updated.isoformat()}


def _get(url, params, headers):
    response = requests.get(url, params=params, headers={'Accept': 'application/json', **headers},
                            timeout=TIMEOUT, allow_redirects=False)
    if response.status_code != 200:
        # Don't expose provider errors/headers or API credentials in logs.
        raise ValueError(f'Provider HTTP {response.status_code}')
    return response.json(parse_float=Decimal)


def coingecko(now):
    key = config('COINGECKO_DEMO_API_KEY', default='')
    payload = _get('https://api.coingecko.com/api/v3/simple/price', {
        'ids': 'evrmore', 'vs_currencies': 'usd', 'include_last_updated_at': 'true', 'precision': 'full',
    }, {'x-cg-demo-api-key': key} if key else {})
    coin = payload['evrmore']
    timestamp = coin['last_updated_at']
    if type(timestamp) is not int:
        raise ValueError('Invalid CoinGecko timestamp')
    return _quote(coin['usd'], datetime.fromtimestamp(timestamp, timezone.utc), now)


def coinmarketcap(now):
    key = config('CMC_PRO_API_KEY', default='')
    base = 'https://pro-api.coinmarketcap.com' + ('' if key else '/public-api')
    payload = _get(base + '/v3/cryptocurrency/quotes/latest', {'id': '31424', 'convert': 'USD'},
                   {'X-CMC_PRO_API_KEY': key} if key else {})
    if str(payload['status']['error_code']) != '0':
        raise ValueError('CoinMarketCap returned an error')
    data = payload['data']
    if isinstance(data, dict):
        data = list(data.values())
    coin = next((row for row in data if str(row.get('id')) == '31424' and row.get('slug') == 'evrmore'
                 and row.get('symbol') == 'EVR'), None)
    if not coin:
        raise ValueError('Evrmore not returned by CoinMarketCap')
    quotes = coin['quote']
    # The public v3 API returns a list of currency quotes; keyed responses
    # can also represent them by currency code.
    usd = quotes.get('USD') if isinstance(quotes, dict) else next(
        (row for row in quotes if row.get('symbol') == 'USD' or str(row.get('id')) == '2781'), None)
    if not usd:
        raise ValueError('USD quote not returned by CoinMarketCap')
    return _quote(usd['price'], _stamp(usd['last_updated']), now)


def read_snapshot(path=None, *, now=None):
    now = now or _now()
    path = path if path is not None else snapshot_path()
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        found = {}
        for source in SOURCES:
            try:
                stored = data['quotes'][source]
                found[source] = _quote(stored['price'], _stamp(stored['updated_at']), now)
                found[source]['cached'] = bool(stored.get('cached'))
            except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError, OverflowError):
                continue
        return found
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def refresh(path=None, *, now=None):
    """Refresh once for both chains; retain valid previous data on an outage."""
    now = now or _now()
    path = path if path is not None else snapshot_path()
    if path is None:
        raise ValueError('A persistent site database is required for the price snapshot')
    quotes = read_snapshot(path, now=now)
    failures = []
    for source, fetch in ((COINMARKETCAP, coinmarketcap), (COINGECKO, coingecko)):
        try:
            quote = fetch(now)
            if source in quotes and _stamp(quote['updated_at']) < _stamp(quotes[source]['updated_at']):
                raise ValueError('Provider returned an older quote')
            quotes[source] = {**quote, 'cached': False}
        except (requests.RequestException, ValueError, KeyError, TypeError, InvalidOperation,
                AttributeError, OverflowError, OSError):
            failures.append(source)
            if source in quotes:
                quotes[source]['cached'] = True
    write_snapshot(path, {'quotes': quotes})
    return failures


def write_snapshot(path, data):
    # Replace atomically so a web worker can never read partially written JSON.
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def display_amount(price):
    return format(Decimal(format(price, '.8g')).normalize(), 'f')


def reference(*, now=None, path=None):
    """Render only; never calls the internet or reads the active network."""
    now = now or _now()
    quotes = read_snapshot(path, now=now)
    sources, fresh = [], []
    for source in SOURCES:
        row = quotes.get(source, {})
        item = {'name': source, 'price': None, 'updated': None, 'stale': False, 'cached': False}
        if row:
            value, when = Decimal(row['price']), _stamp(row['updated_at'])
            stale = now - when > FRESH_FOR
            item.update(price=display_amount(value), updated=when, stale=stale, cached=row.get('cached', False))
            if not stale:
                fresh.append(value)
        sources.append(item)
    value, spread, usd_rate = None, None, None
    if fresh:
        if len(fresh) > 1 and max(fresh) > min(fresh) * (1 + MAX_SPREAD):
            spread = f'${display_amount(min(fresh))}–${display_amount(max(fresh))}'
        else:
            usd_rate = sum(fresh) / len(fresh)
            value = display_amount(usd_rate)
    return {'price': value, 'usd_rate': usd_rate, 'range': spread, 'source_count': len(fresh), 'sources': sources}


def for_request(request):
    if not hasattr(request, '_evr_market_reference'):
        request._evr_market_reference = reference()
    return request._evr_market_reference
