"""Where the pages of the old practice area are now: the Counting House of Quib Frontier (Frontier/house_urls.py)."""
import re
from urllib.parse import quote

from django.http import Http404, HttpResponsePermanentRedirect

HOUSE = '/arcade/frontier/counting-house/'

# Old path under /defi/, new path under the Counting House. The first that matches counts.
MOVED = (
    (r'testnet/?', ''),
    (r'testnet/setup/', 'setup/'),
    (r'testnet/transactions/', 'history/'),
    (r'testnet/pools/open/', 'pools/open/'),
    (r'testnet/swap/', 'swap/'),
    (r'testnet/liquidity/', 'liquidity/'),
    (r'testnet/claim-fees/', 'claim-fees/'),
    (r'oracle/?', 'prices/'),
    (r'oracle/price-feeds/', 'prices/'),
    (r'oracle/submit-price/', 'prices/report/'),
    (r'oracle/manage/', 'prices/sources/'),
    (r'oracle/price-history/(?P<rest>.+)', 'prices/history/{rest}'),
    (r'lending', 'lending/'),
    (r'lending/(?P<rest>.*)', 'lending/{rest}'),
    (r'rates/?', 'savings/'),
    (r'rates/open/', 'savings/open/'),
    (r'rates/fund/', 'savings/fund/'),
    (r'rates/fixed-bond/purchase/', 'savings/fixed/'),
    (r'rates/variable-savings/open/', 'savings/changing/'),
    (r'rates/bond/redeem/(?P<rest>[^/]+)/', 'savings/redeem/{rest}/'),
    (r'rates/savings/withdraw/(?P<rest>[^/]+)/', 'savings/withdraw/{rest}/'),
)


def new_path(old):
    """The path of the same page in the Counting House, or None if it had none."""
    for pattern, path in MOVED:
        found = re.fullmatch(pattern, old)
        if found:
            return HOUSE + path.format(rest=quote(found.groupdict().get('rest') or '', safe='/'))
    return None


def to_counting_house(request, old):
    path = new_path(old)
    if path is None:
        raise Http404('This page is gone.')
    query = request.META.get('QUERY_STRING', '')
    # Forms sent to an old address arrive whole.
    return HttpResponsePermanentRedirect(path + (f'?{query}' if query else ''), preserve_request=True)
