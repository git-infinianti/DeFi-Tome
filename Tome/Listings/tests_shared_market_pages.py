"""The pages for markets and orders on other copies of the site."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from DeFi.shared_swaps import SharedSwapError
from Settings.networks import set_site_network
from User.testing import confirm_password_recently

from . import views
from .models import LimitOrder, OrderExecution, SharedMarketTrade, SharedOrder, TradingPair

ADDRESS = 'mfWxJ45yp2SFn7UciZyNpvDKrzbhyfKrY8'
TXID = 'ab' * 32


def current_orders(network_mode, base=None, quote=None):
    orders = SharedOrder.objects.filter(network_mode=network_mode, is_open=True)
    if base:
        orders = orders.filter(base_token=base)
    return orders.filter(quote_token=quote) if quote else orders


def markets(network_mode):
    found = []
    for base, quote in sorted(set(current_orders(network_mode).order_by().values_list('base_token', 'quote_token'))):
        orders = current_orders(network_mode, base, quote)
        sells = [order.price for order in orders if order.side == 'sell']
        buys = [order.price for order in orders if order.side == 'buy']
        found.append(SimpleNamespace(
            base_token=base, quote_token=quote, slug=TradingPair.build_pair_slug(base, quote),
            sell_count=len(sells), buy_count=len(buys), best_sell=min(sells, default=None),
            best_buy=max(buys, default=None), last_price=None, last_trade_at=None,
        ))
    return found


@override_settings(EVRLIGHT_RELAYS=['wss://relay.invalid'])
class SharedMarketPageCase(TestCase):
    def setUp(self):
        # What the engine finds is its own tests' business.
        for name, fake in (('current_orders', current_orders), ('markets', markets)):
            self.enterContext(patch.object(views.shared_markets, name, fake))
        self.take = self.enterContext(patch.object(views.shared_markets, 'take'))
        self.withdraw = self.enterContext(patch.object(views.shared_markets, 'withdraw'))
        self.enterContext(patch.object(views, 'normalize_amount_for_asset', side_effect=self.two_decimals))
        self.can_send = self.enterContext(patch('DeFi.shared_swaps.can_send', return_value=True))
        self.ann = User.objects.create_user('ann', password='x')
        self.ben = User.objects.create_user('ben', password='x')
        self.pair = TradingPair.objects.create(base_token='GOLD', quote_token='EVR', network_mode='testnet')
        self.book = reverse('dex_orderbook', args=[self.pair.pair_slug])
        self.client.force_login(self.ben)
        confirm_password_recently(self.client)

    @staticmethod
    def two_decimals(raw, symbol, network_mode=None, **kwargs):
        with patch('Wallet.asset_units.get_asset_units', return_value=2):
            from Wallet.asset_units import normalize_amount_for_asset
            return normalize_amount_for_asset(raw, symbol, network_mode, **kwargs)

    def order(self, side='sell', price='2', quantity='10', base='GOLD', quote='EVR', network='testnet', **changes):
        return SharedOrder.objects.create(**{
            'site': 'ab' * 32, 'order_id': str(SharedOrder.objects.count()), 'network_mode': network,
            'base_token': base, 'quote_token': quote, 'side': side, 'price': Decimal(price),
            'quantity': Decimal(quantity), 'address': ADDRESS, 'seen_at': timezone.now(), **changes,
        })

    def url(self, order):
        return reverse('take_shared_order', args=[order.pk])


class OrderBookTests(SharedMarketPageCase):
    def local(self, side, price):
        return LimitOrder.objects.create(
            user=self.ann, trading_pair=self.pair, side=side, price=Decimal(price), quantity=Decimal(5),
        )

    def prices(self, side):
        return [str(row['price'].normalize()) for row in self.client.get(self.book).context[f'{side}_orders']]

    def test_sorted_in_by_price(self):
        for price in ('1', '3'):
            self.local('sell', price)
            self.local('buy', price)
        shared = self.order('sell', '2')
        self.order('buy', '2')
        self.assertEqual(self.prices('sell'), ['1', '2', '3'])
        self.assertEqual(self.prices('buy'), ['3', '2', '1'])
        response = self.client.get(self.book)
        self.assertContains(response, self.url(shared))
        self.assertContains(response, 'class="other-site"', 2)

    def test_orders_here_come_first_and_twenty_are_shown(self):
        self.order('sell', '1')
        self.local('sell', '1')
        for price in range(2, 30):
            self.order('sell', str(price))
        rows = self.client.get(self.book).context['sell_orders']
        self.assertEqual(len(rows), 20)
        self.assertIsNone(rows[0]['shared'])
        self.assertIsNotNone(rows[1]['shared'])

    def test_only_this_market_on_this_network(self):
        self.order(base='SILVER')
        self.order(quote='SILVER')
        self.order(network='mainnet')
        response = self.client.get(self.book)
        self.assertEqual(response.context['sell_orders'], [])
        self.assertNotContains(response, 'Other site')

    def test_not_in_what_a_market_order_can_buy(self):
        self.order('sell', '1')
        with patch.object(views, '_get_stored_user_token_balance', return_value=Decimal(100)):
            self.assertEqual(self.client.get(self.book).context['market_buy_capacity'], '0')

    def test_says_that_orders_are_shared(self):
        text = 'Open orders are also shown on other DeFi Tome sites'
        self.assertContains(self.client.get(self.book), text)
        with self.settings(EVRLIGHT_RELAYS=[]):
            self.assertNotContains(self.client.get(self.book), text)
        self.can_send.return_value = False
        self.assertNotContains(self.client.get(self.book), text)


class MarketsTests(SharedMarketPageCase):
    title = 'On other DeFi Tome sites'

    def test_hidden_without_markets(self):
        self.order(network='mainnet')
        self.assertNotContains(self.client.get(reverse('markets')), self.title)

    def test_links_to_the_book_here_or_to_its_own_page(self):
        self.order()
        self.order(base='SILVER')
        response = self.client.get(reverse('markets'))
        self.assertContains(response, self.title)
        self.assertEqual(
            [row['url'] for row in response.context['other_markets']],
            [self.book, reverse('shared_market', args=['silver-evr'])],
        )
        TradingPair.objects.update(is_active=False)
        response = self.client.get(reverse('markets'))
        self.assertEqual(response.context['other_markets'][0]['url'], reverse('shared_market', args=['gold-evr']))

    def test_filter(self):
        self.order()
        self.order(base='SILVER')
        for wanted, names in (('SILVER', ['SILVER']), ('EVR', ['GOLD', 'SILVER']), ('FAVORITES', [])):
            rows = self.client.get(reverse('markets'), {'filter': wanted}).context['other_markets']
            self.assertEqual([row['market'].base_token for row in rows], names)

    def test_page_of_a_market_elsewhere(self):
        cheap, dear = self.order(base='SILVER', price='1'), self.order(base='SILVER', price='3')
        buyer = self.order('buy', base='SILVER', price='0.5')
        other = self.order(base='TIN')
        response = self.client.get(reverse('shared_market', args=['silver-evr']))
        self.assertEqual([row['shared'] for row in response.context['sell_orders']], [cheap, dear])
        self.assertEqual([row['shared'] for row in response.context['buy_orders']], [buyer])
        self.assertTemplateUsed(response, 'listings/dex_orderbook.html')
        self.assertContains(response, '<option value="/listings/shared/silver-evr/" selected data-asset="SILVER EVR">')
        self.assertContains(response, '<option value="/listings/shared/tin-evr/"  data-asset="TIN EVR">')
        self.assertNotContains(response, 'Stop loss</button>')
        self.assertContains(response, self.url(cheap))
        self.assertNotContains(response, self.url(other))

    def test_page_when_the_market_is_here_or_gone(self):
        self.order()
        self.assertRedirects(
            self.client.get(reverse('shared_market', args=['gold-evr'])), self.book, fetch_redirect_response=False,
        )
        self.assertRedirects(self.client.get(reverse('shared_market', args=['tin-evr'])), reverse('markets'))


class TradeElsewhereTests(SharedMarketPageCase):
    """The trading page of a market that is only on other sites."""

    def setUp(self):
        super().setUp()
        self.cheap = self.order(base='SILVER', price='1', quantity='3')
        self.order(base='SILVER', price='2')
        self.high = self.order('buy', base='SILVER', price='0.5')
        self.page = reverse('shared_market', args=['silver-evr'])
        self.limit = reverse('shared_market_limit_order', args=['silver-evr'])
        self.best = reverse('shared_market_best_offer', args=['silver-evr'])

    def test_market_goes_to_the_best_order(self):
        for side, order in (('buy', self.cheap), ('sell', self.high)):
            self.assertRedirects(
                self.client.post(self.best, {'side': side, 'quantity': '1.5'}), f'{self.url(order)}?quantity=1.5',
            )
        response = self.client.get(self.url(self.cheap), {'quantity': '1.5'})
        self.assertContains(response, 'value="1.5"')
        response = self.client.get(self.url(self.cheap), {'quantity': '5'})
        self.assertContains(response, 'value="3"')
        self.assertContains(response, 'The best offer is for 3 SILVER')
        for wrong in ('x', '-1', '0.001'):
            self.assertContains(self.client.get(self.url(self.cheap), {'quantity': wrong}), 'value="3"')
        self.take.assert_not_called()

    def test_market_when_nobody_is_there(self):
        self.high.delete()
        self.assertRedirects(self.client.post(self.best, {'side': 'sell', 'quantity': '1'}), self.page)

    def test_an_order_at_ones_own_price_opens_the_market_here(self):
        def order(user, pair, side, price, quantity):
            return LimitOrder.objects.create(user=user, trading_pair=pair, side=side, price=price, quantity=quantity)
        with (
            patch.object(views, '_create_reserved_limit_order', side_effect=order),
            patch.object(views, 'record_market_stage_event'), patch.object(views, '_match_order', return_value=''),
        ):
            response = self.client.post(self.limit, {'side': 'buy', 'price': '0.7', 'quantity': '2'})
        pair = TradingPair.objects.get(base_token='SILVER')
        self.assertRedirects(response, reverse('dex_orderbook', args=[pair.pair_slug]))
        self.assertEqual((pair.quote_token, pair.is_active, pair.created_by), ('EVR', True, self.ben))
        self.assertEqual(LimitOrder.objects.get().trading_pair, pair)

    def test_an_order_that_fails_opens_nothing(self):
        with patch.object(views, '_create_reserved_limit_order', side_effect=ValueError('Not enough EVR.')):
            response = self.client.post(self.limit, {'side': 'buy', 'price': '0.7', 'quantity': '2'}, follow=True)
        self.assertRedirects(response, self.page)
        self.assertContains(response, 'Not enough EVR.')
        self.assertFalse(TradingPair.objects.filter(base_token='SILVER').exists())

    def test_a_market_an_admin_closed_stays_closed(self):
        TradingPair.objects.create(base_token='SILVER', quote_token='EVR', network_mode='testnet', is_active=False)
        self.assertNotContains(self.client.get(self.page), 'data-tab="limit"')
        with patch.object(views, '_create_reserved_limit_order') as create:
            self.assertRedirects(self.client.post(self.limit, {'side': 'buy', 'price': '1', 'quantity': '1'}), self.page)
        create.assert_not_called()
        self.assertFalse(TradingPair.objects.get(base_token='SILVER').is_active)

    def test_past_prices_from_there_are_in_the_chart(self):
        with patch.object(views.shared_markets, 'past_prices', return_value=[[100, '1.5']]):
            response = self.client.get(self.page)
            self.assertEqual(response.context['chart_trades'], [{'time': 100, 'price': '1.5'}])
            self.assertContains(response, "This site can't check them")
            # Never mixed with trades that happened here.
            OrderExecution.objects.create(trading_pair=self.pair, buyer=self.ann, seller=self.ben, price=2, quantity=1)
            response = self.client.get(self.book)
            self.assertEqual([trade['price'] for trade in response.context['chart_trades']], ['2.00000000'])
            self.assertNotContains(response, "This site can't check them")

    def test_balances(self):
        with (
            patch.object(views, 'get_asset_units', return_value=2),
            patch.object(views, '_fetch_user_token_balance', return_value=(Decimal(2), None)),
        ):
            data = self.client.get(reverse('shared_market_balances', args=['silver-evr'])).json()
        self.assertEqual((data['quote_available_balance'], data['market_buy_capacity']), ('2', '2'))
        self.assertEqual(self.client.get(reverse('shared_market_balances', args=['lead-evr'])).status_code, 404)


class TakeOrderTests(SharedMarketPageCase):
    def post(self, order, quantity='4', **data):
        return self.client.post(
            self.url(order), {'quantity': quantity, 'terms': views._shared_order_terms(order), **data},
        )

    def test_what_is_given_and_got(self):
        response = self.client.get(self.url(self.order('sell')))
        self.assertContains(response, 'data-total>20<')
        self.assertContains(response, 'data-quantity>10<')
        self.assertContains(response, 'Agree and buy')
        self.assertNotContains(response, 'real coins')
        self.assertContains(self.client.get(self.url(self.order('buy'))), 'Agree and sell')

    def test_taken(self):
        order = self.order()
        self.assertRedirects(self.post(order), reverse('my_orders'))
        self.take.assert_called_once_with(self.ben, order, Decimal(4))

    def test_asks_for_the_password(self):
        order = self.order()
        self.client.force_login(self.ann)
        self.assertContains(self.post(order), 'password')
        self.take.assert_not_called()
        self.client.logout()
        self.assertEqual(self.post(order).status_code, 302)
        self.take.assert_not_called()

    def test_bad_amounts(self):
        order = self.order()
        for quantity in ('', 'x', '0', '-1', '1.234', 'nan', 'inf', '1e500', '10.01'):
            with self.subTest(quantity):
                response = self.post(order, quantity)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.context['messages']), 1)
        self.take.assert_not_called()

    def test_totals_without_javascript(self):
        response = self.post(self.order(), '4', update='1')
        self.assertContains(response, 'data-total>8<')
        self.take.assert_not_called()

    def test_changed_while_looking(self):
        order = self.order()
        terms = views._shared_order_terms(order)
        SharedOrder.objects.update(price=Decimal(9))
        self.assertContains(self.post(order, terms=terms), 'has changed since')
        self.take.assert_not_called()

    def test_refused(self):
        self.take.side_effect = SharedSwapError('You need more EVR.')
        response = self.post(self.order(), '4')
        self.assertContains(response, 'You need more EVR.')
        self.assertContains(response, 'value="4"')

    def test_when_it_cannot_be_taken(self):
        order = self.order()
        self.can_send.return_value = False
        response = self.client.get(self.url(order))
        self.assertContains(response, 'You can only look at this one here')
        self.assertNotContains(response, 'Agree and buy')
        SharedOrder.objects.update(is_open=False)
        response = self.client.get(self.url(order))
        self.assertContains(response, 'This order has ended')
        self.assertNotContains(response, 'Agree and buy')

    def test_networks_never_mix(self):
        real, test = self.order(network='mainnet'), self.order()
        self.assertEqual(self.client.get(self.url(real)).status_code, 404)
        self.assertEqual(self.post(real).status_code, 404)
        self.take.assert_not_called()
        set_site_network('mainnet')
        self.assertContains(self.client.get(self.url(real)), 'This is a trade with real coins.')
        self.assertEqual(self.client.get(self.url(test)).status_code, 404)


class MyOrdersTests(SharedMarketPageCase):
    def trade(self, user=None, status='unanswered', network='testnet', **changes):
        return SharedMarketTrade.objects.create(**{
            'user': user or self.ben, 'site': 'ab' * 32, 'order_id': '1', 'network_mode': network,
            'base_token': 'GOLD', 'quote_token': 'EVR', 'side': 'buy', 'price': Decimal(2), 'quantity': Decimal(4),
            'maker_address': ADDRESS, 'address': ADDRESS, 'half': '00', 'status': status, **changes,
        })

    def withdraw_url(self, trade):
        return reverse('withdraw_shared_trade', args=[trade.pk])

    def test_shown(self):
        loose, done = self.trade(error='No answer came.'), self.trade(status='completed', txid=TXID)
        hers, real = self.trade(user=self.ann), self.trade(network='mainnet')
        response = self.client.get(reverse('my_orders'))
        self.assertEqual(list(response.context['shared_trades']), [done, loose])
        for text in ('Buy 4 <span', 'data-asset="GOLD"', '8 EVR', 'No answer came.', TXID, self.withdraw_url(loose)):
            self.assertContains(response, text)
        for trade in (done, hers, real):
            self.assertNotContains(response, self.withdraw_url(trade))

    def test_withdraw(self):
        trade = self.trade()
        self.assertEqual(self.client.get(self.withdraw_url(trade)).status_code, 405)
        self.assertRedirects(self.client.post(self.withdraw_url(trade)), reverse('my_orders'))
        self.withdraw.assert_called_once_with(self.ben, trade)
        self.withdraw.side_effect = SharedSwapError('The node is away.')
        self.assertContains(self.client.post(self.withdraw_url(trade), follow=True), 'The node is away.')

    def test_withdraw_only_your_own_open_ones(self):
        for trade in (self.trade(user=self.ann), self.trade(network='mainnet')):
            self.assertEqual(self.client.post(self.withdraw_url(trade)).status_code, 404)
        self.client.post(self.withdraw_url(self.trade(status='completed')))
        mine = self.trade()
        self.client.logout()  # so that the password was not entered a moment ago
        self.client.force_login(self.ben)
        self.assertContains(self.client.post(self.withdraw_url(mine)), 'password')
        self.withdraw.assert_not_called()

    def test_traded_with_someone_elsewhere(self):
        for sides in ({'buyer': self.ben}, {'seller': self.ben}):
            OrderExecution.objects.create(trading_pair=self.pair, price=2, quantity=1, tx_hash=TXID, **sides)
        self.assertContains(
            self.client.get(reverse('my_orders')), 'Someone on another DeFi Tome site', 2,
        )
        self.assertEqual(self.client.get(self.book).status_code, 200)
