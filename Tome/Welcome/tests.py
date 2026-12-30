"""EVR for new accounts. The network is replaced by a small stand-in."""
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from Practice.actions import fail_action
from Practice.chain import NodeUnavailable, Party, PracticeError, to_amount
from Practice.models import ChainAction
from Settings.networks import set_site_network
from Tome.rpc_client import using_network_mode
from User.models import EmailVerification
from User.testing import confirm_password_recently
from Wallet.models import UserWallet, WalletAddress

from . import gifts, recovery_words
from .models import WelcomeGift, WelcomePool


class WelcomeTestCase(TestCase):
    def setUp(self):
        self.held, self.sent = Decimal(1000), []
        for target, stand_in in {
            'gifts.new_vault': self.vault,
            'gifts.balance': lambda address, coin: self.held,
            'views.balance': lambda addresses, coin: self.held,
            'gifts.user_party': lambda user: Party(keys={user.username: 'key'}, change=user.username),
            'gifts.vault_party': lambda record: Party(keys={record.address: 'key'}, change=record.address, spend_all=True),
            'gifts.perform': self.perform,
        }.items():
            self.enterContext(patch(f'Welcome.{target}', stand_in))
        self.boss = User.objects.create_superuser('boss', password='pw')
        self.pool = gifts.ready_pool()

    def vault(self):
        site, _created = UserWallet.objects.get_or_create(
            user=User.objects.get_or_create(username='system')[0], defaults={'name': 'site', 'entropy': '00' * 16},
        )
        index = WalletAddress.objects.count()
        return WalletAddress.objects.create(
            wallet=site, network_mode='testnet', address=f'pool{index}', wif='key', account=0, index=index,
        )

    def perform(self, user, kind, summary, build, *, details=None, record=None):
        action = ChainAction.objects.create(
            user=user, kind=kind, summary=summary, txid=f'{ChainAction.objects.count():064x}', status=ChainAction.STATUS_SENT,
        )
        if record:
            record(action)
        self.sent.append(build)
        return action

    def person(self, name, email=None, confirmed=True, wallet=True):
        user = User.objects.create_user(name, email=email or f'{name}@gmail.com', password='pw')
        EmailVerification.objects.create(user=user, is_verified=confirmed)
        if wallet:
            UserWallet.objects.create(user=user, name=name, entropy='00' * 16)
        return user

    def paid(self):
        """Who got how much in the last transaction."""
        return {to: to_amount(sats) for _sender, to, _coin, sats, *_rest in self.sent[-1].moves}

    def change_pool(self, **fields):
        WelcomePool.objects.filter(pk=self.pool.pk).update(**fields)


class PayTests(WelcomeTestCase):
    def test_new_accounts_get_ten_once(self):
        self.person('anna')
        self.person('ben')
        self.assertEqual(gifts.pay(), 2)
        self.assertEqual(self.paid(), {'anna': 10, 'ben': 10})
        self.assertEqual(self.sent[-1].payer.change, self.pool.vault.address)
        self.assertEqual(gifts.pay(), 0)
        self.assertEqual(len(self.sent), 1)

    def test_accounts_from_before_get_nothing(self):
        WelcomeGift.objects.filter(user=self.person('old')).delete()
        self.assertEqual(gifts.pay(), 0)

    def test_a_wallet_and_a_confirmed_email_come_first(self):
        self.person('nowallet', wallet=False)
        self.person('noemail', confirmed=False)
        off = self.person('off')
        User.objects.filter(pk=off.pk).update(is_active=False)
        self.assertEqual(gifts.pay(), 0)
        EmailVerification.objects.update(is_verified=True)
        self.assertEqual(gifts.pay(), 1)
        self.assertEqual(self.paid(), {'noemail': 10})

    def test_an_empty_pool_keeps_the_line_in_order(self):
        people = [self.person(f'p{number}') for number in range(4)]
        # Two gifts and the room for the fee, but not a third.
        self.held = Decimal('30.1')
        self.assertEqual(gifts.pay(), 2)
        self.assertEqual(self.paid(), {'p0': 10, 'p1': 10})
        self.assertTrue(gifts.needs_filling())
        self.held = Decimal('10.1')
        self.assertEqual(gifts.pay(), 0)
        self.assertEqual(gifts.status_of(people[2])['state'], 'line')
        self.held = Decimal(100)
        self.assertEqual(gifts.pay(), 2)
        self.assertEqual(self.paid(), {'p2': 10, 'p3': 10})
        self.assertFalse(gifts.needs_filling())

    def test_one_gift_for_a_mailbox_however_it_is_spelled(self):
        self.person('one', 'some.one@gmail.com')
        two = self.person('two', 'SomeOne+2@googlemail.com')
        self.assertEqual(gifts.pay(), 1)
        self.assertEqual(self.paid(), {'one': 10})
        self.assertEqual(gifts.pay(), 0)
        self.assertEqual(gifts.status_of(two)['state'], 'had')
        # Also after the first account is deleted.
        User.objects.get(username='one').delete()
        self.assertEqual(gifts.pay(), 0)

    def test_a_few_gifts_for_a_small_domain(self):
        for number in range(3):
            self.person(f'a{number}', f'a{number}@farm.example.co.uk')
        self.person('b', 'b@other.example.co.uk')
        self.person('c', 'c@example.org')
        self.assertEqual(gifts.pay(), 4)
        self.assertNotIn('b', self.paid())
        self.assertEqual(gifts.pay(), 0)
        ChainAction.objects.update(created_at=timezone.now() - gifts.DOMAIN_TIME)
        self.assertEqual(gifts.pay(), 1)
        self.assertEqual(self.paid(), {'b': 10})

    def test_an_end_to_the_gifts_of_a_day(self):
        self.change_pool(a_day=2)
        for number in range(3):
            self.person(f'p{number}')
        self.assertEqual(gifts.pay(), 2)
        self.assertEqual(gifts.pay(), 0)
        ChainAction.objects.update(created_at=timezone.now() - gifts.DAY)
        self.assertEqual(gifts.pay(), 1)

    def test_a_payment_that_never_happened_gives_the_place_back(self):
        anna = self.person('anna')
        gifts.pay()
        self.assertEqual(gifts.status_of(anna)['state'], 'sent')
        fail_action(ChainAction.objects.get(), 'refused')
        self.assertEqual(gifts.status_of(anna)['state'], 'line')
        self.assertEqual(gifts.pay(), 1)

    def test_a_gift_that_was_just_paid_is_not_paid_again(self):
        self.person('anna')
        chosen = gifts._next(5)
        gifts.pay()
        with patch('Welcome.gifts._next', return_value=chosen), self.assertRaisesMessage(PracticeError, 'being paid already'):
            gifts.pay()


class NetworkTests(WelcomeTestCase):
    def on_mainnet(self):
        set_site_network('mainnet')
        self.enterContext(using_network_mode('mainnet'))

    def test_mainnet_starts_off(self):
        self.on_mainnet()
        self.person('early')
        self.assertFalse(WelcomeGift.objects.filter(user__username='early').exists())
        pool = gifts.ready_pool()
        self.assertEqual((pool.is_on, pool.a_day), (False, 10))
        self.assertNotEqual(pool.vault, self.pool.vault)
        gifts.set_terms(True, '2.5', '5')
        self.person('late')
        self.assertEqual(gifts.pay(), 1)
        self.assertEqual(self.paid(), {'late': Decimal('2.5')})
        self.assertEqual(self.sent[-1].payer.change, pool.vault.address)

    def test_test_accounts_never_get_real_evr(self):
        self.person('anna')
        self.on_mainnet()
        gifts.ready_pool()
        gifts.set_terms(True, '10', '10')
        self.assertEqual(gifts.pay(), 0)
        with using_network_mode('testnet'):
            self.assertEqual(gifts.pay(), 0)
        set_site_network('testnet')
        with using_network_mode('testnet'):
            self.assertEqual(gifts.pay(), 1)

    def test_off_pays_nobody_and_keeps_the_line(self):
        self.person('anna')
        gifts.set_terms(False, '10', '10')
        self.person('ben')
        self.assertEqual(gifts.pay(), 0)
        gifts.set_terms(True, '10', '10')
        self.assertEqual(gifts.pay(), 1)
        self.assertEqual(self.paid(), {'anna': 10})

    def test_the_job(self):
        self.person('anna')
        with patch('Welcome.management.commands.pay_welcome_gifts.refresh_actions'):
            for network, text in (('mainnet', 'nobody is paid here'), ('testnet', '1 new accounts were paid. 0 are in line')):
                out = StringIO()
                call_command('pay_welcome_gifts', network=network, stdout=out)
                self.assertIn(text, out.getvalue())


class PageTests(WelcomeTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('welcome_pool')

    def sign_in(self, user):
        self.client.force_login(user)
        confirm_password_recently(self.client)

    def test_a_new_account_is_paid_while_signing_up(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('register'), {
                'username': 'anna', 'email': 'anna@gmail.com', 'password': 'long-pw-1', 'confirm_password': 'long-pw-1',
            })
        self.assertContains(self.client.get(reverse('home')), 'Get your 10 test EVR')
        with self.captureOnCommitCallbacks(execute=True), patch('Wallet.views.import_key_to_node'):
            self.client.post(reverse('portfolio'), {'wallet_name': 'Mine'})
        self.assertEqual(self.sent, [])
        self.assertContains(self.client.get(reverse('home')), 'Confirm your email address to get 10 test EVR')
        token = EmailVerification.objects.get(user__username='anna').verification_token
        with self.captureOnCommitCallbacks(execute=True):
            self.client.get(reverse('verify_email', args=[token]))
        self.assertEqual(self.paid(), {'anna': 10})
        self.assertContains(self.client.get(reverse('home')), '10 test EVR are on their way to you')

    def test_a_problem_with_the_pool_never_stops_a_request(self):
        user = self.person('anna', confirmed=False)
        self.enterContext(patch('Welcome.gifts.balance', side_effect=NodeUnavailable('off')))
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.get(reverse('verify_email', args=[user.email_verification.verification_token]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(gifts.status_of(User.objects.get(pk=user.pk))['state'], 'line')

    def test_admins_see_the_pool(self):
        self.person('anna')
        gifts.pay()
        self.sign_in(self.boss)
        response = self.client.get(self.url)
        for text in ('1,000 test EVR', 'value="10"', 'min="0.001"', self.pool.vault.address, 'anna', 'Take it back'):
            self.assertContains(response, text)
        self.enterContext(patch('Welcome.views.balance', side_effect=NodeUnavailable('The node is off.')))
        self.assertContains(self.client.get(self.url), 'The node is off.')

    def test_filling_pays_those_who_wait(self):
        self.person('anna')
        self.sign_in(self.boss)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.url, {'step': 'fill', 'amount': '50'})
        fill, gift = self.sent
        self.assertEqual([(move[1], to_amount(move[3])) for move in fill.moves], [(self.pool.vault.address, 50)])
        self.assertEqual(self.paid(), {'anna': 10})

    def test_only_full_admins_change_terms_or_take_it_back(self):
        staff = User.objects.create_user('staff', password='pw', is_staff=True)
        self.sign_in(staff)
        self.assertNotContains(self.client.get(self.url), 'Take it back')
        for step in ('terms', 'take_back', ''):
            self.assertEqual(self.client.post(self.url, {'step': step, 'amount': '99', 'a_day': '9'}).status_code, 403)
        self.sign_in(self.person('anna'))
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.assertEqual(self.client.post(self.url, {'step': 'fill', 'amount': '1'}).status_code, 302)
        self.assertEqual(self.sent, [])

    def test_terms_are_checked(self):
        self.sign_in(self.boss)
        for amount, a_day in (('0', '5'), ('nan', '5'), ('0.0001', '5'), ('10', '0'), ('10', '1.5'), ('10', '')):
            self.client.post(self.url, {'step': 'terms', 'amount': amount, 'a_day': a_day})
            self.pool.refresh_from_db()
            self.assertEqual((self.pool.is_on, self.pool.amount, self.pool.a_day), (True, 10, 100))
        self.client.post(self.url, {'step': 'terms', 'amount': '5', 'a_day': '7'})
        self.pool.refresh_from_db()
        self.assertEqual((self.pool.is_on, self.pool.amount, self.pool.a_day), (False, 5, 7))

    def test_a_password_is_needed(self):
        self.client.force_login(self.boss)
        self.assertContains(self.client.post(self.url, {'step': 'take_back'}), 'password')
        self.assertEqual(self.sent, [])

    def test_admins_are_told_when_people_wait(self):
        self.person('anna')
        self.held = Decimal(0)
        gifts.pay()
        self.client.force_login(self.boss)
        self.assertContains(self.client.get(reverse('home')), 'Fill the pool')


class RecoveryWordsTests(WelcomeTestCase):
    """The node is a list of payments: (txid, EVR to the person, the inputs)."""

    def setUp(self):
        super().setUp()
        self.anna = self.person('anna')
        self.address(self.anna, 'annas')
        self.payments = []
        self.enterContext(patch('Welcome.recovery_words.call', self.call))
        self.url = reverse('backup_wallet')

    def address(self, user, name, network='testnet'):
        WalletAddress.objects.create(
            wallet=user.user_wallet, network_mode=network, address=name, wif='key', account=0, index=WalletAddress.objects.count(),
        )

    def call(self, method, *args):
        if method == 'getaddressdeltas':
            self.assertEqual(args[0]['addresses'], ['annas'])
            return [{'txid': txid, 'satoshis': int(evr * 10**8), 'assetName': 'EVR'} for txid, evr, _vin in self.payments] + [
                {'txid': 'asset', 'satoshis': 10**10, 'assetName': 'APPLES'}]
        if args[0] == 'before':
            return {'vout': [{'scriptPubKey': {'addresses': ['stranger']}}, {'scriptPubKey': {'addresses': [self.pool.vault.address]}}]}
        return {'vin': next(vin for txid, _evr, vin in self.payments if txid == args[0])}

    def is_locked(self, user=None):
        return recovery_words.look(User.objects.get(pk=(user or self.anna).pk))[0]

    def test_the_gift_and_other_people_here_do_not_open_them(self):
        self.address(self.person('ben'), 'bens')
        self.payments = [
            ('gift', 10, [{'address': self.pool.vault.address}]), ('ben', 50, [{'address': 'bens'}]),
            ('mixed', 5, [{'address': 'stranger'}, {'address': 'bens'}]), ('hidden', 7, [{'txid': 'before', 'vout': 1}]),
            ('small', Decimal('0.99999999'), [{'address': 'stranger'}]),
        ]
        self.assertEqual(recovery_words.look(self.anna), (True, Decimal('0.99999999')))

    def test_one_evr_from_outside_opens_them_for_good(self):
        self.payments = [('a', Decimal('0.4'), [{'address': 'stranger'}]), ('b', Decimal('0.6'), [{'txid': 'before', 'vout': 0}])]
        self.assertFalse(self.is_locked())
        self.payments = []
        self.assertFalse(self.is_locked())

    def test_mined_evr_counts(self):
        self.payments = [('mined', 2, [{'coinbase': '00'}])]
        self.assertFalse(self.is_locked())

    def test_test_evr_does_not_open_a_wallet_with_real_evr(self):
        WelcomeGift.objects.filter(user=self.anna).update(network_mode='mainnet')
        self.payments = [('a', 5, [{'address': 'stranger'}])]
        with self.assertRaisesMessage(PracticeError, 'Mainnet'):
            self.is_locked()
        WalletAddress.objects.filter(address='annas').update(network_mode='mainnet')
        with using_network_mode('mainnet'):
            self.assertFalse(self.is_locked())

    def test_older_accounts_and_staff_are_not_locked(self):
        old = self.person('old')
        WelcomeGift.objects.filter(user=old).delete()
        self.assertFalse(self.is_locked(old))
        self.assertFalse(self.is_locked(self.boss))

    def test_the_page(self):
        self.client.force_login(self.anna)
        for send in (lambda: self.client.get(self.url), lambda: self.client.post(self.url, {'confirm_password': 'pw'})):
            page = send()
            self.assertContains(page, 'still locked', status_code=403)
            self.assertNotContains(page, 'abandon', status_code=403)
        with patch('Welcome.recovery_words.call', side_effect=NodeUnavailable('The node is off.')):
            self.assertContains(self.client.get(self.url), 'The node is off.', status_code=403)
        self.payments = [('a', 1, [{'address': 'stranger'}])]
        self.assertContains(self.client.get(self.url), 'confirm_password')
        self.assertContains(self.client.post(self.url, {'confirm_password': 'pw'}), 'abandon')


class SmallestWithdrawalTests(WelcomeTestCase):
    def test_nothing_under_ten_evr_is_sent(self):
        self.client.force_login(self.person('anna'))
        for name, stand_in in {
            '_get_user_asset_balances': ({}, None), '_sync_user_evr_balance': Decimal(50 * 10**8), '_get_wallet_profiles': [],
            '_get_or_create_main_wallet_profile': None, '_get_user_primary_address': 'annas', '_derive_user_wif_for_address': 'key',
        }.items():
            self.enterContext(patch(f'Wallet.views.{name}', return_value=stand_in))
        with patch('Wallet.views.create_and_send_evr_transaction', return_value={'txid': 'x'}) as send:
            for amount, text in (('9.99999999', 'The smallest amount you can send is 10 EVR.'), ('10', 'Successfully sent')):
                response = self.client.post(reverse('send_funds'), {
                    'currency': 'EVR', 'recipient_address': 'there', 'amount': amount, 'confirm_password': 'pw',
                }, follow=True)
                self.assertContains(response, text)
        self.assertEqual([call.kwargs['amount_evr'] for call in send.call_args_list], [10])
