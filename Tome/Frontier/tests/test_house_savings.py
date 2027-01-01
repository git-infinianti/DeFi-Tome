"""Fixed-rate savings and the savings page. The network is replaced by a small stand-in."""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from User.testing import confirm_password_recently
from Wallet.models import UserWallet, WalletAddress

from Frontier.house import savings
from Frontier.house.models import LendingMarket, SavingsBond, SavingsDesk
from Practice.actions import fail_action
from Practice.chain import NodeUnavailable, Party, PracticeError
from Practice.models import ChainAction, PracticeIssuer

UNITS = {'APPLES': 2, 'EVR': 8}


def _where(target):
    """The full name of what a test replaces: the Counting House, or the transactions that every game shares."""
    module = target.partition('.')[0]
    return f'Frontier.house.{target}' if module in ('savings', 'savings_views', 'lending', 'pools', 'prices') else f'Practice.{target}'


class SavingsTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('anna', password='pw')
        self.staff = User.objects.create_user('staff', password='pw', is_staff=True)
        self.site = UserWallet.objects.create(user=User.objects.create_user('site'), name='site', entropy='00' * 16)
        self.issuer = PracticeIssuer.objects.create(root_name='PRACTICE', treasury=self.address('treasury'))
        self.vault = self.address('vault')
        self.desk = SavingsDesk.objects.create(
            coin='APPLES', vault=self.vault, rates=dict(savings.DEFAULT_RATES), opened_by=self.staff,
        )
        self.funds = Decimal('100')
        self.sent = []
        for target, stand_in in {
            'savings.desk_funds': lambda desk: self.funds,
            'savings.coin_units': UNITS.get,
            'chain.coin_units': UNITS.get,
            'savings.user_party': lambda user: Party(keys={user.username: 'key'}, change=user.username),
            'savings.new_name': lambda issuer, pattern: 'PRACTICE' + pattern.format(f'{SavingsBond.objects.count():08X}'),
            'savings.publish_metadata': self.publish,
            'savings.perform': self.perform,
            'savings.confirmations': lambda txid: None,
            'savings._resolve_burn_address': lambda key: 'burn',
            'savings.user_addresses': lambda user: [user.username],
        }.items():
            patcher = patch(_where(target), stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def address(self, name):
        return WalletAddress.objects.create(
            wallet=self.site, network_mode='testnet', address=name, wif='key',
            account=0, index=WalletAddress.objects.count(), is_change=False,
        )

    def publish(self, asset, **metadata):
        self.metadata = metadata
        return 'cid'

    def perform(self, user, kind, summary, build, *, details=None, record=None):
        action = ChainAction.objects.create(
            user=user, kind=kind, summary=summary, txid=f'{ChainAction.objects.count():064x}',
            status=ChainAction.STATUS_CONFIRMED,
        )
        if record:
            record(action)
        self.sent.append(build)
        return action

    def moves(self):
        """What the last transaction moved, without the owner token."""
        return [
            (sender.change, to, coin, savings.to_amount(sats))
            for sender, to, coin, sats, *_rest in self.sent[-1].moves if not coin.endswith('!')
        ]

    def bond(self, **changes):
        action = self.perform(self.user, 'savings_buy', '', None)
        return SavingsBond.objects.create(**{
            'desk': self.desk, 'buyer': self.user, 'certificate_asset': f'PRACTICE#BOND-{action.pk}',
            'principal': Decimal('1000'), 'interest': Decimal('3.69'), 'rate': Decimal('4.5'), 'term_days': 30,
            'matures_at': timezone.now() - timedelta(hours=1), 'open_action': action, **changes,
        })

    def undo(self, action):
        ChainAction.objects.filter(pk=action.pk).update(status=ChainAction.STATUS_SENT)
        fail_action(action, 'refused')

    def refuses(self, text, function, *args, **kwargs):
        with self.assertRaisesMessage(PracticeError, text):
            function(*args, **kwargs)


class DeskTests(SavingsTestCase):
    def test_rates_are_checked(self):
        for bad, message in (('', 'must be a number'), ('nan', 'more than 0'), ('0', 'more than 0'),
                             ('100.01', 'at most 100'), ('4.555', '2 decimal places')):
            self.refuses(message, savings.read_rates, {**savings.DEFAULT_RATES, '30': bad})
        self.assertEqual(savings.read_rates(savings.DEFAULT_RATES), savings.DEFAULT_RATES)

    def test_one_desk_for_each_coin(self):
        with patch('Frontier.house.savings.normalize_coin', side_effect=str), \
                patch('Frontier.house.savings.new_vault', return_value=self.address('second')):
            self.refuses('already a savings desk', savings.open_desk, self.staff, 'APPLES', savings.DEFAULT_RATES)
            desk = savings.open_desk(self.staff, 'EVR', savings.DEFAULT_RATES)
        self.assertEqual(desk.vault.address, 'second')
        self.assertEqual(self.sent, [])

    def test_a_payout_counts_until_the_network_has_it(self):
        self.bond()
        action = self.perform(self.user, 'savings_redeem', '', None)
        ChainAction.objects.filter(pk=action.pk).update(status=ChainAction.STATUS_SENT)
        self.bond(status=SavingsBond.STATUS_REDEEMED, close_action=action)
        self.bond(status=SavingsBond.STATUS_FAILED)
        self.assertEqual(savings.promised(self.desk), Decimal('2007.38'))
        with patch('Frontier.house.savings.confirmations', return_value=0):
            self.assertEqual(savings.promised(self.desk), Decimal('1003.69'))

    def test_interest_left_is_never_negative(self):
        self.assertEqual(savings.desk_state(self.desk).interest_left, 100)
        self.bond()
        self.assertEqual(savings.desk_state(self.desk).interest_left, 0)


class BuyTests(SavingsTestCase):
    def test_interest_is_rounded_down(self):
        # 3.698..., 256.4..., and an amount with every digit used.
        self.assertEqual(savings.interest_for(Decimal(1000), Decimal('4.5'), 30, 'APPLES'), Decimal('3.69'))
        self.assertEqual(savings.interest_for(Decimal(20000), Decimal('5.2'), 90, 'APPLES'), Decimal('256.43'))
        self.assertEqual(
            savings.interest_for(Decimal('20999999999.99999999'), Decimal('99.99'), 365, 'EVR'),
            Decimal('20997899999.99999999'),
        )

    def test_buying_moves_everything_in_one_transaction(self):
        savings.buy_bond(self.user, self.desk, '1000', '30', min_rate=Decimal('4.5'))
        bond = SavingsBond.objects.get()
        self.assertEqual((bond.principal, bond.interest, bond.term_days), (1000, Decimal('3.69'), 30))
        self.assertEqual(self.moves(), [
            ('anna', 'vault', 'APPLES', 1000),
            # The whole fund goes back to itself, so a second promise on it conflicts.
            ('vault', 'vault', 'APPLES', 100),
        ])
        self.assertTrue(self.sent[-1].moves[1][0].spend_all)
        issue = self.sent[-1].issue
        self.assertEqual((issue['kind'], issue['name'], issue['to']), ('unique', bond.certificate_asset, 'anna'))
        terms = self.metadata['terms']
        self.assertEqual((terms['principal'], terms['interest'], terms['payout']), ('1000', '3.69', '1003.69'))
        self.assertEqual(terms['maturity'], bond.matures_at.isoformat())

    def test_interest_must_already_be_there(self):
        self.funds = Decimal('3.69')
        savings.quote_bond(self.desk, '1000', '30')
        self.funds = Decimal('3.68')
        self.refuses('interest fund is too small', savings.buy_bond, self.user, self.desk, '1000', '30')
        self.assertFalse(SavingsBond.objects.exists())

    def test_what_is_promised_to_others_is_not_available(self):
        self.bond()
        self.funds = Decimal('1007.37')
        self.refuses('interest fund is too small', savings.buy_bond, self.user, self.desk, '1000', '30')
        self.funds = Decimal('1007.38')
        savings.buy_bond(self.user, self.desk, '1000', '30')

    def test_someone_else_buying_first_is_noticed(self):
        self.funds = Decimal('4')
        with patch('Frontier.house.savings.publish_metadata', side_effect=lambda *args, **kwargs: self.bond() and 'cid'):
            self.refuses('just ahead of you', savings.buy_bond, self.user, self.desk, '1000', '30')
        self.assertEqual(SavingsBond.objects.count(), 1)

    def test_refusals(self):
        buy = savings.buy_bond
        self.refuses('too little', buy, self.user, self.desk, '2', '30')
        self.refuses('at most 2 decimal', buy, self.user, self.desk, '1000.001', '30')
        self.refuses('lengths of time', buy, self.user, self.desk, '1000', '31')
        self.refuses('dropped to 4.5%', buy, self.user, self.desk, '1000', '30', min_rate=Decimal('4.6'))
        savings.change_desk(self.desk, savings.DEFAULT_RATES, is_open=False)
        self.refuses('not on sale', buy, self.user, self.desk, '1000', '30')
        self.assertEqual(self.sent, [])

    def test_undo(self):
        self.undo(savings.buy_bond(self.user, self.desk, '1000', '30'))
        self.assertEqual(SavingsBond.objects.get().status, SavingsBond.STATUS_FAILED)
        self.assertEqual(savings.promised(self.desk), 0)


class RedeemTests(SavingsTestCase):
    def redeem(self, bond, user=None, held=True):
        with patch('Frontier.house.savings.holds', return_value=held):
            return savings.redeem_bond(user or self.user, bond)

    def test_the_holder_is_paid_and_gives_up_the_certificate(self):
        bond = self.bond()
        action = self.redeem(bond, self.staff)
        self.assertEqual(self.moves(), [
            ('staff', 'burn', bond.certificate_asset, 1), ('vault', 'staff', 'APPLES', Decimal('1003.69')),
        ])
        bond.refresh_from_db()
        self.assertEqual((bond.status, bond.close_action), (SavingsBond.STATUS_REDEEMED, action))
        self.refuses('already been paid out', self.redeem, bond)

    def test_two_requests_at_once_pay_once(self):
        bond = self.bond()
        stale = SavingsBond.objects.get(pk=bond.pk)
        self.redeem(bond)
        self.refuses('already been paid out', self.redeem, stale)

    def test_refusals(self):
        self.refuses('pays out from', self.redeem, self.bond(matures_at=timezone.now() + timedelta(seconds=30)))
        self.refuses('not in your wallet', self.redeem, self.bond(), held=False)
        self.refuses('never issued', self.redeem, self.bond(status=SavingsBond.STATUS_FAILED))
        self.assertEqual([build for build in self.sent if build], [])

    def test_undo(self):
        bond = self.bond()
        self.undo(self.redeem(bond))
        bond.refresh_from_db()
        self.assertEqual((bond.status, bond.close_action), (SavingsBond.STATUS_ACTIVE, None))


class PageTests(SavingsTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        confirm_password_recently(self.client)
        self.market = LendingMarket(pk=7, coin='EVR', receipt_asset='PRACTICE/LEND_1', vault=self.vault)
        self.state = SimpleNamespace(
            market=self.market, is_ready=True, cash=Decimal(50), use_percent=Decimal(40), savings_rate=Decimal('1.6'),
            user_receipts=Decimal(9), user_value=Decimal('10.25'),
        )
        self.held = {}
        for target, stand_in in {
            'savings_views.call': lambda method: 1,
            'savings.call': lambda method, address: self.held.get(address),
            'lending.list_markets': lambda user=None: [self.state],
        }.items():
            patcher = patch(_where(target), stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def post(self, name, data, args=()):
        response = self.client.post(reverse(name, args=args), data)
        return response, [str(message) for message in get_messages(response.wsgi_request)]

    def test_both_kinds_are_shown(self):
        due, waiting, other = self.bond(), self.bond(matures_at=timezone.now() + timedelta(days=2, hours=1)), self.bond()
        self.held['anna'] = {due.certificate_asset: 1, waiting.certificate_asset: 1, 'APPLES': 5}
        self.funds = Decimal('4000')
        response = self.client.get(reverse('rates_marketplace'))
        self.assertContains(response, 'Get 1,003.69 APPLES')
        self.assertContains(response, '3 days left')
        self.assertNotContains(response, other.certificate_asset)
        self.assertContains(response, '988.93 APPLES')
        self.assertContains(response, '10.25 <span')
        self.assertContains(response, 'what borrowers pay')

    def test_one_part_that_cannot_be_read(self):
        with patch('Frontier.house.savings.desk_funds', side_effect=PracticeError('No answer about the desk.')), \
                patch('Frontier.house.lending.list_markets', side_effect=PracticeError('No answer about lending.')):
            response = self.client.get(reverse('rates_marketplace'))
        self.assertContains(response, 'No answer about the desk.')
        self.assertContains(response, 'No answer about lending.')
        self.assertContains(response, '4.5% a year')

    def test_node_off(self):
        with patch('Frontier.house.savings_views.call', side_effect=NodeUnavailable('The node is off.')):
            response = self.client.get(reverse('rates_marketplace'))
        self.assertContains(response, 'The node is off.')
        self.assertContains(response, 'What is the difference?')

    def test_preview_sends_nothing(self):
        form = {'desk': self.desk.pk, 'amount': '1000', 'term_days': '30'}
        response, _shown = self.post('purchase_fixed_bond', {**form, 'step': 'preview'})
        self.assertContains(response, '1,003.69 APPLES')
        self.assertContains(response, 'name="min_rate" value="4.5"')
        self.assertFalse(SavingsBond.objects.exists())
        _response, shown = self.post('purchase_fixed_bond', {**form, 'step': 'confirm', 'min_rate': 'x'})
        self.assertEqual(shown, ['Check the numbers first, then confirm.'])
        response, shown = self.post('purchase_fixed_bond', {**form, 'step': 'confirm', 'min_rate': '4.5'})
        self.assertRedirects(response, reverse('rates_marketplace'), fetch_redirect_response=False)
        self.assertTrue(SavingsBond.objects.exists())

    def test_a_refused_preview_keeps_what_was_typed(self):
        response, _shown = self.post(
            'purchase_fixed_bond', {'desk': self.desk.pk, 'amount': '0.75', 'term_days': '90', 'step': 'preview'},
        )
        self.assertContains(response, 'too little')
        self.assertContains(response, 'value="0.75"')
        self.assertContains(response, '<option value="90" selected>')

    def test_sending_asks_for_the_password(self):
        self.client.force_login(self.staff)
        for name, args in (
            ('purchase_fixed_bond', ()), ('fund_savings_desk', ()), ('open_variable_savings', ()),
            ('redeem_bond', (1,)), ('withdraw_variable_savings', (1,)),
        ):
            response, _shown = self.post(name, {'desk': self.desk.pk, 'step': 'confirm'}, args)
            self.assertContains(response, 'confirm_password')
        self.assertEqual(self.sent, [])

    def test_opening_a_form_address_goes_to_the_page(self):
        for name, args in (('purchase_fixed_bond', ()), ('redeem_bond', (1,)), ('fund_savings_desk', ())):
            self.assertRedirects(
                self.client.get(reverse(name, args=args)), reverse('rates_marketplace'), fetch_redirect_response=False,
            )

    def test_unknown_desk(self):
        for number in ('', 'x', '999'):
            response, _shown = self.post('fund_savings_desk', {'desk': number, 'amount': '1', 'step': 'confirm'})
            self.assertEqual(response.status_code, 404)

    def test_funding_is_a_plain_gift(self):
        self.post('fund_savings_desk', {'desk': self.desk.pk, 'amount': '12.5', 'step': 'confirm'})
        self.assertEqual(self.moves(), [('anna', 'vault', 'APPLES', Decimal('12.5'))])

    def test_changing_rate_goes_through_lending(self):
        action = self.perform(self.user, 'lend', '', None)
        LendingMarket.objects.create(
            pk=7, coin='EVR', receipt_asset='PRACTICE/LEND_1', vault=self.vault, opened_by=self.staff, open_action=action,
        )
        with patch('Frontier.house.lending.quote_deposit', return_value=(self.state, Decimal(10), Decimal(8))):
            response, _shown = self.post('open_variable_savings', {'market': 7, 'amount': '10', 'step': 'preview'})
        self.assertContains(response, 'name="min_receipts" value="7.99200000"')
        with patch('Frontier.house.lending.deposit', return_value=action) as deposit:
            self.post('open_variable_savings', {
                'market': 7, 'amount': '10', 'min_receipts': '7.992', 'step': 'confirm',
            })
        self.assertEqual(deposit.call_args.kwargs, {'min_receipts': Decimal('7.992')})
        with patch('Frontier.house.lending.withdraw', return_value=action) as withdraw:
            self.post('withdraw_variable_savings', {'everything': '1', 'step': 'confirm'}, args=[7])
            self.post('withdraw_variable_savings', {'amount': '3', 'step': 'confirm'}, args=[7])
        self.assertEqual([call.kwargs['everything'] for call in withdraw.call_args_list], [True, False])
        self.assertEqual(withdraw.call_args.args[2], '3')

    def test_only_staff_manage_desks(self):
        url = reverse('open_savings_desk')
        form = {'desk': self.desk.pk, **{f'rate_{days}': '1.25' for days in savings.DEFAULT_RATES}}
        self.assertEqual(self.client.post(url, form).status_code, 302)
        self.desk.refresh_from_db()
        self.assertEqual(self.desk.rates['30'], '4.5')
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(url), 'Still to pay out')
        self.client.post(url, form)
        self.desk.refresh_from_db()
        self.assertEqual((self.desk.rates['30'], self.desk.is_open), ('1.25', False))
