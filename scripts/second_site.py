"""Another copy of the site, for the "other-sites" and "other-markets" scenarios of e2e_regtest.py and "elsewhere" and "others" of e2e_chain.py, which start it.

It has its own process and database, and does what it reads from standard input.
"""
import html
import json
import os
import re
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from e2e_chain import MemoryIPFS
from e2e_regtest import MODE, World, configure_django


def main():
    answers = os.fdopen(os.dup(1), 'w')
    os.dup2(2, 1)  # nothing else may get in between the answers
    workdir = Path(sys.argv[1])
    url, user, password = json.loads(os.environ['E2E_NODE'])
    configure_django(SimpleNamespace(url=url, user=user, password=password), workdir)
    from django.conf import settings
    settings.EVRLIGHT_RELAYS = [os.environ['E2E_RELAY']]

    from django.contrib.messages import get_messages
    from django.core.cache import cache
    from django.urls import reverse
    from django.utils import timezone

    from DeFi import shared_swaps
    from DeFi.models import SharedSwap, SharedSwapTrade
    from Listings import shared_markets
    from Listings.models import SharedMarketTrade, TradingPair
    from Listings.templatetags.market_tags import pair_label
    from Lucky import elsewhere, letters
    from Tome.rpc_client import using_network_mode
    site = World(None)
    client = site.client(site.buyer)

    def work():
        cache.delete('shared-swaps-read')
        for trade in SharedMarketTrade.objects.all():
            cache.delete(f'shared-market-look-{trade.pk}')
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

    def said(response):
        assert response.status_code in (200, 302), response.status_code
        return [str(message) for message in get_messages(response.wsgi_request)]

    def plain(amount):
        return None if amount is None else f'{Decimal(amount).normalize():f}'

    def open_market(base, quote):
        TradingPair.objects.create(base_token=base, quote_token=quote, network_mode=MODE)

    def look_markets():
        work()
        page, found = client.get(reverse('markets')).content.decode(), {}
        for market in shared_markets.markets(MODE):
            name, pair = f'{market.base_token}/{market.quote_token}', (market.base_token, market.quote_token)
            has_own = TradingPair.objects.filter(base_token=pair[0], quote_token=pair[1]).exists()
            url = reverse('dex_orderbook' if has_own else 'shared_market', args=[market.slug])
            assert f'<a href="{url}">{pair_label(*pair)}</a>' in page, f'{name} is not on the markets page'
            orders = list(shared_markets.current_orders(MODE, *pair))
            shown = client.get(url).content.decode()
            for order in orders:
                assert reverse('take_shared_order', args=[order.pk]) in shown, f'{order} is not on its page'
            assert not has_own or shown.count('class="other-site"') == len(orders)
            found[name] = {
                'orders': sorted([order.side, plain(order.price), plain(order.quantity)] for order in orders),
                'last': plain(market.last_price),
            }
        return found

    def chart(base, quote):
        """The prices in the chart on the page of a market that is only elsewhere."""
        page = client.get(reverse('shared_market', args=[f'{base}-{quote}'.lower()])).content.decode()
        return [plain(trade['price']) for trade in json.loads(re.search('id="chart-trades-data"[^>]*>(.*?)</script>', page)[1])]

    def go_to_best_offer(base, quote, side, quantity):
        """Name an amount on the trading page: where that leads, and the amount filled in there."""
        url = reverse('shared_market_best_offer', args=[f'{base}-{quote}'.lower()])
        page = client.post(url, {'side': side, 'quantity': quantity}, follow=True).content.decode()
        price = re.search(r'Price for one</span><span class="detail-value">([\d.]+) ', page)[1]
        return [plain(price), plain(re.search('name="quantity" value="([^"]+)"', page)[1])]

    def name_price(base, quote, side, price, quantity):
        """The first order of a market that was only elsewhere."""
        url = reverse('shared_market_limit_order', args=[f'{base}-{quote}'.lower()])
        return said(client.post(url, {'side': side, 'price': price, 'quantity': quantity}))

    def take_order(base, quote, side, quantity):
        """Fill (part of) the only order on one side of a market, the way a person does it on the page."""
        [order] = shared_markets.current_orders(MODE, base, quote).filter(side=side)
        url = reverse('take_shared_order', args=[order.pk])
        page = client.get(url).content.decode()
        assert f'Agree and {order.side_here}' in page
        terms = re.search('name="terms" value="([^"]+)"', page)[1]
        return said(client.post(url, {'terms': terms, 'quantity': quantity}))

    def market_state(is_late=False):
        """The newest trade, after another round of work. is_late: more than four minutes went by."""
        trades = SharedMarketTrade.objects.order_by('-pk')
        if is_late:
            trades.filter(pk=trades.first().pk).update(created_at=timezone.now() - timedelta(minutes=5))
        work()
        trade = trades.first()
        page = client.get(reverse('my_orders')).content.decode()
        assert trade.get_status_display() in page
        assert (reverse('withdraw_shared_trade', args=[trade.pk]) in page) == trade.can_withdraw
        return {'status': trade.status, 'error': trade.error, 'txid': trade.txid, 'half': trade.half}

    def withdraw():
        trade = SharedMarketTrade.objects.order_by('-pk').first()
        return said(client.post(reverse('withdraw_shared_trade', args=[trade.pk])))

    def casinos():
        work()
        page = client.get(reverse('dec_poker_lobby')).content.decode()
        found = [[one.title, one.url, one.coin] for one in elsewhere.open_elsewhere()]
        assert all(letters.place_name(url) in page for _title, url, _coin in found), 'the arcade does not show them'
        return found

    def casino_pass():
        page = client.get(reverse('casino_elsewhere', args=[elsewhere.open_elsewhere().get().pk])).content.decode()
        return re.search('name="pass" value="([^"]+)"', page)[1]

    def casino_pay(bill):
        """Look at a bill, pay it, and say where the browser goes from there."""
        url = reverse('casino_elsewhere_pay')
        assert 'You pay' in client.get(url, {'bill': bill}).content.decode()
        response = client.post(url, {'bill': bill})
        assert response.status_code == 302, said(response)
        assert client.post(url, {'bill': bill}).headers['Location'] == response.headers['Location'], 'it was paid twice'
        return response.headers['Location']

    def open_garden(title, coin):
        from Quibloom import test_game
        from Quibloom.models import Garden
        Garden.objects.filter(pk=test_game.open_garden(coin=coin).pk).update(title=title, network_mode=MODE)

    def games():
        from Casino import shared_games
        work()
        page = client.get(reverse('dec_poker_lobby')).content.decode()
        found = [one.title for one in shared_games.open_elsewhere()]
        assert all(title in page for title in found), 'the arcade does not show them'
        return found

    def game_pass(title):
        """What the arcade here shows about a game elsewhere, and the pass to it."""
        from Casino import shared_games
        game = shared_games.open_elsewhere().get(title=title)
        url = reverse('game_elsewhere', args=[game.site, game.kind, game.number])
        assert f'href="{url}"' in client.get(reverse('dec_poker_lobby')).content.decode(), 'the arcade has no Play button'
        return re.search('name="pass" value="([^"]+)"', client.get(url).content.decode())[1]

    def fill(letter):
        """Look at a request for coins, agree to it twice, and say where the browser goes from there."""
        url = reverse('arcade_fill')
        assert 'guest wallet' in client.get(url, {'letter': letter}).content.decode()
        assert client.post(url, {'letter': letter}).status_code == 200, 'it was sent without the password'
        agreed = {'letter': letter, 'confirm_password': 'e2e-only'}
        response = client.post(url, agreed)
        assert response.status_code == 302, said(response)
        assert client.post(url, agreed).headers['Location'] == response.headers['Location'], 'it was sent twice'
        return response.headers['Location']

    def browse(path, data):
        """What the browser of the player gets from this site. data: a form, or JSON as text."""
        accept = {'accept': 'application/json'} if '/api/' in path or path.endswith('/wallet/') and '/quibloom/' in path else {}
        if data is None:
            found = client.get(path, headers=accept)
        elif isinstance(data, str):
            found = client.post(path, data, content_type='application/json', headers=accept)
        else:
            found = client.post(path, data)
        return [found.status_code, found.headers.get('Location', ''), found.content.decode()]

    # Pools, lending and savings (chain_scenarios/others.py).

    def house_work():
        cache.delete('shared-swaps-read')
        cache.delete('practice-refresh')
        shared_swaps.exchange()

    def house_post(name, data, *args):
        """Send a form the way a person does. A form with a preview is sent twice, the second time with what the page filled in."""
        url = reverse(name, args=args)
        data = dict(data)
        if name == 'house_setup':
            data.setdefault('setup_network', MODE)
            data.setdefault('confirm_password', 'e2e-only')
        if name in ('open_pool', 'open_lending_market') or (
            name == 'manage_oracle' and data.get('action') == 'register'
        ):
            from Chain.service_fees import quote
            with using_network_mode(MODE):
                data.setdefault('root_service_fee', quote().token)
        if data.get('step') == 'preview':
            response = client.post(url, data)
            found = re.search(r'id="quote".*?</section>', response.content.decode(), re.S)
            assert found, f'{name} showed no numbers: {said(response)}'
            assert 'This is on another DeFi Tome site' in found.group() or data.get('is_own'), 'the page does not say where it is'
            url = html.unescape(re.search('action="([^"]+)"', found.group())[1])
            data = {key: html.unescape(value) for key, value in re.findall(r'name="(\w+)" value="([^"]*)"', found.group())}
            data.pop('csrfmiddlewaretoken')
        return said(client.post(url, data))

    def chain_page(name, *args):
        response = client.get(reverse(name, args=args))
        assert response.status_code == 200, response.status_code
        return response.content.decode()

    def house_items():
        from Chain.models import SharedItem
        with using_network_mode(MODE):
            return {f'{item.kind} {item.key}': [item.ref, item.data] for item in SharedItem.objects.here()}

    def house_request():
        from Chain.models import OutsideRequest
        request = OutsideRequest.objects.first()
        return request and [request.status, request.error, request.action.txid if request.action else '']

    def house_admin():
        site.buyer.user.is_staff = True
        site.buyer.user.save()

    def house_refresh():
        from Chain.actions import refresh_actions
        with using_network_mode(MODE):
            refresh_actions(limit=100)

    # Guarding a town of the other site (chain_scenarios/guards.py).
    from DeFi import calls
    from Frontier import guards
    from Frontier.models import Keeping
    listening = []

    def guard_listen(is_on):
        if is_on and not listening:
            listening.append(calls.answering())
            listening[0].__enter__()
        elif not is_on and listening:
            listening.pop().__exit__(None, None, None)

    def guard_offer(site, town):
        return guards.offer(MODE, site, town).title

    def guard_work():
        guards.work()
        return guard_state()

    def guard_again():
        guards.check_again(Keeping.objects.first())
        return guard_work()

    def guard_state():
        one = Keeping.objects.first()
        return [one.number, one.problem, one.pot, one.signed]

    actions = {
        'guard_ahead': lambda seconds: setattr(guards, '_latest', lambda at: at - seconds),
        'guard_again': guard_again, 'guard_listen': guard_listen, 'guard_offer': guard_offer, 'guard_work': guard_work, 'guard_state': guard_state,
        'house_work': house_work, 'house_post': house_post, 'chain_page': chain_page,
        'house_items': house_items, 'house_request': house_request, 'house_admin': house_admin,
        'house_refresh': house_refresh, 'game_pass': game_pass, 'fill': fill, 'browse': browse,
        'open_garden': open_garden, 'games': games,
        'casinos': casinos, 'casino_pass': casino_pass, 'casino_pay': casino_pay,
        'address': lambda: site.buyer.address, 'look': look, 'take': take, 'state': state, 'open_market': open_market,
        'chart': chart, 'go_to_best_offer': go_to_best_offer, 'name_price': name_price,
        'look_markets': look_markets, 'take_order': take_order, 'market_state': market_state, 'withdraw': withdraw,
    }
    # Files of this site are only in its memory, under the same names as on IPFS.
    files = MemoryIPFS()
    with (
        patch('Media.kubo_api.KuboAPIUploader.upload_bytes', side_effect=files.upload),
        patch('Media.kubo_api.KuboAPIUploader.download_json', side_effect=files.json),
    ):
        for line in sys.stdin:
            name, *arguments = json.loads(line)
            answers.write(json.dumps(actions[name](*arguments)) + '\n')
            answers.flush()


if __name__ == '__main__':
    main()
