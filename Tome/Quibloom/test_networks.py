"""The games of the two networks never mix, and time stands still for the pets of the one the site is not on."""
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from Practice.models import ChainAction
from Settings.networks import set_site_network
from Tome.rpc_client import get_current_network_mode, using_network_mode

from . import coin, dividends, game, proof, quibs, uptime
from .models import Garden, Heartbeat, Outage, Payout, Quib, QuibMove
from .network import evr_name
from .test_game import PlayerMixin, give_quib, open_garden
from .test_quibs import QuibTestCase
from .test_uptime import ServingMixin
from .test_views import PageTestCase


class Switching:
    def switch(self, network):
        set_site_network(network)

    def beats(self, minutes):
        """The site runs, on whatever network it is on."""
        for _ in range(minutes):
            self.wait(minutes=1)
            uptime.beat(self.moment, serving=True)


class SwitchTests(Switching, PlayerMixin, TestCase):
    def setUp(self):
        super().setUp()
        uptime.beat(self.moment, serving=True)
        serving = patch.object(uptime, 'is_serving', lambda: True)
        serving.start()
        self.addCleanup(serving.stop)
        start = patch.object(uptime, 'start')
        start.start()
        self.addCleanup(start.stop)

    def test_there_and_back(self):
        self.hatch()
        self.beats(60)
        food, paid_until, left = self.state()['pet']['food'], self.quib().paid_until, self.moment
        self.switch('mainnet')
        self.beats(6)
        self.wait(days=40)
        self.beats(6)
        self.assertEqual(uptime.now('testnet'), left)
        # Nothing that anybody runs in the meantime ages it.
        self.assertAlmostEqual(self.state()['pet']['food'], food)
        with using_network_mode('mainnet'):
            call_command('refresh_quibloom', stdout=StringIO())
        self.assertEqual(quibs.leave_unpaid_quibs(self.garden), 0)
        self.assertEqual(self.quib().status, Quib.STATUS_PLAYING)
        self.switch('testnet')
        self.beats(1)
        outage = Outage.objects.get(network_mode='testnet')
        self.assertEqual((outage.start, outage.end), (left, self.moment))
        self.assertAlmostEqual(self.state()['pet']['food'], food)
        quib = self.quib()
        self.assertEqual(quib.upkeep_log[-1][1:], ['still', (self.moment - left).total_seconds(), 'outage'])
        self.assertEqual(quib.paid_until - paid_until, (self.moment - left).total_seconds())
        self.assertEqual((quibs.leave_unpaid_quibs(), quibs.burn_departed()), (0, 0))

    def test_pets_of_both_networks_have_their_own_time(self):
        self.hatch()
        self.switch('mainnet')
        self.beats(1)
        with using_network_mode('mainnet'):
            real = open_garden()
            give_quib(real, self.user)
            game.act(real, self.user, 'hatch', {'utc_offset': 0})
            self.beats(60)
            self.assertAlmostEqual(game.state(real, self.user)['pet']['food'], 86)
        self.assertEqual((real.network_mode, Heartbeat.objects.count()), ('mainnet', 2))
        self.switch('testnet')
        # The first minute only tells that the site is back.
        self.beats(61)
        self.assertAlmostEqual(self.state()['pet']['food'], 86)
        with using_network_mode('mainnet'):
            self.assertAlmostEqual(game.state(real, self.user)['pet']['food'], 86)

    def test_a_game_paused_on_the_other_network(self):
        self.hatch()
        self.beats(10)
        self.switch('mainnet')
        self.beats(1)
        self.wait(days=5)
        game.pause(self.garden)
        self.wait(days=5)
        game.reopen(self.garden)
        food = self.state()['pet']['food']
        self.switch('testnet')
        self.beats(1)
        self.assertAlmostEqual(self.state()['pet']['food'], food)


class SwitchInOneProcessTests(Switching, ServingMixin, TransactionTestCase):
    def test_the_first_visit_after_coming_back_notices(self):
        self.hatch()
        self.switch('mainnet')
        self.wait(minutes=1)
        uptime.ensure()
        self.wait(days=9)
        uptime.ensure()
        self.switch('testnet')
        self.assertAlmostEqual(self.state()['pet']['food'], 100)
        self.assertEqual(self.quib().status, Quib.STATUS_PLAYING)


class MoneyTests(QuibTestCase):
    """Whatever the network of the thread is, each game is served on its own."""

    def test_moves_payments_and_burns_go_on(self):
        seen = []
        held = self.held

        def balance(address, asset):
            seen.append(get_current_network_mode())
            return held(address, asset)
        self.departed()
        self.assertEqual(Quib.objects.get().status, Quib.STATUS_LEFT)
        set_site_network('mainnet')
        with using_network_mode('mainnet'), patch('Quibloom.quibs.balance', balance):
            self.assertEqual(quibs.burn_departed(), 1)
        action = ChainAction.objects.filter(kind='quibloom_burn').get()
        self.assertEqual((action.network_mode, set(seen)), ('testnet', {'testnet'}))
        ChainAction.objects.filter(pk=action.pk).update(status='confirmed')
        with using_network_mode('mainnet'):
            call_command('refresh_quibloom', stdout=StringIO())
        self.assertEqual(Quib.objects.get().status, Quib.STATUS_BURNED)

    def test_no_dividend_while_the_site_is_elsewhere(self):
        set_site_network('mainnet')
        with patch('Quibloom.dividends._pay') as pay:
            dividends.pay_due()
            dividends.pay_due(self.garden)
            self.assertFalse(pay.called)
            set_site_network('testnet')
            pay.return_value = 1
            self.assertEqual(dividends.pay_due(), 1)

    def test_a_game_keeps_to_its_network(self):
        with using_network_mode('mainnet'):
            with patch('Quibloom.coin.balance', side_effect=lambda *args: get_current_network_mode()):
                self.assertEqual(coin.wallet_amount(self.garden, self.anna), 'testnet')
            self.assertEqual(get_current_network_mode(), 'mainnet')


class SeparatePagesTests(PageTestCase):
    def setUp(self):
        super().setUp()
        # Until the games are let onto the main network, a middleware keeps them closed there.
        gate = patch('Settings.middleware.closed_part', lambda *args: None, create=True)
        gate.start()
        self.addCleanup(gate.stop)

    def test_a_test_game_is_not_there_on_the_main_network(self):
        garden = self.garden()
        quib = self.quib(garden)
        payout = Payout.objects.create(
            keeper=quib.keeper, amount=1, action=self.action(), proof_cid='Qm', proof={'entries': []},
        )
        move = QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_MAKE, keeper=quib.keeper, action=self.action())
        names = ('quibloom', 'quibloom_frame', 'quibloom_wallet', 'quibloom_coin', 'quibloom_quibs', 'quibloom_new', 'quibloom_state')
        set_site_network('mainnet')
        for name in names:
            self.assertEqual(self.client.get(reverse(name, args=[garden.pk])).status_code, 404, name)
        for name in ('quibloom_collect', 'quibloom_buy', 'quibloom_act'):
            self.assertEqual(self.client.post(reverse(name, args=[garden.pk])).status_code, 404, name)
        with patch('Quibloom.views._draw_check', return_value=None):
            page = self.page('quibloom_quib', quib.pk)
        self.assertIn(f'{move.action.txid}/?network=testnet', page.replace(f'{move.action.txid}?', f'{move.action.txid}/?'))
        self.assertNotIn(reverse('quibloom', args=[garden.pk]) + '"', page)
        self.assertEqual(self.client.get(reverse('quibloom_picture', args=[quib.pk])).status_code, 200)
        with patch.object(proof, 'check_proof', return_value=(False, [])):
            self.assertIn('?network=testnet', self.page('quibloom_proof', payout.pk))
        set_site_network('testnet')
        self.assertIn('no money value', self.page('quibloom', garden.pk))

    def test_the_words_say_that_coins_are_real(self):
        set_site_network('mainnet')
        with using_network_mode('mainnet'):
            garden = self.garden()
        self.assertEqual(garden.network_mode, 'mainnet')
        page = self.page('quibloom', garden.pk)
        self.assertIn('Coins are real', page)
        about = self.page('quibloom_coin', garden.pk)
        self.assertIn('real money', about)
        for text in (page, about, self.page('dec_poker_lobby')):
            self.assertNotIn('test EVR', text)
            self.assertNotIn('no money value', text)

    def test_both_networks_can_have_a_game_with_one_title(self):
        self.garden()
        with using_network_mode('mainnet'):
            self.garden()
            with self.assertRaises(IntegrityError), transaction.atomic():
                self.garden()
        self.assertEqual((Garden.objects.count(), Garden.objects.here().count()), (2, 1))

    def test_the_name_of_evr(self):
        self.assertEqual((evr_name(), evr_name('mainnet')), ('test EVR', 'EVR'))
