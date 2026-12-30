"""Another copy of the site, for the "other-sites" scenario of e2e_regtest.py, which starts it.

It has its own process, database and key, and does what it reads from standard input.
"""
import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from e2e_regtest import MODE, World, configure_django


def main():
    answers = os.fdopen(os.dup(1), 'w')
    os.dup2(2, 1)  # nothing else may get in between the answers
    workdir = Path(sys.argv[1])
    url, user, password = json.loads(os.environ['E2E_NODE'])
    configure_django(SimpleNamespace(url=url, user=user, password=password), workdir)
    from django.conf import settings
    settings.EVRLIGHT_RELAYS = [os.environ['E2E_RELAY']]

    from django.core.cache import cache
    from django.urls import reverse

    from DeFi import shared_swaps
    from DeFi.models import SharedSwap, SharedSwapTrade
    site = World(None)
    client = site.client(site.buyer)

    def work():
        cache.delete('shared-swaps-read')
        shared_swaps.exchange()

    def look():
        work()
        page = client.get(reverse('available_swap_offers')).content.decode()
        shown = list(shared_swaps.current(MODE))
        assert page.count('Offered on another DeFi Tome site') == len(shown)
        return [[swap.item, f'{Decimal(swap.price).normalize():f}', swap.want] for swap in shown]

    def take(item):
        shared = SharedSwap.objects.get(item=item, is_open=True)
        page = reverse('accept_shared_swap', args=[shared.pk])
        assert 'Agree and swap' in client.get(page).content.decode()
        client.post(page)
        trade = SharedSwapTrade.objects.filter(item=item).first()
        return trade.status if trade else 'nothing'

    def state(item):
        work()
        trade = SharedSwapTrade.objects.filter(item=item).first()
        assert client.get(reverse('my_swap_history')).status_code == 200
        return [trade.status, trade.error]

    actions = {'address': lambda: site.buyer.address, 'look': look, 'take': take, 'state': state}
    for line in sys.stdin:
        name, *arguments = json.loads(line)
        answers.write(json.dumps(actions[name](*arguments)) + '\n')
        answers.flush()


if __name__ == '__main__':
    main()
