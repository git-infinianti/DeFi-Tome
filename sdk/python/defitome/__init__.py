"""A client for version 1 of the DeFi Tome API, using only the standard library.

    from defitome import Client
    tome = Client('https://tome.example.com', api_key=None)
    tome.info()
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

__all__ = ('Client', 'ApiError', 'RateLimited', 'VersionMismatch', 'MAX_PAGE', '__version__')
__version__ = '1.1.0'
API_MAJOR = '1'
MAX_PAGE = 100
# Never wait longer than this for a rate limit before giving up.
LONGEST_WAIT = 120


class ApiError(Exception):
    """The site answered with an error. status is the HTTP status, error the site's own text."""

    def __init__(self, status, error):
        super().__init__(f'{status}: {error}')
        self.status = status
        self.error = error


class RateLimited(ApiError):
    """Too many requests from this address this minute."""

    def __init__(self, status, error, retry_after):
        super().__init__(status, error)
        self.retry_after = retry_after


class VersionMismatch(ApiError):
    """The site answered with another major version of the API."""


class Client:
    """One DeFi Tome site. api_key is needed only for execute()."""

    def __init__(self, base_url, api_key=None, *, timeout=30, retries=2, opener=None, sleep=time.sleep):
        self.base_url = base_url.rstrip('/') + '/api/v1/'
        self.api_key = api_key
        self.timeout = timeout
        self.retries = retries
        self._open = opener or urllib.request.urlopen
        self._sleep = sleep

    # ---------- About ----------

    def info(self):
        """The API's version and the chain the site's node follows."""
        return self._get('info/')

    def openapi(self):
        """The OpenAPI document of the stable endpoints."""
        return self._get('openapi.json', strip=False)

    # ---------- Assets ----------

    def assets(self, asset='*', *, verbose=False, count=50, start=0):
        """One page of assets. asset may end in * for every name that starts with it."""
        if not 1 <= count <= MAX_PAGE:
            raise ValueError(f'count must be from 1 to {MAX_PAGE}.')
        return self._get('assets/', asset=asset, verbose='true' if verbose else 'false', count=count, start=start)

    def iter_assets(self, asset='*', *, verbose=False, page=MAX_PAGE):
        """Every matching asset, a page at a time. Yields what each page lists."""
        start = 0
        while True:
            found = self.assets(asset, verbose=verbose, count=page, start=start)['assets'] or []
            items = list(found.items()) if isinstance(found, dict) else list(found)
            yield from items
            if len(items) < page:
                return
            start += page

    def asset(self, name):
        """One asset, with its metadata from IPFS when it has some."""
        # Sub-asset names keep their slash: the site reads the rest of the path as the name.
        return self._get(f'assets/{urllib.parse.quote(str(name), safe="/")}/')

    # ---------- The chain ----------

    def blockchain_info(self):
        return self._get('blockchain/info/')['blockchain']

    def block(self, block_hash, verbosity=1):
        return self._get(f'blockchain/block/{_segment(block_hash)}/', verbosity=verbosity)['block']

    def address_balance(self, address):
        return self._get(f'blockchain/address/{_segment(address)}/balance/')['balance']

    def address_transactions(self, address, start=None, end=None):
        return self._get(f'blockchain/address/{_segment(address)}/transactions/', start=start, end=end)['transactions']

    def address_utxos(self, address):
        return self._get(f'blockchain/address/{_segment(address)}/utxos/')['utxos']

    # ---------- Node commands ----------

    def procedures(self):
        """The node commands an API key may run, by category."""
        return self._get('rpc/procedures/')['catalog']

    def execute(self, procedure, *params):
        """Run one allowed node command with an API key. Returns what the node answered."""
        if not self.api_key:
            raise ValueError('Running a node command needs an API key.')
        body = json.dumps({'procedure': procedure, 'params': list(params)}).encode()
        return self._call('POST', 'rpc/execute/', body=body, retries=0)['result']

    # ---------- Requests ----------

    def _get(self, path, strip=True, **query):
        query = {name: value for name, value in query.items() if value is not None}
        if query:
            path += '?' + urllib.parse.urlencode(query)
        return self._call('GET', path, strip=strip, retries=self.retries)

    def _call(self, method, path, body=None, strip=True, retries=0):
        headers = {'Accept': 'application/json', 'User-Agent': f'defitome-python/{__version__}'}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        if self.api_key:
            headers['Authorization'] = f'Bearer {self.api_key}'
        request = urllib.request.Request(self.base_url + path, data=body, headers=headers, method=method)
        while True:
            try:
                status, answer_headers, raw = self._send(request)
            except RateLimited as limited:
                if retries <= 0 or limited.retry_after > LONGEST_WAIT:
                    raise
                retries -= 1
                self._sleep(limited.retry_after)
                continue
            version = answer_headers.get('API-Version')
            if version is not None and version != API_MAJOR:
                raise VersionMismatch(status, f'The site speaks API version {version}, this client {API_MAJOR}.')
            data = _json(status, raw)
            if strip and isinstance(data, dict):
                data = {name: value for name, value in data.items() if name != 'success'}
            return data

    def _send(self, request):
        try:
            with self._open(request, timeout=self.timeout) as answer:
                return answer.status, answer.headers, answer.read()
        except urllib.error.HTTPError as failed:
            raw = failed.read()
            try:
                error = json.loads(raw).get('error') or failed.reason
            except (ValueError, AttributeError):
                error = failed.reason
            if failed.code == 429:
                raise RateLimited(429, error, _seconds(failed.headers.get('Retry-After'))) from None
            raise ApiError(failed.code, error) from None


def _segment(value):
    return urllib.parse.quote(str(value), safe='')


def _seconds(text):
    try:
        return max(0, int(text))
    except (TypeError, ValueError):
        return 60


def _json(status, raw):
    try:
        data = json.loads(raw)
    except ValueError:
        raise ApiError(status, 'The site did not answer with JSON.') from None
    if isinstance(data, dict) and data.get('success') is False:
        raise ApiError(status, data.get('error') or 'Unknown error')
    return data
