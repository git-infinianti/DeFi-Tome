"""The pages around the games. The network is replaced by stand-ins for Quibloom.coin."""
import base64
import re
from datetime import datetime, timezone
from decimal import Decimal
from html import unescape
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.db import transaction
from django.test import TestCase
from django.urls import reverse

from Frontier.house.models import LendingMarket, TokenPool
from Chain.chain import NodeUnavailable, ChainError
from Chain.models import ChainAction, MainAsset
from User.testing import confirm_password_recently
from Wallet.models import UserWallet, WalletAddress

from . import art, draw, game, options, proof, quibs, rewards, rules, upkeep
from .care import Pet
from .models import Garden, Keeper, Order, Payout, Quib, QuibMove, Upkeep
from .test_game import UPKEEP_IN_COIN
from .test_draw import TEST_BLOCK

STATS = {
    'supply': Decimal(1_000_000_000), 'pot': Decimal(999_000_000), 'burned': Decimal(250_000),
    'paid_out': Decimal('750000.5'), 'upkeep': Decimal(4321), 'players': 7,
}


NOW = 1_800_000_000
DAY = 86400
SUPPLY = {
    'supply': Decimal(1_000_000_500), 'reissuable': True, 'can_make_more': True, 'why_not': '', 'cost': Decimal(100),
    'fee': Decimal('0.012345'),
    'added': [{'at': datetime(2026, 5, 4, tzinfo=timezone.utc), 'amount': Decimal(500), 'final': False}],
}
FIXED = {**SUPPLY, 'supply': Decimal(1_000_000_000), 'reissuable': False, 'can_make_more': False,
         'why_not': 'No more Spark can ever be made.', 'added': []}
COST = {
    'issue': Decimal(5), 'fee': Decimal('0.0125'), 'reserve': Decimal('0.04'), 'total': Decimal('5.0525'),
    'wallet': Decimal(20), 'enough': True,
}
FEES = {
    'collect': Decimal('0.00641'), 'buy': Decimal('0.0045'), 'upkeep': Decimal('0.0043'), 'take_out': Decimal('0.0045'),
    'bring_in': Decimal('0.005'), 'interest': Decimal('0.008'), 'swap': Decimal('0.0301'), 'wallet_evr': Decimal(3),
}


NO_UPKEEP = {f'upkeep_{period}': Decimal(0) for period in upkeep.PERIODS}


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
        for name in ('garden_stats', 'wallet_amount', 'collect', 'buy', 'create_garden', 'deposit'):
            self.stand_in(f'coin.{name}', side_effect=NodeUnavailable('The node is off.'))
        self.stand_in('coin.supply_info', side_effect=NodeUnavailable('The node is off.'))
        for name in ('cost', 'movable', 'adopt', 'take_out', 'bring_in', 'swap', 'pay_upkeep'):
            self.stand_in(f'quibs.{name}', side_effect=NodeUnavailable('The node is off.'))
        self.fees = self.stand_in('coin.fee_estimates', return_value=FEES)
        for name in ('coin.deliver_paid', 'quibs.settle', 'quibs.leave_unpaid_quibs', 'quibs.burn_departed'):
            self.stand_in(name)
        self.stand_in('views.refresh_actions')
        self.stand_in('quibs.call', side_effect=self.node)
        patcher = patch('Chain.page.refresh_actions')
        patcher.start()
        self.addCleanup(patcher.stop)

    def node(self, method, *args):
        if method == 'getblockcount':
            return TEST_BLOCK['tip_height']
        if method == 'getblockhash':
            return TEST_BLOCK['hash']
        raise NodeUnavailable('The node is off.')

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
            rules_hash=proof.rules_hash(values, coin), pot=self.pot, upkeep_vault=self.pot if values['upkeep_in'] == 'EVR' else None, status=status, created_by=self.staff,
            open_action=self.action(paid, self.staff),
        )

    def said(self, response):
        return ' '.join(str(message) for message in get_messages(response.wsgi_request))

    def page(self, name, *args):
        response = self.client.get(reverse(name, args=args))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()


    def quib(self, garden, status=Quib.STATUS_PLAYING, hatched=True, user=None, word='hello'):
        """A quib of a player, who has paid for it."""
        keeper = game.keeper_for(garden, user or self.user)
        secret = f'{Quib.objects.count():064x}'  # the same draws in every run
        block = {**TEST_BLOCK, 'network': garden.network_mode}
        commitment = draw.commitment(secret, block=block)
        asset = f'PRACTICE#QUIB-{commitment[:8].upper()}'
        rarity, traits = draw.draw(secret, word, asset, draw.chances(garden.rules), block=block)
        quib = Quib.objects.create(
            garden=garden, keeper=keeper, status=status, secret=secret, commitment=commitment, draw_block=block, word=word,
            asset=asset, rarity=rarity, traits=traits, looks_key=draw.looks_key(traits), metadata_cid='QmQuib',
        )
        pet = Pet(**proof.pet_rules(garden.rules))
        if hatched:
            pet.add_hatch(1.0, NOW, traits['kind'])
        if status == Quib.STATUS_OUT:
            quib.pet = pet.to_dict()
            quib.save()
        elif status == Quib.STATUS_PLAYING:
            keeper.pet = pet.to_dict()
            keeper.care_from = keeper.pet if hatched else {}
            keeper.save()
            if hatched:
                upkeep.start(quib, NOW)
        if status != Quib.STATUS_OFFERED:
            self.move(quib, QuibMove.KIND_MAKE)
        return quib

    def move(self, quib, kind, status=ChainAction.STATUS_CONFIRMED):
        return QuibMove.objects.create(quib=quib, kind=kind, keeper=quib.keeper, action=self.action(status))

    def leave(self, quib):
        """Ten days without any care."""
        with patch('Quibloom.game.timezone.now', return_value=datetime.fromtimestamp(NOW + 10 * DAY, timezone.utc)):
            game.visit(quib.garden, quib.keeper.user)
        quib.refresh_from_db()
        self.assertEqual(quib.status, Quib.STATUS_LEFT)
        return quib

    def record(self, quib):
        """What is public about its draw."""
        return {'quibloom': quibs._record_of(quib)}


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
        with patch('Chain.chain.RPC') as node:
            page = self.page('quibloom', garden.pk)
        self.assertEqual(node.mock_calls, [])
        self.assertIn(reverse('quibloom_frame', args=[garden.pk]), page)

    def test_a_game_that_never_came_to_be_is_not_there(self):
        garden = self.garden(status=Garden.STATUS_FAILED)
        for name in ('quibloom', 'quibloom_frame', 'quibloom_wallet', 'quibloom_coin'):
            self.assertEqual(self.client.get(reverse(name, args=[garden.pk])).status_code, 404)

    def test_buying_is_left_to_the_bag_in_the_game(self):
        garden = self.garden()
        page = self.page('quibloom', garden.pk)
        self.assertRegex(page, rf'<form method="post" action="{reverse("quibloom_buy", args=[garden.pk])}" id="quib-buy" hidden>')
        for gone in ('id="shop"', 'name="qty_', 'Everything you pay'):
            self.assertNotIn(gone, page)

    def test_only_what_this_game_pays_for_is_explained(self):
        page = self.page('quibloom', self.garden(per_catch=Decimal(0), grown_bonus=Decimal(0), burn_percent=100).pk)
        self.assertIn('<strong>Care</strong>', page)
        self.assertNotIn('<strong>Play</strong>', page)
        self.assertNotIn('<strong>Growing up</strong>', page)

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
        self.stand_in('quibs.movable', return_value=[])
        garden = self.garden()
        self.stand_in('coin.wallet_amount', return_value=Decimal('77.50000000'))

        def deliver(garden, user):
            keeper = game.keeper_for(garden, user)
            keeper.bag['spark_net'] = 2
            keeper.save()
        self.stand_in('coin.deliver_paid', side_effect=deliver)
        answer = self.wallet(garden)
        self.assertEqual((answer['ready'], answer['amount'], answer['problem'], answer['waiting']), (True, '77.5', '', 0))
        self.assertEqual(game.keeper_for(garden, self.user).bag['spark_net'], 2)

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
        for problem in (NodeUnavailable('The node is off.'), ChainError('Too few.'), game.GameError('No room.')):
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
        order = Order(keeper=self.keeper, total=Decimal(10), action=self.action(), delivered_at=datetime.now(timezone.utc))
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


class NewQuibTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.meadow = self.garden()
        self.url = reverse('quibloom_new', args=[self.meadow.pk])
        self.cost = self.stand_in('quibs.cost', return_value=COST)
        self.movable = self.stand_in('quibs.movable', return_value=[])

    def adopting(self):
        def adopt(garden, user, word):
            quib = quibs.offer(garden, user)
            quib.moves.create(kind=QuibMove.KIND_MAKE, keeper=quib.keeper, action=self.action(ChainAction.STATUS_SENT))
            return quib
        return self.stand_in('quibs.adopt', side_effect=adopt)

    def test_everything_is_said_before_paying(self):
        page = self.page('quibloom_new', self.meadow.pk)
        for text in (
            '5 test EVR', '0.0125 test EVR', '0.04 test EVR', '5.0525 test EVR', 'Pay up to 5.0525 test EVR',
            'The network destroys them', 'All change comes back to your wallet',
            game.burn_rule(self.meadow), 'You get no refund', 'site is down', 'the game holds its asset',
            '<dt>1 day</dt><dd>0.1 test EVR', '<dt>365 days</dt><dd>24 test EVR', 'The first 3 days are included, counted from when it hatches',
            'Nothing is ever taken by itself', 'you have 3 more days', 'Days that are late are paid too',
            Quib.objects.get().commitment, 'I understand that my quib leaves for good if I neglect it or don\'t pay its upkeep',
        ):
            self.assertIn(text, page)
        for chance in (55, 25, 13, 6, 1):
            self.assertIn(f'<strong>{chance}%</strong>', page)
        self.assertNotIn(Quib.objects.get().secret, page)

    def test_a_game_without_upkeep_does_not_speak_of_it(self):
        free = self.garden('Free', **NO_UPKEEP)
        page = self.page('quibloom_new', free.pk)
        self.assertIn('Nothing from day to day', page)
        self.assertNotIn('pkeep', page)

    def test_looking_twice_gives_the_same_offer(self):
        self.page('quibloom_new', self.meadow.pk)
        self.page('quibloom_new', self.meadow.pk)
        self.assertEqual(Quib.objects.count(), 1)

    def test_the_rule_must_be_understood_first(self):
        adopt = self.adopting()
        response = self.client.post(self.url, {'word': 'my own'})
        self.assertContains(response, 'Tick this box first. Nothing was paid.')
        self.assertContains(response, 'value="my own"')
        adopt.assert_not_called()

    def test_paying_asks_for_the_password_and_says_what_for(self):
        adopt = self.adopting()
        response = self.client.post(self.url, {'word': 'my own', 'agree': 'yes'})
        self.assertContains(response, 'A new quib in Meadow: 5 test EVR, 0.04 test EVR set aside, and a small network fee.')
        self.assertContains(response, '<input type="hidden" name="word" value="my own">')
        adopt.assert_not_called()

    def test_paying(self):
        adopt = self.adopting()
        confirm_password_recently(self.client)
        response = self.client.post(self.url, {'word': 'my own', 'agree': 'yes'})
        self.assertRedirects(response, reverse('quibloom', args=[self.meadow.pk]))
        adopt.assert_called_once_with(self.meadow, self.user, 'my own')
        self.assertIn('Hatch its egg', self.said(response))

    def test_a_refusal_keeps_the_page_and_the_word(self):
        self.stand_in('quibs.adopt', side_effect=ChainError('File storage is off. Nothing was paid.'))
        confirm_password_recently(self.client)
        response = self.client.post(self.url, {'word': 'my own', 'agree': 'yes'})
        self.assertContains(response, 'File storage is off. Nothing was paid.')
        self.assertContains(response, 'value="my own"')

    def test_a_fixed_draw_keeps_its_word_and_shows_nothing_of_it(self):
        quib = self.quib(self.meadow, Quib.STATUS_OFFERED, word='first word')
        page = self.page('quibloom_new', self.meadow.pk)
        self.assertRegex(page, r'value="first word"[^>]* readonly')
        self.assertNotIn(art.title(quib.traits), page)
        for name in ('quibloom_quib', 'quibloom_picture'):
            self.assertEqual(self.client.get(reverse(name, args=[quib.pk])).status_code, 404)

    def test_too_little_in_the_wallet(self):
        self.cost.return_value = {**COST, 'wallet': Decimal(3), 'enough': False}
        page = self.page('quibloom_new', self.meadow.pk)
        self.assertIn('You need 2.0525 more test EVR', page)
        self.assertIn('<button type="submit" disabled>Pay', page)

    def test_the_node_is_off(self):
        self.cost.side_effect = NodeUnavailable('The node is off.')
        page = self.page('quibloom_new', self.meadow.pk)
        self.assertIn('The node is off.', page)
        self.assertIn('<button type="submit" disabled>Pay', page)

    def test_not_while_there_is_one_or_the_game_is_paused(self):
        self.quib(self.meadow)
        response = self.client.get(self.url)
        self.assertRedirects(response, reverse('quibloom', args=[self.meadow.pk]))
        self.assertIn('already look after a quib', self.said(response))
        paused = self.garden('Paused', Garden.STATUS_PAUSED)
        self.assertEqual(self.client.get(reverse('quibloom_new', args=[paused.pk])).status_code, 302)


class RerollTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.meadow = self.garden()
        self.old = self.quib(self.meadow)
        self.url = reverse('quibloom_reroll', args=[self.meadow.pk])
        self.stand_in('quibs.cost', return_value={**COST, 'reserve': Decimal(0), 'moved': Decimal('0.04'), 'total': Decimal('5.0125')})
        self.burn = self.stand_in('quibs.reroll')
        visit = patch('Quibloom.game.timezone.now', return_value=datetime.fromtimestamp(NOW + 60, timezone.utc))
        visit.start()
        self.addCleanup(visit.stop)
        self.client.force_login(self.user)

    def test_it_says_what_is_lost_and_what_it_costs(self):
        page = self.page('quibloom_reroll', self.meadow.pk)
        name = art.title(self.old.traits)
        for text in (name, self.old.asset, rules.RARITIES[self.old.rarity], f'Burn {name} for good', 'Nobody can bring it back',
                     'more days', 'Burn it and pay up to 5.0125 test EVR', '0.04 test EVR that you set aside', '<strong>55%</strong>',
                     proof.percent(rewards.power_of(self.old))):
            self.assertIn(text, page)
        offered = Quib.objects.get(status=Quib.STATUS_NEXT)
        self.assertIn(offered.commitment, page)
        self.assertNotIn(offered.secret, page)
        self.assertEqual(self.client.get(reverse('quibloom_quib', args=[offered.pk])).status_code, 404)
        self.assertIn(self.url, self.page('quibloom', self.meadow.pk))
        self.burn.assert_not_called()

    def test_the_password_is_asked_every_time_and_names_the_quib(self):
        confirm_password_recently(self.client)
        fields = {'asset': self.old.asset, 'word': 'my own', 'agree': 'yes'}
        response = self.client.post(self.url, fields)
        self.assertContains(response, f'{art.title(self.old.traits)} ({rules.RARITIES[self.old.rarity].lower()}, earns ')
        self.burn.assert_not_called()
        self.burn.side_effect = ChainError('Nothing was burned.')
        response = self.client.post(self.url, {**fields, 'confirm_password': 'pw'})
        self.burn.assert_called_once_with(self.meadow, self.user, self.old.asset, 'my own')
        self.assertContains(response, 'Nothing was burned.')

    def test_nothing_without_agreeing(self):
        response = self.client.post(self.url, {'asset': self.old.asset})
        self.assertContains(response, 'Tick this box first')
        self.burn.assert_not_called()

    def test_not_without_a_hatched_quib(self):
        self.old.moves.all().delete()
        self.old.delete()
        self.assertRedirects(self.client.get(self.url), reverse('quibloom', args=[self.meadow.pk]))
        Keeper.objects.all().delete()
        self.quib(self.meadow, hatched=False)
        self.assertNotIn(self.url + '">See', self.page('quibloom', self.meadow.pk))
        self.assertIn('Hatch it first', self.said(self.client.get(self.url)))

    def test_the_page_of_one_that_was_burned_for_another(self):
        self.old.refresh_from_db()
        Quib.objects.filter(pk=self.old.pk).update(
            status=Quib.STATUS_BURNED, left_reason='reroll', left_at=datetime(2026, 5, 4, tzinfo=timezone.utc), pet=self.old.keeper.pet,
            burn_proof={'reason': 'reroll', 'replaced_by': 'PRACTICE#QUIB-NEW'}, burn_proof_cid='QmBurn',
        )
        self.move(self.old, QuibMove.KIND_BURN)
        page = self.page('quibloom_quib', self.old.pk)
        for text in ('Its player burned it for a new quib on May 4, 2026', 'Destroyed by its player for a new quib', 'PRACTICE#QUIB-NEW', 'QmBurn'):
            self.assertIn(text, page)
        self.assertNotIn('neglected</span>', page)
        self.assertIn(art.title(self.old.traits), self.page('quibloom_quibs', self.meadow.pk))


class QuibTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.meadow = self.garden()
        self.public = self.stand_in('views.KuboAPIUploader.download_json', side_effect=ValueError('IPFS is off.'))

    def test_a_new_player_is_told_to_get_one_and_what_it_costs(self):
        page = self.page('quibloom', self.meadow.pk)
        self.assertIn('a little over <strong>5 test EVR</strong>', page)
        self.assertIn(reverse('quibloom_new', args=[self.meadow.pk]) + '">Get a quib', page)

    def test_the_card_on_the_play_page(self):
        quib = self.quib(self.meadow)
        page = self.page('quibloom', self.meadow.pk)
        for text in (art.title(quib.traits), rules.RARITIES[quib.rarity], 'Take it out to my wallet'):
            self.assertIn(text, page)
        self.assertNotIn('>Get a quib<', page)

    def test_after_it_left(self):
        quib = self.leave(self.quib(self.meadow))
        page = self.page('quibloom', self.meadow.pk)
        self.assertRegex(page, r'left for good on .* and its asset is being destroyed')
        self.assertIn('>Get a quib<', page)
        self.assertIn(reverse('quibloom_quib', args=[quib.pk]), page)

    def test_an_egg_gives_nothing_away(self):
        for status in (Quib.STATUS_MAKING, Quib.STATUS_PLAYING, Quib.STATUS_OUT):
            with self.subTest(status):
                quib = self.quib(self.meadow, status, hatched=False)
                pages = [
                    self.page('quibloom_quib', quib.pk), self.page('quibloom_quibs', self.meadow.pk),
                    self.page('quibloom', self.meadow.pk),
                ]
                secrets = [art.title(quib.traits), quib.secret, quib.word + '<']
                for page in pages:
                    for secret in secrets:
                        self.assertNotIn(secret, page)
                picture = self.client.get(reverse('quibloom_picture', args=[quib.pk])).content
                self.assertEqual(picture, art.picture(quib.traits, 'egg', scene=False))
                self.assertIn('An egg', pages[0])
                quib.moves.all().delete()
                quib.delete()

    def test_the_page_of_a_quib(self):
        quib = self.quib(self.meadow)
        self.public.side_effect = None
        self.public.return_value = self.record(quib)
        self.client.logout()
        page = self.page('quibloom_quib', quib.pk)
        for text in (art.title(quib.traits), rules.RARITIES[quib.rarity], quib.asset, quib.commitment, quib.secret,
                     'Drawn again, it gives the same', 'Made for the player who paid for it'):
            self.assertIn(text, page)
        for _label, name, _level in art.describe(quib.traits):
            self.assertIn(name.replace("'", '&#x27;'), page)
        self.assertNotIn('Wrong', page)
        self.assertNotIn('anna', page)
        response = self.client.get(reverse('quibloom_picture', args=[quib.pk]))
        self.assertEqual(response['Content-Type'], 'image/png')
        self.assertEqual(response.content, art.picture(quib.traits, quib.traits['kind']))

    def test_a_draw_that_was_tampered_with_is_called_out(self):
        quib = self.quib(self.meadow)
        self.public.side_effect = None
        self.public.return_value = {'quibloom': {**self.record(quib)['quibloom'], 'rarity': 4, 'chances': [0, 0, 0, 0, 100]}}
        self.assertIn('Wrong', self.page('quibloom_quib', quib.pk))
        cache.clear()
        self.public.return_value = {}
        self.assertIn('Wrong', self.page('quibloom_quib', quib.pk))

    def test_the_public_record_cannot_be_read(self):
        page = self.page('quibloom_quib', self.quib(self.meadow).pk)
        self.assertIn('public record of this quib can&#x27;t be read'.replace('&#x27;', "'"), page)

    def test_a_burned_quib_shows_why(self):
        quib = self.leave(self.quib(self.meadow))
        self.assertIn('Lived again, the pet leaves on', self.page('quibloom_quib', quib.pk))
        self.move(quib, QuibMove.KIND_BURN)
        Quib.objects.filter(pk=quib.pk).update(
            status=Quib.STATUS_BURNED, burn_proof=proof.leaving_proof(quib), burn_proof_cid='QmWhy',
        )
        page = self.page('quibloom_quib', quib.pk)
        for text in ('its asset was destroyed', 'QmWhy', 'Destroyed</span>', 'because it was neglected'):
            self.assertIn(text, page)

    def test_the_gallery(self):
        mine = self.quib(self.meadow)
        self.quib(self.garden('Other'), user=self.staff)
        self.client.logout()
        page = self.page('quibloom_quibs', self.meadow.pk)
        self.assertIn(art.title(mine.traits), page)
        self.assertEqual(page.count('/picture.png'), 1)
        self.assertIn('1 made in all. 0 not hatched yet, 0 gone for good.', page)
        self.assertIn(f'?level={mine.rarity}"', page)
        for level in range(5):
            shown = self.client.get(reverse('quibloom_quibs', args=[self.meadow.pk]), {'level': level}).content.decode()
            self.assertEqual(shown.count('/picture.png'), int(level == mine.rarity))
        for strange in ('9', 'x', '-1', '²'):
            self.assertEqual(self.client.get(reverse('quibloom_quibs', args=[self.meadow.pk]), {'level': strange, 'page': strange}).status_code, 200)

    def test_every_level_has_an_example(self):
        for level in range(5):
            self.assertEqual(self.client.get(reverse('quibloom_example', args=[level])).content[:4], b'\x89PNG')
        self.assertEqual(self.client.get(reverse('quibloom_example', args=[5])).status_code, 404)

    def test_taking_out_and_bringing_in(self):
        quib = self.quib(self.meadow)
        self.move(quib, QuibMove.KIND_TAKE_OUT, ChainAction.STATUS_SENT)
        for name, view, args in (('take_out', 'quibloom_take_out', ()), ('bring_in', 'quibloom_bring_in', (quib.asset,))):
            done = self.stand_in(f'quibs.{name}', return_value=quib)
            url = reverse(view, args=[self.meadow.pk])
            self.assertEqual(self.client.get(url).status_code, 405)
            self.client.session.flush()
            self.client.force_login(self.user)
            self.assertContains(self.client.post(url, {'asset': quib.asset}), 'password')
            done.assert_not_called()
            confirm_password_recently(self.client)
            self.assertRedirects(self.client.post(url, {'asset': quib.asset}), reverse('quibloom', args=[self.meadow.pk]))
            done.assert_called_once_with(self.meadow, self.user, *args)

    def test_a_refused_move_is_a_message(self):
        confirm_password_recently(self.client)
        for view in ('quibloom_take_out', 'quibloom_bring_in'):
            self.assertIn('The node is off.', self.said(self.client.post(reverse(view, args=[self.meadow.pk]))))

    def test_the_wallet_brings_the_card_and_what_can_come_in(self):
        out = self.quib(self.meadow, Quib.STATUS_OUT)
        self.stand_in('coin.wallet_amount', return_value=Decimal(3))
        self.stand_in('quibs.movable', return_value=[out])
        burn = self.stand_in('quibs.burn_departed', side_effect=RuntimeError('No reason to bother a player.'))
        settle = self.stand_in('quibs.settle')
        for _visit in range(2):
            with self.assertLogs('Quibloom.views', 'ERROR') if not _visit else self.assertNoLogs('Quibloom.views'):
                answer = self.client.get(reverse('quibloom_wallet', args=[self.meadow.pk])).json()
            self.assertEqual(answer['amount'], '3')
            self.assertIn(f'value="{out.asset}"', answer['card'])
        self.assertEqual(answer['fees'], {'collect': '0.0065', 'buy': '0.0045', 'upkeep': '0.0043', 'interest': '0.008', 'wallet_evr': '3'})
        self.assertIn('about 0.005 test EVR and set 0.04 aside', answer['card'])
        self.assertNotIn('disabled', answer['card'])
        burn.assert_called_once()
        settle.assert_any_call(self.meadow, self.user)

    def test_too_little_evr_to_bring_one_in(self):
        self.stand_in('coin.wallet_amount', return_value=Decimal(3))
        self.stand_in('quibs.movable', return_value=[self.quib(self.meadow, Quib.STATUS_OUT)])
        self.fees.return_value = {**FEES, 'wallet_evr': Decimal('0.02')}
        card = self.client.get(reverse('quibloom_wallet', args=[self.meadow.pk])).json()['card']
        self.assertIn('You need about 0.045 test EVR for this, and you have 0.02.', card)
        self.assertIn('<button type="submit" disabled>Bring it in', card)

    def test_visits_notice_who_is_away(self):
        away = self.stand_in('quibs.visit_absent')
        for name in ('quibloom_quibs', 'quibloom_quibs', 'quibloom_wallet'):
            self.client.get(reverse(name, args=[self.meadow.pk]))
        away.assert_called_once_with(self.meadow, limit=10)
        paused = self.garden('Paused', Garden.STATUS_PAUSED)
        self.page('quibloom_quibs', paused.pk)
        away.assert_called_once()

    def test_the_game_leads_to_the_page_for_a_new_quib(self):
        self.assertIn(f'data-new="{reverse("quibloom_new", args=[self.meadow.pk])}"', self.page('quibloom', self.meadow.pk))

    def test_admin_pages_do_not_spoil_an_egg(self):
        quib = self.quib(self.meadow, hatched=False)
        self.client.force_login(User.objects.create_superuser('root', password='pw'))
        for page in (self.page('admin:Quibloom_quib_changelist'), self.page('admin:Quibloom_quib_change', quib.pk)):
            self.assertIn(quib.asset, page)
            for secret in (quib.secret, quib.looks_key, quib.traits['coat'] + '&#x27;', quib.metadata_cid):
                self.assertNotIn(secret, page)
        for name in ('quibmove', 'upkeep', 'outage'):
            self.page(f'admin:Quibloom_{name}_changelist')


class UpkeepTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.meadow = self.garden(**UPKEEP_IN_COIN)
        self.mine = self.quib(self.meadow)
        self.url = reverse('quibloom_upkeep', args=[self.meadow.pk])

    def at(self, days):
        """So many days after hatching, with a pet that was well all the time."""
        moment = NOW + days * DAY
        keeper = game.keeper_for(self.meadow, self.user)
        keeper.pet = {**keeper.pet, 'last_time': moment, 'food': 100, 'rest': 100, 'joy': 100, 'clean': 100}
        keeper.care_from = keeper.pet
        keeper.save()
        patcher = patch('Quibloom.uptime.timezone.now', return_value=datetime.fromtimestamp(moment, timezone.utc))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.force_login(self.user)  # the last login is over by now
        return self.page('quibloom', self.meadow.pk)

    def earn(self, amount):
        keeper = game.keeper_for(self.meadow, self.user)
        keeper.earned_sats = amount * proof.SATS
        keeper.save()

    def test_paid(self):
        page = self.at(1)
        self.assertIn('Paid until <strong>January 18, 2027, 08:00 UTC', page)
        for text in ('data-days="7" data-price="60"', 'Pay from what you earned', 'Pay from your wallet', '365 days'):
            self.assertIn(text, page)
        self.assertNotIn('role="alert"', page)
        self.assertIn('<button type="submit" class="btn-secondary">Take it out', page)

    def test_due_within_a_day(self):
        page = self.at(2.5)
        self.assertIn('Upkeep is due on January 18, 08:00 UTC', page)
        self.assertIn('<button type="submit" class="btn-secondary">Take it out', page)

    def test_overdue(self):
        page = self.at(4.5)
        self.assertIn('Your quib leaves for good on January 21, 08:00 UTC', page)
        self.assertIn('Pay for 2 days or more to be up to date again', page)
        self.assertIn('id="upkeep-count" value="2"', page)
        self.assertIn(game.why_not_out(game.keeper_for(self.meadow, self.user), Quib.objects.get()), page)
        self.assertIn('<button type="submit" class="btn-secondary" disabled>Take it out', page)

    def test_nothing_to_pay(self):
        self.assertNotIn(self.url, self.client.get(reverse('quibloom', args=[self.garden('Empty').pk])).content.decode())
        free = self.garden('Free', **NO_UPKEEP)
        self.quib(free)
        self.assertNotIn(reverse('quibloom_upkeep', args=[free.pk]), self.page('quibloom', free.pk))
        Garden.objects.filter(pk=self.meadow.pk).update(status=Garden.STATUS_PAUSED)
        page = self.page('quibloom', self.meadow.pk)
        self.assertIn('time stands still for your quib', page)
        self.assertNotIn(self.url, page)

    def test_from_what_was_earned(self):
        self.at(1)
        self.earn(100)
        response = self.client.post(self.url, {'period': 'week', 'count': '1', 'from': 'earned'})
        self.assertRedirects(response, reverse('quibloom', args=[self.meadow.pk]) + '#quib-upkeep', fetch_redirect_response=False)
        self.assertIn('You paid 60 Spark. Your quib is paid until January 25, 2027.', self.said(response))
        self.assertEqual(game.earned(game.keeper_for(self.meadow, self.user)), 40)

    def test_strange_wishes_are_refused(self):
        self.at(1)
        self.earn(10_000)
        for period, count in (('week', '0'), ('week', '13'), ('week', '1.5'), ('week', '9' * 5000), ('hour', '1'), ('', '')):
            self.client.post(self.url, {'period': period, 'count': count, 'from': 'earned'})
        self.assertFalse(Upkeep.objects.exists())
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_from_the_wallet(self):
        self.at(1)
        paid = Upkeep(quib=self.mine, amount=Decimal(120), action=self.action(ChainAction.STATUS_SENT))
        pay = self.stand_in('quibs.pay_upkeep', return_value=paid)
        wish = {'period': 'week', 'count': '2', 'from': 'wallet'}
        asked = self.client.post(self.url, wish)
        self.assertContains(asked, '14 more days for your quib: 120 Spark plus a small network fee.')
        self.assertContains(asked, 'name="from" value="wallet"')
        pay.assert_not_called()
        confirm_password_recently(self.client)
        self.assertIn('The time is added once the payment is through', self.said(self.client.post(self.url, wish)))
        pay.assert_called_once_with(self.meadow, self.user, 'week', 2)

    def test_in_evr(self):
        meadow = self.garden('In EVR')
        self.quib(meadow)
        with patch('Quibloom.uptime.timezone.now', return_value=datetime.fromtimestamp(NOW + DAY, timezone.utc)):
            self.client.force_login(self.user)
            page = self.page('quibloom', meadow.pk)
        self.client.force_login(self.user)
        for text in ('data-price="0.6"', 'data-coin-price="60"', '<small>0.6 test EVR and 60 Spark</small>', 'data-coin="test EVR" data-is-evr', 'which earns <a href="',
                     'so your quib can leave'):
            self.assertIn(text, page)
        self.assertNotIn('Pay from what you earned', page)
        address = reverse('quibloom_upkeep', args=[meadow.pk])
        confirm_password_recently(self.client)
        self.stand_in('quibs.pay_upkeep', return_value=Upkeep(
            quib=self.mine, amount=Decimal('1.2'), coin_amount=120, action=self.action(ChainAction.STATUS_SENT)))
        answer = self.client.post(address, {'period': 'week', 'count': '2', 'from': 'wallet'})
        self.assertIn('You paid 1.2 test EVR and 120 Spark.', self.said(answer))

    def test_the_wallet_brings_the_panel(self):
        self.stand_in('coin.wallet_amount', return_value=Decimal(3))
        self.stand_in('quibs.movable', return_value=[])
        order = []
        for name in ('leave_unpaid_quibs', 'burn_departed'):
            self.stand_in(f'quibs.{name}', side_effect=lambda *args, name=name, **kwargs: order.append(name))
        self.at(1)
        answer = self.client.get(reverse('quibloom_wallet', args=[self.meadow.pk])).json()
        self.assertIn('Paid until', answer['upkeep'])
        self.assertEqual(order, ['leave_unpaid_quibs', 'burn_departed'])

    def test_one_that_left_because_nobody_paid(self):
        self.at(7)
        with transaction.atomic():
            keeper = game.locked_keeper(self.meadow, self.user)
            self.assertTrue(upkeep.leave_unpaid(keeper, game.current_quib(keeper)))
        self.assertIn('because its upkeep was not paid', self.page('quibloom', self.meadow.pk))
        page = self.page('quibloom_quib', self.mine.pk)
        for text in ('Left for good, because its upkeep was not paid', 'its upkeep was paid until', art.title(self.mine.traits)):
            self.assertIn(text, page)
        self.assertNotIn('neglected', page)
        # Also when there was no care left to keep.
        Quib.objects.update(left_entry=None)
        cache.clear()
        self.assertIn(art.title(self.mine.traits), self.page('quibloom_quib', self.mine.pk))

    def test_the_stats_it_was_taken_out_with(self):
        self.at(1)
        with transaction.atomic():
            keeper = game.locked_keeper(self.meadow, self.user)
            quib = game.current_quib(keeper)
            quib.saved = proof.stats_record(quib, keeper.pet, keeper.pet['last_time'])
            quib.pet, quib.saved_cid, quib.status = keeper.pet, 'QmStats', Quib.STATUS_OUT
            quib.save()
        page = self.page('quibloom_quib', quib.pk)
        for text in ('Its stats when it was taken out', 'QmStats', 'exactly these stats', '<dt>Food</dt>', '2.0 days'):
            self.assertIn(text, page)
        self.assertNotIn('Wrong', page)
        Quib.objects.update(status=Quib.STATUS_PLAYING)
        self.assertNotIn('exactly these stats', self.page('quibloom_quib', quib.pk))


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
        garden = self.garden(burn_percent=Decimal('2.5'))
        self.stand_in('coin.garden_stats', return_value=STATS)
        self.stand_in('coin.supply_info', return_value=SUPPLY)
        page = self.page('quibloom_coin', garden.pk)
        for number in ('999,000,000', '250,000', '750,000.5', '4,321', '7'):
            self.assertIn(f'<dd class="stat-value">{number}</dd>', page)
        self.assertIn(reverse('explorer_asset_detail', args=['PRACTICE/SPARK']), page)
        text = re.sub(r'<[^>]+>', ' ', page.partition('<main')[2].partition('</main>')[0])
        # Short enough to read, with the part about interest.
        self.assertLessEqual(len(text.split()), 500)

    def test_the_node_is_off_or_the_game_is_new(self):
        self.assertIn('be read from the network right now', self.page('quibloom_coin', self.garden().pk))
        new = self.garden('New', Garden.STATUS_SETTING_UP)
        self.assertIn('being set up', self.page('quibloom_coin', new.pk))

    def test_a_game_with_evr(self):
        self.stand_in('coin.garden_stats', return_value={**STATS, 'supply': None})
        self.stand_in('coin.supply_info', return_value={**FIXED, 'supply': None})
        page = self.page('quibloom_coin', self.garden(coin='EVR', coin_name='EVR', units=8, burn_percent=0).pk)
        self.assertNotIn('destroyed</strong>', page)
        self.assertNotIn('None', page)
        self.assertIn(reverse('explorer'), page)

    def test_what_is_destroyed(self):
        self.stand_in('coin.garden_stats', return_value=STATS)
        self.stand_in('coin.supply_info', return_value=FIXED)
        for percent, said in ((0, None), ('2.5', '2.5% of purchases is destroyed'), (100, '100% of purchases is destroyed')):
            page = self.page('quibloom_coin', self.garden(f'Game {percent}', burn_percent=Decimal(percent)).pk)
            self.assertIn(said or 'It goes back', page)
            self.assertEqual('estroyed by this game' in page, said is not None)
        shop = {
            0: 'Everything you pay goes back to the rewards for players.',
            '2.5': '2.5% of what you pay is destroyed for good. The rest goes back', 50: 'Half of what you pay',
            100: 'Everything you pay is destroyed for good.',
        }
        for percent, text in shop.items():
            self.assertIn(text, game.pay_rule(self.garden(f'Shop {percent}', burn_percent=Decimal(percent))))

    def test_whether_more_can_be_made(self):
        self.stand_in('coin.garden_stats', return_value=STATS)
        supply = self.stand_in('coin.supply_info', return_value=FIXED)
        garden = self.garden()
        page = self.page('quibloom_coin', garden.pk)
        self.assertIn('The first 1,000,000,000 Spark started here. No more can ever be made.', page)
        self.assertIn('No more Spark can ever be made, so players', page)
        self.assertNotIn('More was made', page)
        supply.return_value = SUPPLY
        page = self.page('quibloom_coin', garden.pk)
        for text in ('The first 1,000,000,000 Spark started here. More can be made.', 'The people who run this game can make more Spark',
                     '<dt>May 4, 2026</dt><dd>500 Spark added</dd>'):
            self.assertIn(text, page)
        Garden.objects.filter(pk=garden.pk).update(is_new_coin=False)
        self.assertIn('Whoever holds PRACTICE/SPARK! can make more', self.page('quibloom_coin', garden.pk))
        supply.side_effect = NodeUnavailable('The node is off.')
        page = self.page('quibloom_coin', garden.pk)
        self.assertNotIn('ever be made', page)
        self.assertNotIn('can make more', page)

    def test_what_happens_when_the_coins_run_out(self):
        page = self.page('quibloom_coin', self.garden(**UPKEEP_IN_COIN).pk)
        for text in ('stays counted', 'still pay upkeep with it', 'leave for unpaid upkeep while'):
            self.assertIn(text, page)
        self.assertNotIn('pkeep', self.page('quibloom_coin', self.garden('Free', **NO_UPKEEP).pk))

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
        self.assertNotIn('Broken', page)

    def test_one_game(self):
        garden = self.garden()
        self.stand_in('coin.garden_stats', return_value=STATS)
        page = self.page('quibloom_manage_garden', garden.pk)
        self.assertIn('players pay their own network fees', page)
        self.assertNotIn('value="fees"', page)
        self.assertIn('167.04 Spark a day', page)
        self.assertIn('3,000 Spark', page)

    def test_adding_coins_needs_the_password(self):
        garden = self.garden()
        address = reverse('quibloom_manage_garden', args=[garden.pk])
        deposit = self.stand_in('coin.deposit', return_value=self.action(ChainAction.STATUS_SENT))
        self.assertContains(self.client.post(address, {'step': 'deposit', 'amount': '5'}), 'password')
        deposit.assert_not_called()
        confirm_password_recently(self.client)
        self.client.post(address, {'step': 'deposit', 'amount': '5'})
        deposit.assert_called_once_with(self.staff, garden, '5')

    def make_more(self, garden, step='check_more', **typed):
        return self.client.post(reverse('quibloom_manage_garden', args=[garden.pk]), {'step': step, **typed})

    def test_making_more(self):
        garden = self.garden()
        self.stand_in('coin.garden_stats', return_value=STATS)
        self.stand_in('coin.supply_info', return_value=SUPPLY)
        self.stand_in('coin.fee_estimates', return_value={**FEES, 'wallet_evr': Decimal(500)})
        self.stand_in('views.parse_amount', side_effect=lambda typed, coin: Decimal(typed))
        made = self.stand_in('coin.make_more', return_value=self.action(ChainAction.STATUS_SENT))
        page = self.page('quibloom_manage_garden', garden.pk)
        for text in ('Make more Spark', 'It costs 100 test EVR each time', 'about 0.0124', '500 Spark added'):
            self.assertIn(text, page)
        response = self.make_more(garden, amount='1000')
        for text in ('Make 1,000 more Spark?', '1,000,001,500 Spark', 'Still possible', 'name="amount" value="1000"'):
            self.assertContains(response, text)
        self.assertNotContains(response, 'nobody can ever make more')
        response = self.make_more(garden, amount='', final='yes')
        for text in ('Fix the number of Spark for good?', 'nobody can ever make more Spark', 'name="final" value="yes"'):
            self.assertContains(response, text)
        made.assert_not_called()
        asked = self.make_more(garden, 'make_more', amount='1000', final='yes')
        self.assertContains(asked, 'Make 1000 more Spark, for 100 test EVR and a small network fee. After that, no more Spark can ever be made.')
        made.assert_not_called()
        confirm_password_recently(self.client)
        self.make_more(garden, 'make_more', amount='1000', final='yes')
        made.assert_called_once_with(self.staff, garden, '1000', final=True)

    def test_when_more_cannot_be_made(self):
        garden = self.garden()
        self.stand_in('coin.garden_stats', return_value=STATS)
        supply = self.stand_in('coin.supply_info', return_value=FIXED)
        self.stand_in('views.parse_amount', side_effect=lambda typed, coin: Decimal(typed))
        page = self.page('quibloom_manage_garden', garden.pk)
        self.assertIn('Can never be made', page)
        self.assertNotIn('id="make-more"', page)
        self.assertIn('No more Spark can ever be made.', self.said(self.make_more(garden, amount='5')))
        supply.return_value = {**SUPPLY, 'can_make_more': False, 'why_not': 'Only someone else can.'}
        page = self.page('quibloom_manage_garden', garden.pk)
        self.assertIn('Only someone else can.', page)
        self.assertNotIn('value="check_more"', page)
        supply.return_value = SUPPLY
        self.assertIn('at most 21,000,000,000', self.said(self.make_more(garden, amount='20999999999')))
        self.assertIn('you have 3.', self.said(self.make_more(garden, amount='5')))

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
        MainAsset.objects.create(root_name='PRACTICE', treasury=self.pot)
        self.stand_in('views.held_coins', return_value=self.HELD)
        self.stand_in('coin.call', return_value=None)
        self.stored = self.stand_in('views.storage_is_ready', return_value=True)
        self.stand_in('coin.is_reissuable', side_effect=lambda coin: coin == 'APPLES')
        self.stand_in('forms.normalize_coin', side_effect=str)
        self.stand_in('forms.coin_units', side_effect={'APPLES': 2, 'EVR': 8}.get)
        # parse_amount asks for the decimal places itself.
        patcher = patch('Chain.chain.coin_units', side_effect={'APPLES': 2, 'EVR': 8}.get)
        patcher.start()
        self.addCleanup(patcher.stop)

    def typed(self, **changes):
        """The form as it comes, with some fields filled in differently."""
        form = self.client.get(self.address).context['form']
        fields = {name: form[name].value() for name in form.fields}
        fields |= {f'details-{name}': form.details[name].value() for name in form.details.fields}
        fields = {name: None if value is False else value for name, value in fields.items()}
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
        self.assertEqual((quote['fund'], quote['most']), ('1,000,000,000 Spark', '167.04 Spark'))
        self.assertIn('100 test EVR', quote['cost'])

    ICON = base64.b64encode(b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR' + (32).to_bytes(4, 'big') * 2 + b'x' * 60_000).decode()

    def test_the_details_of_a_new_coin(self):
        create = self.stand_in('coin.create_garden', return_value=self.garden())
        confirm_password_recently(self.client)
        text = 'Two lines,\r\n"quoted" & <b>bold</b>'
        checked = self.client.post(self.address, self.typed(
            title='Orchard', new_name='PLUMS', reissuable='on',
            **{'details-description': text, 'details-icon': self.ICON, 'details-website_url': 'https://example.com', 'details-forsale': 'on'},
        ))
        for shown in ('You can make more later', '<dt>Name</dt><dd>Plums</dd>', 'https://example.com', '&lt;b&gt;bold', 'data:image/png;base64'):
            self.assertContains(checked, shown)
        carried = {
            unescape(name): unescape(value)
            for name, value in re.findall(r'<input type="hidden" name="([\w-]+)" value="([^"]*)">', checked.content.decode())
        }
        self.client.post(self.address, {**carried, 'step': 'confirm'})
        sent = create.call_args.kwargs
        self.assertTrue(sent['reissuable'])
        self.assertEqual(sent['details'], {
            'name': 'Plums', 'type': 'Tokens', 'description': text,
            'icon': self.ICON, 'website_url': 'https://example.com', 'forsale': True,
        })
        edited = self.client.post(self.address, {**carried, 'step': 'edit'})
        self.assertContains(edited, self.ICON)
        self.assertTrue(edited.context['form']['reissuable'].value())

    def test_untouched_details_follow_the_game(self):
        checked = self.client.post(self.address, self.typed(title='Orchard', new_name='RED_PLUMS'))
        details = checked.context['quote']['details'].fields
        self.assertEqual(details['name'], 'Red plums')
        self.assertIn('The coin of Orchard, a game', details['description'])
        # The box starts as the site's setting for new coins says: reissuable.
        self.assertContains(checked, 'You can make more later')
        page = self.page('quibloom_create')
        self.assertIn('data-description="The coin of {title}, a game', page)
        self.assertIn('name="details-type" value="Tokens"', page)

    def test_a_mistake_in_the_details(self):
        response = self.client.post(self.address, self.typed(**{'details-website_url': 'example'}))
        self.assertNotIn('quote', response.context)
        self.assertContains(response, 'Something needs another look')
        self.assertContains(response, 'This must be an http, https or ipfs URL')
        # They are not used for a coin that exists already.
        response = self.client.post(self.address, self.typed(
            coin_choice='existing', coin='APPLES', deposit='20', **{'details-website_url': 'example'},
        ))
        self.assertIsNone(response.context['quote']['details'])
        self.assertContains(response, 'Whoever has APPLES! can make more')

    def test_file_storage_is_off(self):
        self.stored.return_value = False
        self.assertIn('IPFS Desktop', self.page('quibloom_create'))
        create = self.stand_in('coin.create_garden')
        confirm_password_recently(self.client)
        for step in ('check', 'confirm'):
            response = self.client.post(self.address, self.typed(title='My own', step=step))
            self.assertContains(response, 'value="My own"')
            self.assertIn('Nothing was sent', self.said(response))
        create.assert_not_called()
        self.assertIn('quote', self.client.post(self.address, self.typed(coin_choice='existing', coin='APPLES', deposit='20')).context)

    def test_the_part_that_is_destroyed(self):
        page = self.page('quibloom_create')
        box = re.search(r'<input[^>]*name="burn_percent"[^>]*>', page).group()
        for text in ('type="number"', 'value="0"', 'min="0"', 'max="100"', 'step="0.01"'):
            self.assertIn(text, box)
        self.assertRegex(page, r'<option value="APPLES"[^>]*data-reissuable="yes"')
        checked = self.client.post(self.address, self.typed(burn_percent='2.50'))
        self.assertContains(checked, '2.5%')
        self.assertIn('burn_percent', self.errors(burn_percent='2.555')[0])
        self.assertIn('burn_percent', self.errors(burn_percent='101')[0])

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

    def test_the_chances_must_fit_together(self):
        full = {'chance_uncommon': '80', 'chance_rare': '20', 'chance_epic': '0', 'chance_ultra': '0'}
        self.assertIn('quote', self.client.post(self.address, self.typed(**full)).context)
        wrong, _response = self.errors(chance_uncommon='80', chance_rare='20', chance_epic='3', chance_ultra='1')
        self.assertEqual(list(wrong), ['chance_uncommon'])
        self.assertIn('Yours make 104.', wrong['chance_uncommon'][0])

    def test_something_has_to_be_asked_for_keeping_a_quib(self):
        free = {f'upkeep_{period}': '0' for period in upkeep.PERIODS}
        wrong, _response = self.errors(**free)
        self.assertEqual(list(wrong), ['upkeep_day'])
        checked = self.client.post(self.address, self.typed(**{**free, 'upkeep_week': '5'}))
        self.assertIn('quote', checked.context)
        self.assertContains(checked, 'Not offered', count=3)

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
        self.stand_in('coin.create_garden', side_effect=ChainError('Too little EVR.'))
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


class RewardPageTests(PageTestCase):
    """What the pages say about earning power, damping, moving and swapping."""

    def setUp(self):
        super().setUp()
        clock = patch('Quibloom.game.timezone.now', side_effect=lambda: datetime.fromtimestamp(NOW + 60, timezone.utc))
        clock.start()
        self.addCleanup(clock.stop)
        # Signed in at the time of these pages, or the session is over by then.
        self.client.force_login(self.user)
        self.meadow, self.forest = self.garden(units=2), self.garden(title='Forest')
        self.mine = self.quib(self.meadow)

    def card(self, garden, movable):
        self.stand_in('coin.wallet_amount', return_value=Decimal(3))
        self.stand_in('quibs.movable', return_value=movable)
        self.stand_in('views.fund.look')
        return self.client.get(reverse('quibloom_wallet', args=[garden.pk])).json()['card']

    def test_the_odds_and_ranges_are_shown_before_paying(self):
        self.client.force_login(self.staff)
        self.stand_in('quibs.offer', return_value=self.quib(self.meadow, Quib.STATUS_OFFERED, user=self.staff))
        page = self.page('quibloom_new', self.meadow.pk)
        for text in ('Earns 50% to 70%', 'Earns 250% to 500%', '458% on average', 'average is 100%'):
            self.assertIn(text, page)
        self.assertIn('250–500%', self.page('quibloom_quibs', self.meadow.pk))

    def test_the_card_says_what_is_earned_now(self):
        day = int(NOW // 86400)
        Keeper.objects.filter(pk=self.mine.keeper_id).update(earned_day=day, earned_today=50 * 10 ** 8)
        Garden.objects.filter(pk=self.meadow.pk).update(pace=2_500, fund_seen_at=datetime.fromtimestamp(NOW, timezone.utc))
        card = self.card(self.meadow, [])
        self.assertIn(f'Earns {proof.percent(rewards.power_of(self.mine))}', card)
        self.assertIn('rewards pay 80% for now', card)
        self.assertIn('rewards pay 25% for everyone', card)
        self.assertNotIn('Swap it', card)

    def test_a_quib_from_another_game_can_be_swapped_in(self):
        other = self.quib(self.forest, Quib.STATUS_OUT)
        card = self.card(self.meadow, [other])
        self.assertIn(reverse('quibloom_swap', args=[self.meadow.pk]), card)
        self.assertIn('Last played in Forest', card)
        self.assertIn('Upkeep for the first day: 0.1 test EVR', card)
        confirm_password_recently(self.client)
        swap = self.stand_in('quibs.swap', side_effect=ChainError('This quib is not in your wallet.'))
        answer = self.client.post(reverse('quibloom_swap', args=[self.meadow.pk]), {'asset': other.asset})
        self.assertEqual(swap.call_args.args, (self.meadow, self.user, other.asset))
        self.assertIn('not in your wallet', self.said(answer))

    def test_a_game_that_cannot_pay_for_long_says_so(self):
        self.client.force_login(self.staff)
        self.stand_in('uptime.now', return_value=datetime.fromtimestamp(NOW, timezone.utc))
        Garden.objects.filter(pk=self.meadow.pk).update(pace=5_000, fund_seen_at=datetime.fromtimestamp(NOW, timezone.utc))
        self.stand_in('coin.garden_stats', return_value=STATS)
        self.assertIn('50%, because the fund is low', self.page('quibloom_manage_garden', self.meadow.pk))
