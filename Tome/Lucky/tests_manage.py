"""The pages for admins, the regular job, and the casino in the arcade lobby. The network is the ledger of tests_bank.py."""
import sys
from decimal import Decimal
from fractions import Fraction
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.admin.sites import site
from django.contrib.messages import get_messages
from django.core.management import call_command
from django.db.models import F
from django.template import Context, Template
from django.test import RequestFactory
from django.urls import reverse

from Chain.ledger_testing import fake_storage
from Chain.actions import fail_action
from Chain.chain import EVR, NodeUnavailable, ChainError, to_sats
from Quibloom import coin as quibloom
from User.testing import confirm_password_recently

from . import bank, forms, machines, manage, options, play
from .games import BY_SLUG
from .games.base import Result
from .models import Book, House, Machine, Transfer
from .tests_bank import APPLES, CHIP, BankTestCase, MachineCase, RefillTests

SPARK = 'PRACTICE/SPARK'


class ManageMixin:
    """An admin who is signed in, and the ledger behind what the pages ask."""

    def setUp(self):
        super().setUp()
        def held(user):
            found = {coin: sats for (name, coin), sats in self.ledger.items() if name == user.username and sats and '!' not in coin}
            return sorted(((coin, Decimal(sats) / 10 ** 8) for coin, sats in found.items()), key=lambda one: (one[0] != EVR, one[0]))
        for target, stand_in in {
            'Lucky.manage.held_coins': held, 'Lucky.forms.held_coins': held, 'Lucky.manage.storage_is_ready': lambda: True,
            'Chain.page.refresh_actions': lambda *args: None, 'Lucky.manage.refresh_actions': lambda *args: None,
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sign_in(self.staff)

    def sign_in(self, user):
        self.client.force_login(user)
        confirm_password_recently(self.client)

    def page(self, name, *args, status=200):
        response = self.client.get(reverse(name, args=args))
        self.assertEqual(response.status_code, status)
        return response

    def send(self, name, *args, said=None, **values):
        response = self.client.post(reverse(name, args=args), values)
        if said is not None:
            self.assertIn(said, ' '.join(str(message) for message in get_messages(response.wsgi_request)))
        return response


class GuardTests(ManageMixin, MachineCase):
    def test_only_admins(self):
        machine = self.open()
        pages = [('lucky_manage',), ('lucky_create',), ('lucky_manage_house', self.house.pk), ('lucky_new_machine', self.house.pk), ('lucky_manage_machine', machine.pk)]
        steps = [(f'lucky_{name}', self.house.pk) for name in ('deposit', 'withdraw', 'pause')]
        steps += [(f'lucky_{name}', machine.pk) for name in ('fill_machine', 'machine_terms', 'pause_machine', 'close_machine', 'return_rest')]
        self.sign_in(self.anna)
        for name, *args in pages + steps:
            answer = self.client.post(reverse(name, args=args), {'amount': '1', 'paused': 'yes', 'step': 'confirm'})
            self.assertRedirects(answer, reverse('dec_poker_lobby'), fetch_redirect_response=False)
        self.client.logout()
        for name, *args in pages:
            self.assertIn('login', self.client.get(reverse(name, args=args)).headers['Location'])
        machine.refresh_from_db()
        self.house.refresh_from_db()
        self.assertEqual((machine.status, self.house.status), ('open', 'open'))
        self.sign_in(self.staff)
        for name, *args in steps:
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 405, name)

    def test_moving_coins_asks_for_the_password(self):
        machine, before = self.open(), Transfer.objects.count()
        self.client.logout()
        self.staff.set_password('pw')
        self.staff.save()
        self.client.force_login(self.staff)
        for name, pk in (('lucky_deposit', self.house.pk), ('lucky_withdraw', self.house.pk), ('lucky_fill_machine', machine.pk),
                         ('lucky_close_machine', machine.pk), ('lucky_return_rest', machine.pk)):
            self.assertContains(self.send(name, pk, amount='5'), 'Confirm it\'s you', msg_prefix=name)
        for name, *args in (('lucky_create',), ('lucky_new_machine', self.house.pk)):
            self.assertContains(self.send(name, *args, step='confirm'), 'Confirm it\'s you', msg_prefix=name)
        machine.refresh_from_db()
        self.assertEqual((Transfer.objects.count(), machine.status), (before, 'open'))


class CreateTests(ManageMixin, BankTestCase):
    def garden(self, title='Meadow'):
        from Quibloom import options as game_options
        garden = quibloom.create_garden(self.staff, title=title, coin_choice='new', options=game_options.to_json(game_options.defaults()))
        self.confirm()
        quibloom.refresh_garden(garden)
        return garden

    def typed(self, **values):
        """The form as it comes back from the page, with what somebody changed."""
        response = self.page('lucky_create')
        form = response.context['form']
        found = {name: form[name].value() for name in form.fields}
        found = {name: 'on' if value is True else value for name, value in found.items() if value not in (None, False)}
        details = {f'details-{name}': form.details[name].value() or '' for name in form.details.fields}
        return {**found, **details, **values}

    def test_with_nothing_there_yet(self):
        self.assertContains(self.page('lucky_manage'), 'No casino yet')
        response = self.page('lucky_create')
        self.assertNotContains(response, 'coin_shared"')
        self.assertContains(response, 'can’t be EVR'.replace('’', "'"))
        # EVR is no choice.
        self.assertNotContains(response, 'value="EVR"')

    def test_a_new_coin(self):
        typed = self.typed()
        quote = self.client.post(reverse('lucky_create'), {**typed, 'step': 'check'})
        self.assertContains(quote, '100 test EVR, plus a small network fee')
        self.assertContains(quote, 'No, it only pays players')
        self.assertFalse(House.objects.exists())
        response = self.client.post(reverse('lucky_create'), {**dict(quote.context['form'].carried()), 'step': 'confirm'})
        house = House.objects.get()
        self.assertRedirects(response, reverse('lucky_manage_house', args=[house.pk]))
        self.assertEqual((house.coin, house.source, house.garden, house.title), (CHIP, 'new', None, 'Lucky Tome'))
        self.assertEqual(self.published['chips']['name'], 'Chip')
        self.confirm()
        self.assertContains(self.page('lucky_manage_house', house.pk), 'Everything that belongs to players')
        self.assertEqual(house.machines.filter(status='open').count(), 4)
        self.assertContains(self.page('lucky_manage'), 'Lucky Tome')
        self.check_books(house)

    def test_the_coin_of_a_quibloom_game_is_the_easy_choice(self):
        garden = self.garden()
        typed = self.typed()
        self.assertEqual((typed['coin_choice'], typed['garden'], typed['start_from'], typed['start']), ('shared', str(garden.pk), 'fund', '100000000'))
        quote = self.client.post(reverse('lucky_create'), {**typed, 'step': 'check'})
        self.assertContains(quote, 'The reward fund of Meadow')
        self.send('lucky_create', **{**typed, 'step': 'confirm'}, said='is being set up')
        house = House.objects.get()
        self.assertEqual((house.coin, house.source, house.garden), (SPARK, 'garden', garden))
        self.confirm()
        self.check_books(house)
        too_much = self.client.post(reverse('lucky_create'), {**typed, 'title': 'Another', 'start': '900000000', 'step': 'check'})
        self.assertContains(too_much, 'That is too much')

    def test_sharing_without_taking_from_the_fund(self):
        garden = self.garden()
        self.add('staff', SPARK, to_sats(50000))
        fund = self.ledger[garden.pot.address, SPARK]
        self.send('lucky_create', **self.typed(start_from='wallet', start='30000', step='confirm'), said='is being set up')
        house = House.objects.get()
        self.assertEqual((house.coin, house.source, house.garden), (SPARK, 'existing', garden))
        self.assertEqual((self.ledger[garden.pot.address, SPARK], self.ledger['staff', SPARK]), (fund, to_sats(20000)))
        self.assertTrue(bank.can_withdraw(house))

    def test_a_coin_from_the_wallet_that_is_enough_for_the_machines(self):
        typed = self.typed(coin_choice='existing', coin=APPLES, deposit='500', step='check')
        self.assertContains(self.client.post(reverse('lucky_create'), typed), 'need at least 19,980')
        quote = self.client.post(reverse('lucky_create'), {**typed, 'min_bet': '0.02', 'max_bet': '5'})
        self.assertContains(quote, '25 APPLES each')
        self.assertContains(quote, 'Yes, while the casino is paused')
        none = self.client.post(reverse('lucky_create'), {**typed, 'machine_share': '0', 'min_bet': '1'})
        self.assertContains(none, 'The bank is too small for: ')

    def test_what_is_refused(self):
        for values, reason in (
            ({'coin_choice': 'existing', 'coin': EVR, 'deposit': '10'}, 'Choose a coin from your wallet'),
            ({'coin_choice': 'existing', 'coin': APPLES, 'deposit': '5000'}, 'You have 1,000 APPLES'),
            ({'max_bet': '0'}, 'Enter a number'), ({'min_bet': '10', 'max_bet': '2'}, 'lower than the smallest bet'),
            ({'title': ''}, 'Give the casino a name'), ({'new_name': 'x'}, 'use 2 to 13 letters'), ({'coin_choice': 'shared'}, 'Choose'),
            ({'machine_share': '21'}, 'from 0 to 20'),
        ):
            response = self.client.post(reverse('lucky_create'), self.typed(**{**values, 'step': 'confirm'}))
            self.assertContains(response, reason, msg_prefix=str(values))
            self.assertContains(response, 'Something needs another look')
        self.assertFalse(House.objects.exists())

    def test_nothing_typed_gets_lost_without_the_node(self):
        typed = self.typed(title='The Lantern', new_name='GLOW')
        with patch('Lucky.manage.held_coins', side_effect=NodeUnavailable('The node is off.')):
            response = self.client.post(reverse('lucky_create'), {**typed, 'step': 'check'})
        self.assertContains(response, 'The node is off.')
        self.assertContains(response, 'The Lantern')
        self.assertContains(response, 'GLOW')

    def test_a_new_coin_needs_ipfs(self):
        typed = self.typed(step='confirm')
        with patch('Lucky.manage.storage_is_ready', return_value=False):
            self.send('lucky_create', **typed, said='file storage (IPFS)')
        self.assertFalse(House.objects.exists())


class HouseTests(ManageMixin, MachineCase):
    def test_the_numbers(self):
        machine = self.machine(self.house, amount=3000)
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(1, 2))):
            for _spin in range(4):
                self.play(machine, 10)
        apples = self.open()
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(3))):
            self.play(apples, 2)
        response = self.page('lucky_manage_house', self.house.pk)
        self.assertEqual(response.context['money']['state'], 'right')
        found = {one['name']: one for one in response.context['returns']}
        self.assertEqual((found['lucky-lanterns']['bet'], found['lucky-lanterns']['actual'], found['lucky-lanterns']['expected']), (40, 50, '95.07%'))
        # 3 apples, which stood for 6 chips.
        self.assertEqual((found['Orchard']['paid'], found['Orchard']['paid_coin'], found['Orchard']['actual']), (3, 'APPLES', 300))
        self.assertEqual((response.context['sold']['evr'], response.context['sold']['to_admins'], response.context['jackpot']), (10, 2, 8))

    def test_when_the_money_does_not_add_up(self):
        page = lambda: self.page('lucky_manage_house', self.house.pk)
        self.add('casino-pot1', CHIP, 5)
        self.assertEqual(page().context['money']['state'], 'more')
        self.add('casino-pot1', CHIP, -10)
        self.assertContains(page(), 'something is missing')
        # The jackpot lies at an address of its own.
        self.add('casino-pot1', CHIP, 5)
        self.add('casino-till1', EVR, -1)
        self.assertContains(page(), 'something is missing')
        # With a payment on its way it is only too early to say.
        bank.deposit(self.staff, self.house, 1) if self.ledger.get(('staff', CHIP)) else self.open_on_the_way()
        self.assertEqual(page().context['money']['state'], 'waiting')

    def open_on_the_way(self):
        machines.open_machine(self.staff, self.house, title='New', game='lucky-lanterns', coin=APPLES, amount=600, min_bet=1, max_bet=1)

    def test_without_the_node(self):
        with patch('Lucky.bank.balance', side_effect=NodeUnavailable('off')):
            self.assertContains(self.page('lucky_manage_house', self.house.pk), 'be reached, so this can&#x27;t'.replace('&#x27;', "'"))

    def test_pausing_and_the_bank(self):
        self.send('lucky_pause', self.house.pk, paused='yes', said='is paused')
        self.assertContains(self.page('lucky_manage_house', self.house.pk), 'This bank can\'t be taken out')
        self.send('lucky_withdraw', self.house.pk, amount='5', said='be taken out')
        # Only a town opens it again (tests_district).
        self.send('lucky_pause', self.house.pk, paused='no', said='Join it to a town')
        self.add('staff', CHIP, to_sats(50))
        self.house.refresh_from_db()
        before = self.house.bank_sats
        self.send('lucky_deposit', self.house.pk, amount='50', said='Added 50')
        self.confirm()
        self.house.refresh_from_db()
        self.assertEqual(self.house.bank_sats, before + to_sats(50))
        self.send('lucky_deposit', self.house.pk, amount='x', said='must be a number')

    def test_taking_out(self):
        house = self.open_house(House.FROM_WALLET, 'River', coin=APPLES, deposit='500')
        self.assertContains(self.page('lucky_manage_house', house.pk), 'Pause the casino first')
        bank.set_paused(house, True)
        self.assertContains(self.page('lucky_manage_house', house.pk), 'Up to 500 APPLES')
        self.send('lucky_withdraw', house.pk, amount='200', said='Took 200')
        self.confirm()
        self.assertEqual(self.ledger['staff', APPLES], self.start - to_sats(300))


class MachinePageTests(ManageMixin, MachineCase):
    market = RefillTests.market

    def typed(self, **values):
        return {'game': 'lucky-lanterns', 'title': 'Orchard', 'pays': 'coin', 'coin': APPLES, 'amount': '600', 'rate': '0.5', 'min_bet': '1',
                'max_bet': '10', 'step': 'check', **values}

    def check(self, **values):
        return self.client.post(reverse('lucky_new_machine', args=[self.house.pk]), self.typed(**values))

    def test_opening_one_that_pays_another_coin(self):
        response = self.page('lucky_new_machine', self.house.pk)
        self.assertNotContains(response, 'value="EVR"')
        self.assertContains(response, 'data-most="299"')
        quote = self.check()
        self.assertContains(quote, '600 APPLES from your wallet')
        self.assertContains(quote, 'you pay the network fees of these trades')
        self.assertEqual((quote.context['quote']['needed'], quote.context['quote']['covers']), (150, 4))
        self.assertFalse(Machine.objects.exists())
        response = self.client.post(reverse('lucky_new_machine', args=[self.house.pk]), {**dict(quote.context['form'].carried()), 'step': 'confirm'})
        machine = Machine.objects.get()
        self.assertRedirects(response, reverse('lucky_manage_machine', args=[machine.pk]))
        self.assertEqual((machine.owner, machine.coin, machine.follows_price, machine.status), (self.staff, APPLES, False, 'setting_up'))
        self.confirm()
        self.assertContains(self.page('lucky_manage_machine', machine.pk), 'staff, who opened this machine, pays the network fees')

    def test_the_price_of_a_pool_is_filled_in(self):
        self.market()
        self.assertContains(self.page('lucky_new_machine', self.house.pk), 'data-rate="0.4885"')
        self.check(rate='', follows_price='on', step='confirm')
        machine = Machine.objects.get()
        self.assertEqual((machine.terms['rate'], machine.follows_price), ('0.4885', True))

    def new(self, **values):
        return {'pays': 'new', 'coin': '', 'amount': '', 'rate': '', 'new_name': 'lantern_coin', 'new_supply': '50000', 'new_units': '2', **values}

    def test_opening_one_with_a_new_coin(self):
        # As the page sends them when nobody touched the details, and without JavaScript.
        form = self.page('lucky_new_machine', self.house.pk).context['form']
        details = {f'details-{name}': form.details[name].value() or '' for name in form.details.fields}
        quote = self.check(**self.new(**details))
        self.assertContains(quote, '100 test EVR, plus a small network fee')
        self.assertContains(quote, 'The site can make more later')
        self.assertContains(quote, 'The prizes of Orchard, a slot machine in the casino Night Garden.')
        self.assertFalse(Machine.objects.exists())
        self.assertFalse(self.published.keys() - {'chips'})
        evr = self.ledger['staff', EVR]
        response = self.client.post(reverse('lucky_new_machine', args=[self.house.pk]), {**dict(quote.context['form'].carried()), 'step': 'confirm'})
        machine, coin = Machine.objects.get(), 'PRACTICE/LANTERN_COIN'
        self.assertRedirects(response, reverse('lucky_manage_machine', args=[machine.pk]))
        self.assertEqual((machine.coin, machine.coin_name, machine.units, machine.pool_sats, machine.target_sats, machine.owner, machine.terms['rate']),
                         (coin, 'Lantern coin', 2, to_sats(50000), to_sats(50000), self.staff, '1'))
        self.assertEqual(evr - self.ledger['staff', EVR], to_sats('100.01'))
        self.assertEqual(self.ledger[self.house.pot.address, coin], to_sats(50000))
        published = next(document for key, document in self.published.items() if key != 'chips')
        self.assertEqual((published['name'], published['practice']['agreement'], published['practice']['supply'], published['practice']['more_can_be_made']),
                         ('Lantern coin', 'slot machine prizes', '50000', True))
        self.confirm()
        self.assertContains(self.page('lucky_manage_machine', machine.pk), 'Lantern coin')
        self.check_books(self.house)

    def test_a_new_coin_is_fixed_when_the_site_says_so(self):
        from Settings import coin_supply
        with fake_storage():
            coin_supply.set_fixed(True, self.staff)
        form = self.page('lucky_new_machine', self.house.pk).context['form']
        self.assertIn('No more can ever be made.', form.fields['new_supply'].help_text)
        details = {f'details-{name}': form.details[name].value() or '' for name in form.details.fields}
        quote = self.check(**self.new(**details))
        self.assertContains(quote, 'all there will ever be')
        self.client.post(reverse('lucky_new_machine', args=[self.house.pk]), {**dict(quote.context['form'].carried()), 'step': 'confirm'})
        published = next(document for key, document in self.published.items() if key != 'chips')
        self.assertFalse(published['practice']['more_can_be_made'])

    def test_a_new_coin_that_never_happened(self):
        self.check(**self.new(step='confirm'))
        machine = Machine.objects.get()
        fail_action(machine.open_action, 'no')
        machine.refresh_from_db()
        self.assertEqual((machine.status, machine.pool_sats), ('failed', 0))

    def test_what_is_refused_of_a_new_coin(self):
        self.units['PRACTICE/PLUM'] = 0
        for values, reason in (
            ({'new_name': ''}, '2 to 13 letters'), ({'new_name': 'PLUM'}, 'already exists. Choose another name, or pick'), ({'new_supply': '100'}, 'at least 300'),
            ({'new_supply': '1.5'}, 'whole number'), ({'details-website_url': 'example'}, 'marked below'), ({'rate': 'x'}, 'as a number'),
        ):
            response = self.check(**self.new(**values))
            self.assertContains(response, reason.replace('"', '&quot;'), msg_prefix=str(values))
            self.assertNotIn('quote', response.context)
        self.ledger['staff', EVR] = to_sats(99)
        self.assertContains(self.check(**self.new()), 'A new coin costs 100 test EVR, and you have 99')
        # The other choices don't ask for that.
        self.assertIn('quote', self.check().context)
        with patch('Lucky.manage.storage_is_ready', lambda: False):
            self.ledger['staff', EVR] = to_sats(500)
            self.assertContains(self.check(**self.new(step='confirm')), 'Nothing was sent.')
        self.assertFalse(Machine.objects.exists())

    def test_opening_one_that_pays_chips(self):
        self.assertContains(self.check(pays='chips', amount='3000'), 'from the bank. No network fee.')
        self.check(pays='chips', amount='3000', step='confirm')
        machine = Machine.objects.get()
        self.assertEqual((machine.status, machine.owner, machine.pool_sats, machine.terms['rate']), ('open', None, to_sats(3000), '1'))

    def test_what_is_refused(self):
        for values, reason in (
            ({'amount': '100'}, 'at least 150'), ({'amount': '2000'}, 'Your wallet has 1,000'), ({'coin': EVR}, 'Choose a coin'), ({'coin': 'PRACTICE!'}, 'Choose a coin'),
            ({'rate': ''}, 'as a number'), ({'max_bet': '0.5'}, 'whole numbers'), ({'min_bet': '5', 'max_bet': '2'}, 'be lower than the smallest'),
            ({'title': ''}, 'Give the machine a name'), ({'game': 'wheel'}, 'Choose a machine'), ({'pays': 'chips', 'amount': '9' * 12}, 'larger than'),
        ):
            response = self.check(**values)
            self.assertContains(response, reason, msg_prefix=str(values))
            self.assertNotIn('quote', response.context)

    def test_settings(self):
        machine = self.open()
        self.send('lucky_machine_terms', machine.pk, min_bet='1', max_bet='2', rate='0.8', follows_price='on', said='for new spins')
        machine.refresh_from_db()
        self.assertEqual((machine.terms, machine.follows_price), ({'min_bet': '1', 'max_bet': '2', 'rate': '0.8'}, True))
        self.assertContains(self.page('lucky_manage_machine', machine.pk), 'Earlier settings (1)')
        refused = self.send('lucky_machine_terms', machine.pk, min_bet='2', max_bet='7', rate='10')
        self.assertContains(refused, 'at least 6000')
        # What was typed is still there.
        self.assertContains(refused, 'value="7"')

    def test_filling_from_the_bank_raises_the_target(self):
        machine = self.machine(self.house, amount=3000)
        self.send('lucky_fill_machine', machine.pk, amount='4000', said='is filled')
        machine.refresh_from_db()
        self.assertEqual((machine.pool_sats, machine.target_sats), (to_sats(7000), to_sats(7000)))
        self.play(machine)
        machine.refresh_from_db()
        self.assertGreater(machine.pool_sats, to_sats(6000))

    def test_filling_is_for_the_one_who_opened_it(self):
        machine = self.open()
        self.send('lucky_fill_machine', machine.pk, amount='100', said='Added 100')
        self.confirm()
        machine.refresh_from_db()
        self.assertEqual(machine.pool_sats, to_sats(700))
        type(self.ben).objects.filter(pk=self.ben.pk).update(is_staff=True)
        self.sign_in(self.ben)
        self.assertContains(self.page('lucky_manage_machine', machine.pk), 'Only staff can fill this machine')
        self.send('lucky_fill_machine', machine.pk, amount='100', said='only they can fill it')

    def test_pausing_closing_and_getting_back_what_is_left(self):
        machine = self.open()
        self.send('lucky_pause_machine', machine.pk, paused='yes', said='is paused')
        self.send('lucky_pause_machine', machine.pk, paused='no', said='is open')
        self.send('lucky_close_machine', machine.pk, said='goes back to the wallet of staff')
        self.assertEqual(self.ledger['staff', APPLES], self.start)
        self.confirm()
        self.assertContains(self.page('lucky_manage_machine', machine.pk), 'Sent back 600 APPLES')
        self.send('lucky_return_rest', machine.pk, said='nothing to send back')

    def test_what_could_not_go_back_yet(self):
        machine = self.open()
        with patch('Lucky.machines.perform', side_effect=ChainError('The node is off.')):
            self.send('lucky_close_machine', machine.pk, said='The node is off.')
        self.assertContains(self.page('lucky_manage_machine', machine.pk), 'What is left')
        self.send('lucky_return_rest', machine.pk, said='600 APPLES goes back')
        self.assertEqual(self.ledger['staff', APPLES], self.start)

    def test_one_that_ran_empty_is_shown_everywhere(self):
        machine = self.open('150', max_bet='1')
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(5))):
            self.play(machine)
        lobby = Template('{% load lucky_tags %}{% lucky_lobby can_manage %}')
        for page in (self.page('lucky_manage'), self.page('lucky_manage_house', self.house.pk), self.page('dec_poker_lobby')):
            self.assertContains(page, 'A slot machine ran empty')
        page = self.page('lucky_manage_machine', machine.pk)
        self.assertContains(page, 'Ran empty, opens again once refilled')
        self.assertContains(page, 'It holds 147.5 APPLES')
        self.assertNotIn('ran empty', lobby.render(Context({'can_manage': False})))


class JobTests(ManageMixin, MachineCase):
    wheels = ()

    def refreshed(self, limit):
        """Where the job asks the network about payments."""

    def run_job(self):
        out = StringIO()
        # The wheel has tests of its own. Here it only matters that the job calls it.
        wheel = SimpleNamespace(run=lambda: iter(self.wheels))
        with patch('Lucky.management.commands.refresh_lucky.refresh_actions', self.refreshed), \
                patch.dict(sys.modules, {'Lucky.daily': wheel}), patch('Lucky.daily', wheel, create=True):
            call_command('refresh_lucky', stdout=out)
        return out.getvalue()

    def test_the_daily_wheel_is_looked_after(self):
        self.wheels = [('GEMS', ''), ('APPLES', 'You have no EVR.')]
        with self.assertLogs('Lucky.management.commands.refresh_lucky', 'WARNING') as logged:
            said = self.run_job()
        # Once for each network.
        self.assertIn('2 problems', said)
        self.assertIn('APPLES of the daily wheel: You have no EVR.', logged.output[0])

    def test_it_opens_settles_and_sends_back(self):
        machine = machines.open_machine(self.staff, self.house, title='A', game='lucky-lanterns', coin=APPLES, amount=600, min_bet=1, max_bet=1)
        type(machine.house.open_action).objects.update(status='confirmed')
        self.assertIn('0 problems', self.run_job())
        machine = Machine.objects.get()
        # Nobody sells the coin, so half of it is offered.
        self.assertEqual((machine.status, machine.sale_sats), ('open', to_sats(300)))
        machines.close(machine)
        self.run_job()
        self.assertEqual(self.ledger['staff', APPLES], self.start)
        self.check_books(self.house)

    def test_one_casino_with_a_problem_does_not_stop_the_others(self):
        other = self.open_house(title='Another', new_name='CHIPS')
        House.objects.update(status='setting_up')
        settle, seen = bank.settle, []
        def fails_first(house=None, user=None):
            seen.append(house.pk)
            if house.pk == self.house.pk:
                raise RuntimeError('broken')
            settle(house, user)
        with patch('Lucky.bank.settle', fails_first), self.assertLogs('Lucky.management.commands.refresh_lucky', 'ERROR'):
            said = self.run_job()
        self.assertEqual(seen, [self.house.pk, other.pk])
        self.assertIn('1 problems', said)
        other.refresh_from_db()
        # Ready, and waiting for a town.
        self.assertEqual(other.status, 'paused')

    def test_a_problem_is_shown_until_it_is_gone(self):
        machine = self.open()
        with patch('Lucky.refill.look_after', side_effect=ChainError('You have no EVR.')), self.assertLogs('Lucky.management.commands.refresh_lucky', 'WARNING'):
            self.run_job()
        page = self.page('lucky_manage_machine', machine.pk)
        self.assertContains(page, 'You have no EVR.')
        self.assertContains(page, 'be looked after')
        self.run_job()
        self.assertNotContains(self.page('lucky_manage_machine', machine.pk), 'You have no EVR.')

    def test_both_networks(self):
        from Tome.rpc_client import get_current_network_mode
        seen = []
        self.refreshed = lambda limit: seen.append(get_current_network_mode())
        self.run_job()
        self.assertEqual(seen, ['testnet', 'mainnet'])


class LobbyTests(ManageMixin, MachineCase):
    def test_the_arcade_has_no_door_to_the_casino(self):
        """Players go in from the night district of a town. tests_district has the town's card."""
        self.sign_in(self.anna)
        page = self.page('dec_poker_lobby')
        for gone in ('cabinet-lucky', 'You bet chips and can lose them', reverse('lucky', args=[self.house.pk]), reverse('lucky_manage')):
            self.assertNotContains(page, gone)
        self.sign_in(self.staff)
        page = self.page('dec_poker_lobby')
        self.assertNotContains(page, 'cabinet-lucky')
        self.assertContains(page, 'Only admins see this')
        self.assertContains(page, 'In no town, so it is paused')
        self.assertContains(page, reverse('lucky_manage_district', args=[self.house.pk]))

    def test_the_old_address_leads_to_the_towns(self):
        for method in ('get', 'post'):
            response = getattr(self.client, method)('/arcade/lucky/?from=saved')
            self.assertEqual(response.status_code, 308)
            self.assertEqual(response['Location'], f"{reverse('dec_poker_lobby')}#frontier-games")
        # Each casino keeps its own address.
        self.sign_in(self.anna)
        self.assertEqual(self.client.get(reverse('lucky', args=[self.house.pk])).status_code, 200)


class AdminTests(BankTestCase):
    def test_secrets_stay_secret(self):
        house = self.open_house()
        self.give(house, 100)
        self.spin(house)
        book, boss = Book.objects.get(), type(self.anna).objects.create_superuser('boss', password='pw')
        self.client.force_login(boss)
        page = reverse('admin:Lucky_book_change', args=[book.pk])
        for address in (page, reverse('admin:Lucky_book_changelist'), reverse('admin:Lucky_round_changelist')):
            self.assertNotContains(self.client.get(address), book.secret)
        self.assertContains(self.client.get(page), 'Not revealed yet')
        self.assertNotContains(self.client.get(f'{reverse("admin:Lucky_book_changelist")}?q={book.secret}'), book.commitment)
        play.reveal(house, self.seat(house))
        self.assertContains(self.client.get(page), book.secret)

    def test_nothing_can_be_changed(self):
        request = RequestFactory().get('/')
        request.user = self.staff
        for model, admin in site._registry.items():
            if model._meta.app_label == 'Lucky':
                self.assertFalse(admin.has_add_permission(request) or admin.has_change_permission(request) or admin.has_delete_permission(request))


class WordsTests(BankTestCase):
    def test_the_rules_of_a_casino(self):
        values = options.defaults()
        groups = dict(forms.described(values, 'Chip', False))
        self.assertNotIn(options.QUIBS, groups)
        self.assertIn(('What a chip costs', '0.01 test EVR'), groups[options.CHIPS])
        self.assertEqual(manage._with_percent('98.94 on Bank and 85.64 on Tie'), '98.94% on Bank and 85.64% on Tie')

    def test_a_failed_machine_is_not_there(self):
        house = self.open_house()
        machine = machines.open_machine(self.staff, house, title='A', game='lucky-lanterns', coin=APPLES, amount=600, min_bet=1, max_bet=1)
        fail_action(Machine.objects.get().open_action, 'no')
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('lucky_manage_machine', args=[Machine.objects.get().pk])).status_code, 404)
        self.assertEqual(machine.title, 'A')
