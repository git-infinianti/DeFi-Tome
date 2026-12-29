"""The pages around the games. The network is replaced by stand-ins for Quibloom.coin."""
import re
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from Practice.chain import NodeUnavailable, PracticeError
from Practice.models import ChainAction, LendingMarket, PracticeIssuer, TokenPool
from User.testing import confirm_password_recently
from Wallet.models import UserWallet, WalletAddress

from . import game, options, proof, rules
from .models import Garden, Order, Payout

STATS = {
    'supply': Decimal(1_000_000_000), 'pot': Decimal(999_000_000), 'burned': Decimal(250_000),
    'paid_out': Decimal('750000.5'), 'fee_evr': Decimal('42.5'), 'players': 7,
}


class PageTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('anna', password='pw')
        self.staff = User.objects.create_user('staff', password='pw', is_staff=True)
        wallet = UserWallet.objects.create(user=User.objects.create_user('site'), name='site', entropy='00' * 16)
        self.pot = WalletAddress.objects.create(
            wallet=wallet, network_mode='testnet', address='pot', wif='key', account=0, index=0, is_change=False,
        )
        self.client.force_login(self.user)
        # No test may reach a node. Tests that need an answer replace these again.
        for name in ('garden_stats', 'wallet_amount', 'collect', 'buy', 'create_garden', 'deposit', 'fund_fees'):
            self.stand_in(f'coin.{name}', side_effect=NodeUnavailable('The node is off.'))
        self.stand_in('coin.deliver_paid')
        self.stand_in('views.refresh_actions')
        patcher = patch('Practice.page.refresh_actions')
        patcher.start()
        self.addCleanup(patcher.stop)

    def stand_in(self, name, **changes):
        patcher = patch(f'Quibloom.{name}', **changes)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def action(self, status=ChainAction.STATUS_CONFIRMED, user=None, summary='Something'):
        return ChainAction.objects.create(
            user=user or self.user, kind='test', summary=summary, status=status, txid=f'{ChainAction.objects.count():064x}',
        )

    def garden(self, title='Meadow', status=Garden.STATUS_OPEN, coin='PRACTICE/SPARK', coin_name='Spark', units=0, **changes):
        values = options.to_json({**options.defaults(), **changes})
        paid = ChainAction.STATUS_SENT if status == Garden.STATUS_SETTING_UP else ChainAction.STATUS_CONFIRMED
        return Garden.objects.create(
            title=title, coin=coin, coin_name=coin_name, units=units, is_new_coin=coin != 'EVR', options=values,
            rules_hash=proof.rules_hash(values, coin), pot=self.pot, status=status, created_by=self.staff,
            open_action=self.action(paid, self.staff),
        )

    def said(self, response):
        return ' '.join(str(message) for message in get_messages(response.wsgi_request))

    def page(self, name, *args):
        response = self.client.get(reverse(name, args=args))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()


class PlayTests(PageTestCase):
    def test_pages_of_a_player_need_a_login(self):
        garden = self.garden()
        self.client.logout()
        for name in ('quibloom', 'quibloom_frame', 'quibloom_wallet'):
            self.assertIn('login', self.client.get(reverse(name, args=[garden.pk])).url)
        for name in ('quibloom_collect', 'quibloom_buy'):
            self.assertIn('login', self.client.post(reverse(name, args=[garden.pk])).url)

    def test_the_game_opens_without_asking_the_network(self):
        garden = self.garden()
        with patch('Practice.chain.RPC') as node:
            page = self.page('quibloom', garden.pk)
        self.assertEqual(node.mock_calls, [])
        self.assertIn(reverse('quibloom_frame', args=[garden.pk]), page)

    def test_a_game_that_never_came_to_be_is_not_there(self):
        garden = self.garden(status=Garden.STATUS_FAILED)
        for name in ('quibloom', 'quibloom_frame', 'quibloom_wallet', 'quibloom_coin'):
            self.assertEqual(self.client.get(reverse(name, args=[garden.pk])).status_code, 404)

    def test_every_item_has_the_price_of_this_game_and_only_the_room_left(self):
        garden = self.garden(units=2, price_cloth=Decimal('0.75'), price_skip_day=Decimal(4000))
        keeper = game.keeper_for(garden, self.user)
        keeper.bag = {'sun_drop': 18, 'skip_day': 5}
        keeper.save()
        page = self.page('quibloom', garden.pk)
        shown = dict(re.findall(r'data-item="(\w+)" data-price="([\d.]+)"', page))
        self.assertEqual(shown, {item: proof.plain(garden.price(item)) for item in rules.PRICES})
        self.assertIn('0.75 Spark', page)
        self.assertIn('4,000 Spark', page)
        self.assertRegex(page, r'name="qty_sun_drop" value="0" min="0" max="2"')
        self.assertRegex(page, r'name="qty_skip_day" value="0" min="0" max="0"')

    def test_only_what_this_game_pays_for_is_explained(self):
        page = self.page('quibloom', self.garden(per_catch=Decimal(0), grown_bonus=Decimal(0), burn_percent=100).pk)
        self.assertIn('<strong>Care</strong>', page)
        self.assertNotIn('<strong>Play</strong>', page)
        self.assertNotIn('<strong>Growing up</strong>', page)
        self.assertIn('What you pay is destroyed for good.', page)

    def test_collecting_starts_at_the_least_amount(self):
        garden = self.garden(min_collect=Decimal(12))
        keeper = game.keeper_for(garden, self.user)
        for earned, disabled in ((11, True), (12, False)):
            keeper.earned_sats = earned * proof.SATS
            keeper.save()
            self.assertEqual('<button type="submit" disabled>Collect' in self.page('quibloom', garden.pk), disabled)

    def test_a_paused_game_can_be_looked_at_and_collected_from(self):
        garden = self.garden(status=Garden.STATUS_PAUSED)
        keeper = game.keeper_for(garden, self.user)
        keeper.earned_sats = 100 * proof.SATS
        keeper.save()
        page = self.page('quibloom', garden.pk)
        self.assertIn('This game is paused', page)
        self.assertIn('<button type="submit">Collect', page)
        self.assertIn('<button type="submit" disabled>Buy', page)

    def test_open_transactions_and_payouts_are_shown(self):
        garden = self.garden()
        self.action(ChainAction.STATUS_SENT, summary='Bought a cloth')
        self.action(ChainAction.STATUS_SENT, self.staff, summary='Not mine')
        keeper = game.keeper_for(garden, self.user)
        paid = Payout.objects.create(keeper=keeper, amount=30, action=self.action(), proof_cid='Qm1')
        lost = Payout.objects.create(keeper=keeper, amount=40, action=self.action(ChainAction.STATUS_FAILED), proof_cid='Qm2')
        page = self.page('quibloom', garden.pk)
        self.assertIn('Bought a cloth', page)
        self.assertNotIn('Not mine', page)
        self.assertIn(reverse('quibloom_proof', args=[paid.pk]), page)
        self.assertNotIn(reverse('quibloom_proof', args=[lost.pk]), page)

    def test_the_game_may_only_be_framed_here(self):
        garden = self.garden()
        response = self.client.get(reverse('quibloom_frame', args=[garden.pk]))
        self.assertEqual(response['X-Frame-Options'], 'SAMEORIGIN')
        self.assertEqual(response.context['state_url'], reverse('quibloom_state', args=[garden.pk]))
        self.assertEqual(response.context['act_url'], reverse('quibloom_act', args=[garden.pk]))


class WalletTests(PageTestCase):
    def wallet(self, garden):
        response = self.client.get(reverse('quibloom_wallet', args=[garden.pk]))
        self.assertIn('no-store', response['Cache-Control'])
        return response.json()

    def test_a_new_game_opens_once_its_transaction_is_in_a_block(self):
        garden = self.garden(status=Garden.STATUS_SETTING_UP)
        answer = self.wallet(garden)
        self.assertEqual((answer['ready'], answer['amount'], answer['earned']), (False, None, '0'))
        ChainAction.objects.filter(pk=garden.open_action_id).update(status=ChainAction.STATUS_CONFIRMED)
        self.assertTrue(self.wallet(garden)['ready'])
        garden.refresh_from_db()
        self.assertEqual(garden.status, Garden.STATUS_OPEN)

    def test_late_items_arrive_before_the_bag_is_read(self):
        garden = self.garden()
        self.stand_in('coin.wallet_amount', return_value=Decimal('77.50000000'))

        def deliver(garden, user):
            keeper = game.keeper_for(garden, user)
            keeper.bag['spark_net'] = 2
            keeper.save()
        self.stand_in('coin.deliver_paid', side_effect=deliver)
        answer = self.wallet(garden)
        self.assertEqual((answer['ready'], answer['amount'], answer['problem'], answer['waiting']), (True, '77.5', '', 0))
        self.assertEqual(answer['bag']['spark_net'], {'have': 2, 'room': 3})

    def test_the_node_is_off(self):
        answer = self.wallet(self.garden())
        self.assertEqual((answer['ready'], answer['amount'], answer['problem']), (True, None, 'The node is off.'))


class CollectAndBuyTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.meadow = self.garden()
        self.keeper = game.keeper_for(self.meadow, self.user)

    def post(self, name, data=None):
        return self.client.post(reverse(name, args=[self.meadow.pk]), data or {})

    def test_only_forms_can_change_something(self):
        for name in ('quibloom_collect', 'quibloom_buy'):
            self.assertEqual(self.client.get(reverse(name, args=[self.meadow.pk])).status_code, 405)

    def test_collect(self):
        payout = Payout(keeper=self.keeper, amount=Decimal('1200.5'), action=self.action(ChainAction.STATUS_SENT))
        collect = self.stand_in('coin.collect', return_value=payout)
        response = self.post('quibloom_collect')
        self.assertRedirects(response, reverse('quibloom', args=[self.meadow.pk]))
        collect.assert_called_once_with(self.meadow, self.user)
        self.assertIn('1,200.5 Spark is on the way', self.said(response))

    def test_a_refusal_is_a_message(self):
        confirm_password_recently(self.client)
        for problem in (NodeUnavailable('The node is off.'), PracticeError('Too few.'), game.GameError('No room.')):
            self.stand_in('coin.collect', side_effect=problem)
            self.stand_in('coin.buy', side_effect=problem)
            for name, data in (('quibloom_collect', {}), ('quibloom_buy', {'qty_cloth': '1'})):
                response = self.post(name, data)
                self.assertRedirects(response, reverse('quibloom', args=[self.meadow.pk]))
                self.assertIn(str(problem), self.said(response))

    def test_buying_asks_for_the_password_and_says_what_for(self):
        buy = self.stand_in('coin.buy')
        response = self.post('quibloom_buy', {'qty_sun_drop': '2', 'qty_skip_day': '1', 'qty_cloth': '0'})
        self.assertContains(response, '2 × Sun drop, 1 × Skip 1 day. Total: 3,010 Spark.')
        self.assertContains(response, 'name="qty_sun_drop" value="2"')
        buy.assert_not_called()

    def test_buying(self):
        confirm_password_recently(self.client)
        order = Order(keeper=self.keeper, total=Decimal(10), action=self.action(), delivered_at=timezone.now())
        buy = self.stand_in('coin.buy', return_value=order)
        response = self.post('quibloom_buy', {'qty_sun_drop': '2', 'qty_cloth': '', 'qty_nonsense': '4'})
        buy.assert_called_once_with(self.meadow, self.user, {'sun_drop': 2})
        self.assertIn('You paid 10 Spark. Your new things are in your bag.', self.said(response))
        order.delivered_at = None
        self.assertIn('once the payment is through', self.said(self.post('quibloom_buy', {'qty_cloth': '1'})))

    def test_strange_amounts_are_refused(self):
        confirm_password_recently(self.client)
        buy = self.stand_in('coin.buy')
        for typed in ('-1', '1.5', 'x', '21', '9' * 5000):
            self.assertIn('choose a number from 0 to 20', self.said(self.post('quibloom_buy', {'qty_cloth': typed})))
        self.assertIn('Choose something', self.said(self.post('quibloom_buy')))
        buy.assert_not_called()


class PublicPageTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.client.logout()

    def pool(self, coin):
        return TokenPool.objects.create(
            coin_a='EVR', coin_b=coin, share_asset=f'PRACTICE/{TokenPool.objects.count()}', vault=self.pot,
            opened_by=self.staff, open_action=self.action(),
        )

    def test_live_numbers(self):
        garden = self.garden()
        self.stand_in('coin.garden_stats', return_value=STATS)
        page = self.page('quibloom_coin', garden.pk)
        for number in ('999,000,000', '250,000', '750,000.5', '7'):
            self.assertIn(f'<dd class="stat-value">{number}</dd>', page)
        self.assertIn(reverse('explorer_asset_detail', args=['PRACTICE/SPARK']), page)
        text = re.sub(r'<[^>]+>', ' ', page.partition('<main')[2].partition('</main>')[0])
        self.assertLessEqual(len(text.split()), 350)

    def test_the_node_is_off_or_the_game_is_new(self):
        self.assertIn('be read from the network right now', self.page('quibloom_coin', self.garden().pk))
        new = self.garden('New', Garden.STATUS_SETTING_UP)
        self.assertIn('being set up', self.page('quibloom_coin', new.pk))

    def test_a_game_with_evr(self):
        self.stand_in('coin.garden_stats', return_value={**STATS, 'supply': None})
        page = self.page('quibloom_coin', self.garden(coin='EVR', coin_name='EVR', units=8, burn_percent=0).pk)
        self.assertNotIn('destroyed</strong>', page)
        self.assertNotIn('None', page)
        self.assertIn(reverse('explorer'), page)

    def test_only_places_that_exist_are_linked(self):
        garden = self.garden()
        self.pool('APPLES')
        page = self.page('quibloom_coin', garden.pk)
        self.assertNotIn(reverse('swap'), page)
        self.assertNotIn(reverse('deposit_funds'), page)
        pool = self.pool(garden.coin)
        market = LendingMarket.objects.create(
            coin=garden.coin, receipt_asset='PRACTICE/LEND', vault=self.pot, opened_by=self.staff, open_action=self.action(),
        )
        page = self.page('quibloom_coin', garden.pk)
        self.assertIn(f'{reverse("swap")}?pool={pool.pk}', page)
        self.assertIn(f'{reverse("deposit_funds")}?market={market.pk}', page)

    def payout(self, **changes):
        """A payout of what was left over from before, which needs no game to prove."""
        garden = self.garden()
        document = {
            'version': 1, 'game': garden.title, 'rules': garden.options, 'rules_hash': garden.rules_hash,
            'coin': garden.coin, 'to': 'address', 'entries': [], 'carried_in': '30', 'carried_out': '0', 'amount': '30',
            'previous': 'QmBefore', **changes,
        }
        return Payout.objects.create(
            keeper=game.keeper_for(garden, self.user), amount=30, action=self.action(), proof_cid='QmProof', proof=document,
        )

    def test_a_proof_is_checked_for_everyone(self):
        payout = self.payout()
        page = self.page('quibloom_proof', payout.pk)
        self.assertIn('Everything adds up', page)
        self.assertIn(payout.action.txid, page)
        self.assertIn('QmProof', page)
        self.assertNotIn('anna', page)

    def test_a_forged_proof_is_called_out(self):
        page = self.page('quibloom_proof', self.payout(amount='31', entries=[{'kind': '<script>'}]).pk)
        self.assertIn('Something is not right', page)
        self.assertNotIn('<script>&', page)
        self.assertIn('&lt;script&gt;', page)


class LobbyTests(PageTestCase):
    def test_every_open_game_is_listed(self):
        meadow, orchard = self.garden(), self.garden('Orchard', coin='APPLES', coin_name='APPLES')
        paused = self.garden('Paused', Garden.STATUS_PAUSED)
        page = self.page('dec_poker_lobby')
        for garden, shown in ((meadow, True), (orchard, True), (paused, False)):
            self.assertEqual(f'href="{reverse("quibloom", args=[garden.pk])}"' in page, shown)
        self.assertIn('up to 2 APPLES an hour', page)
        self.assertNotIn(reverse('quibloom_create'), page)

    def test_admins_find_the_way(self):
        self.assertNotIn('id="quibloom-games"', self.page('dec_poker_lobby'))
        self.client.force_login(self.staff)
        self.assertIn(reverse('quibloom_create'), self.page('dec_poker_lobby'))


class ManageTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.staff)

    def test_only_for_admins(self):
        garden = self.garden()
        self.client.force_login(self.user)
        for name, args in (('quibloom_manage', []), ('quibloom_create', []), ('quibloom_manage_garden', [garden.pk])):
            self.assertRedirects(self.client.get(reverse(name, args=args)), reverse('dec_poker_lobby'))
            response = self.client.post(reverse(name, args=args), {'step': 'pause'})
            self.assertRedirects(response, reverse('dec_poker_lobby'))
        garden.refresh_from_db()
        self.assertEqual(garden.status, Garden.STATUS_OPEN)

    def test_the_list(self):
        self.garden()
        self.garden('Broken', Garden.STATUS_FAILED)
        self.assertIn("network can't be reached", self.page('quibloom_manage'))
        self.stand_in('coin.garden_stats', return_value=STATS)
        page = self.page('quibloom_manage')
        self.assertIn('999,000,000 Spark', page)
        self.assertIn('42.5 EVR', page)
        self.assertNotIn('Broken', page)

    def test_one_game(self):
        garden = self.garden()
        self.stand_in('coin.garden_stats', return_value={**STATS, 'fee_evr': Decimal(0)})
        page = self.page('quibloom_manage_garden', garden.pk)
        self.assertIn('No EVR for network fees', page)
        self.assertIn('248 Spark a day', page)
        self.assertIn('3,000 Spark', page)

    def test_adding_coins_needs_the_password(self):
        garden = self.garden()
        address = reverse('quibloom_manage_garden', args=[garden.pk])
        deposit = self.stand_in('coin.deposit', return_value=self.action(ChainAction.STATUS_SENT))
        fees = self.stand_in('coin.fund_fees', return_value=self.action(ChainAction.STATUS_SENT))
        self.assertContains(self.client.post(address, {'step': 'deposit', 'amount': '5'}), 'password')
        deposit.assert_not_called()
        confirm_password_recently(self.client)
        self.client.post(address, {'step': 'deposit', 'amount': '5'})
        deposit.assert_called_once_with(self.staff, garden, '5')
        self.assertIn('network fees', self.said(self.client.post(address, {'step': 'fees', 'amount': '7'})))
        fees.assert_called_once_with(self.staff, garden, '7')

    def test_pausing_and_opening(self):
        garden = self.garden()
        for step, status in (('pause', Garden.STATUS_PAUSED), ('open', Garden.STATUS_OPEN)):
            self.client.post(reverse('quibloom_manage_garden', args=[garden.pk]), {'step': step})
            garden.refresh_from_db()
            self.assertEqual(garden.status, status)


class CreateTests(PageTestCase):
    HELD = [('EVR', Decimal(500)), ('APPLES', Decimal(200))]

    def setUp(self):
        super().setUp()
        self.client.force_login(self.staff)
        self.address = reverse('quibloom_create')
        PracticeIssuer.objects.create(root_name='PRACTICE', treasury=self.pot)
        self.stand_in('views.held_coins', return_value=self.HELD)
        self.stand_in('coin.call', return_value=None)
        self.stand_in('forms.normalize_coin', side_effect=str)
        self.stand_in('forms.coin_units', side_effect={'APPLES': 2, 'EVR': 8}.get)
        # parse_amount asks for the decimal places itself.
        patcher = patch('Practice.chain.coin_units', side_effect={'APPLES': 2, 'EVR': 8}.get)
        patcher.start()
        self.addCleanup(patcher.stop)

    def typed(self, **changes):
        """The form as it comes, with some fields filled in differently."""
        form = self.client.get(self.address).context['form']
        fields = {name: form[name].value() for name in form.fields}
        typed = {**fields, 'daily_gift': 'on', 'step': 'check', **changes}
        return {name: value for name, value in typed.items() if value is not None}

    def errors(self, **changes):
        response = self.client.post(self.address, self.typed(**changes))
        self.assertNotIn('quote', response.context)
        return response.context['form'].errors, response

    def test_the_defaults_are_a_game(self):
        response = self.client.post(self.address, self.typed())
        quote = response.context['quote']
        self.assertEqual((quote['title'], quote['coin']), ('Quibloom', 'PRACTICE/SPARK, a new coin'))
        self.assertEqual((quote['fund'], quote['most']), ('1,000,000,000 Spark', '248 Spark'))
        self.assertIn('100 test EVR', quote['cost'])

    def test_every_option_has_a_field(self):
        page = self.page('quibloom_create')
        for option in options.OPTIONS:
            self.assertIn(f'name="{option.key}"', page)
            self.assertIn(option.label, page)

    def test_all_errors_are_shown_and_nothing_typed_is_lost(self):
        errors, response = self.errors(
            title='', new_supply='lots', care_per_hour='1.5', price_cloth='abc', grow_hours='0', daily_gift=None,
        )
        self.assertEqual(set(errors), {'title', 'new_supply', 'care_per_hour', 'price_cloth', 'grow_hours'})
        self.assertEqual(errors['care_per_hour'], ['This coin only comes in whole numbers.'])
        for text in ('value="lots"', 'value="1.5"', 'value="abc"'):
            self.assertContains(response, text)
        self.assertContains(response, 'id="id_price_cloth_error"')
        self.assertFalse(response.context['form']['daily_gift'].value())

    def test_a_title_can_be_used_once(self):
        self.garden('quibloom')
        self.assertEqual(self.client.get(self.address).context['form']['title'].value(), '')
        self.assertIn('title', self.errors(title='Quibloom')[0])

    def test_an_existing_coin(self):
        existing = {'title': 'Orchard', 'coin_choice': 'existing', 'coin': 'APPLES'}
        for deposit in ('', '0', '200.01', '1.234', 'x'):
            self.assertEqual(set(self.errors(**existing, deposit=deposit)[0]), {'deposit'})
        self.assertEqual(set(self.errors(**{**existing, 'coin': 'PEARS'}, deposit='1')[0]), {'coin'})
        self.assertIn('per_catch', self.errors(**existing, deposit='1', per_catch='0.125')[0])
        response = self.client.post(self.address, self.typed(**existing, deposit='150.5', per_catch='0.25'))
        self.assertEqual(response.context['quote']['fund'], '150.5 APPLES')

    def test_a_new_coin_must_be_affordable(self):
        self.stand_in('views.held_coins', return_value=[('EVR', Decimal(99))])
        self.assertIn('coin_choice', self.errors()[0])

    def test_confirming(self):
        create = self.stand_in('coin.create_garden')
        create.return_value = garden = self.garden('Other', Garden.STATUS_SETTING_UP)
        checked = self.client.post(self.address, self.typed(care_per_hour='3', daily_gift=None))
        carried = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', checked.content.decode()))
        carried = {**{name: value for name, value in carried.items() if name != 'csrfmiddlewaretoken'}, 'step': 'confirm'}
        self.assertContains(self.client.post(self.address, carried), 'password')
        create.assert_not_called()
        confirm_password_recently(self.client)
        response = self.client.post(self.address, carried)
        self.assertRedirects(response, reverse('quibloom_manage_garden', args=[garden.pk]))
        sent = create.call_args.kwargs
        self.assertEqual((sent['title'], sent['coin_choice'], sent['new_name']), ('Quibloom', 'new', 'SPARK'))
        self.assertEqual((sent['options']['care_per_hour'], sent['options']['daily_gift']), ('3', False))
        self.assertEqual(options.read(sent['options'], 0)['price_cloth'], 6)

    def test_going_back_and_a_refusal_keep_everything(self):
        confirm_password_recently(self.client)
        self.stand_in('coin.create_garden', side_effect=PracticeError('Too little EVR.'))
        for step in ('edit', 'confirm'):
            response = self.client.post(self.address, self.typed(title='My own', price_cloth='7', step=step))
            self.assertContains(response, 'value="My own"')
            self.assertContains(response, 'name="price_cloth" value="7"')
        self.assertIn('Too little EVR.', self.said(response))

    def test_the_node_is_off(self):
        self.stand_in('views.held_coins', side_effect=NodeUnavailable('The node is off.'))
        typed = {**{option.key: '7' for option in options.OPTIONS}, 'title': 'My own', 'coin_choice': 'existing',
                 'coin': 'APPLES', 'deposit': '12', 'new_supply': '5', 'step': 'check'}
        response = self.client.post(self.address, typed)
        self.assertContains(response, 'The node is off.')
        for text in ('value="My own"', 'name="coin" value="APPLES"', 'name="deposit" value="12"', 'name="price_cloth" value="7"'):
            self.assertContains(response, text)
        self.assertNotContains(response, 'has-error')
