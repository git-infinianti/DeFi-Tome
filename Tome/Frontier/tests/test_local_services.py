from decimal import Decimal
from unittest.mock import patch

from Chain.actions import fail_action
from Chain.chain import ChainError
from Chain.ledger_testing import fake_storage
from Chain.models import ChainAction, LedgerEntry
from Frontier import burning, daycare, options, upkeep, wharf
from Frontier.models import Pantry, Wear
from Frontier.testing import SATS
from Frontier.tests.test_upkeep import UpkeepCase
from Frontier.tests.test_daycare import DaycareCase, A_DAY
from Frontier.turn import TownError, read_sats, take_turn, totals


class LocalServiceTests(UpkeepCase):
    CHOSEN = {'food_service_percent': 5, 'repair_service_percent': 5, 'fee_burn_percent': 30}

    def test_food_and_repairs_use_local_coin_with_most_returning_to_chest(self):
        ann = self.rich(cart=1)
        quib = self.quib(ann)
        before = self.has(ann)
        chest, locked = self.has('chest'), self.has(burning.BURNED)
        quote = self.upkeep(ann)['food']['coin_ahead'][3]
        fee = read_sats(quote)
        self.assertGreater(fee, 0)
        result = self.do(ann, 'feed', residents='all', days=3, max_coin_fee=quote)['result']
        self.assertEqual(result['coin_fee'], quote)
        self.assertEqual((self.has(ann), self.has('chest'), self.has(burning.BURNED)),
                         (before-fee, chest + fee - fee*30//100, locked + fee*30//100))
        self.trip(ann, quib, 'timber', 4)
        prices = self.upkeep(ann)['wear']['all']['price']
        fee = read_sats(prices['coin'])
        before = self.has(ann)
        result = self.do(ann, 'repair', what='all', max_coin_fee=prices['coin'])['result']
        self.assertEqual(result['coin_fee'], prices['coin'])
        self.assertEqual(self.has(ann), before - fee)
        self.assertFalse(Wear.objects.filter(settler=ann).exists())

    def test_lacking_coin_or_stale_quote_changes_no_goods_or_pantry(self):
        ann = self.player(berry=10000)
        self.quib(ann)
        before = self.has(ann, 'berry')
        with self.assertRaises(TownError):
            self.do(ann, 'feed', residents='all', days=3)
        self.assertEqual(self.has(ann, 'berry'), before)
        self.assertFalse(Pantry.objects.exists())
        bob = self.player(coin=100, berry=10000)
        self.quib(bob)
        with self.assertRaises(TownError):
            self.do(bob, 'feed', residents='all', days=3, max_coin_fee='0.00000001')
        self.assertEqual(self.has(bob), 100*SATS)

    def test_fees_scale_with_town_prices_not_a_single_global_number(self):
        from fractions import Fraction
        with take_turn(self.land) as turn:
            good = 'berry'
            before = upkeep._service_fee(turn, {good: 10_000*SATS}, 'food_service_percent')
        with take_turn(self.land) as turn, patch('Frontier.market.slow_price', return_value=Fraction('0.2')):
            after = upkeep._service_fee(turn, {good: 10_000*SATS}, 'food_service_percent')
        self.assertGreater(after, before)

    def test_new_defaults_and_old_missing_options(self):
        defaults = options.read({})
        self.assertEqual(defaults['food_service_percent'], Decimal(5))
        self.assertEqual(defaults['repair_service_percent'], Decimal(5))
        self.assertEqual(defaults['daycare_coin_service'], Decimal('0.1'))
        self.assertEqual(options.from_json({})['food_service_percent'], 0)


class DaycareServiceTests(DaycareCase):
    CHOSEN = {'helper_power': 0, 'daycare_coin_service': '0.1'}

    def test_local_fee_keeps_original_evr_escrow_and_refund(self):
        ann = self.player(coin=2, evr=1)
        young = self.young(ann)
        quote = self.see(ann)['daycare']['coin_service']
        paid = read_sats(quote)
        self.do(ann, 'daycare_pay', resident=young.pk, days=3, max_coin_fee=quote)
        self.assertEqual(self.has(ann), 2*SATS - paid)
        self.assertEqual(self.has(ann, 'evr'), SATS - 3*A_DAY)
        self.do(ann, 'daycare_home', resident=young.pk)
        self.assertEqual(self.has(ann, 'evr'), SATS)
        self.assertEqual(self.has(ann), 2*SATS - paid)


class RetiredBurnTests(UpkeepCase):
    CHOSEN = {'fee_burn_percent': 30}

    def setUp(self):
        super().setUp()
        self.enterContext(fake_storage([]))
        self.user = self.land.created_by
        ann = self.player(coin=150)
        self.do(ann, 'guild_found', name='Moon Owls', crest=0)
        self.enterContext(patch('Frontier.open.require_ready', return_value=self.land))
        self.enterContext(patch('Frontier.burning.parse_amount', side_effect=lambda value, asset: Decimal(value)))
        self.enterContext(patch('Frontier.wharf._payer', return_value=object()))
        self.enterContext(patch('Frontier.wharf._pot', return_value=object()))
        self.enterContext(patch('Frontier.burning._resolve_burn_address', return_value='burn-address'))
        self.available = self.enterContext(patch('Frontier.burning.balance', side_effect=lambda *_: Decimal(totals(self.land)['coin']) / SATS))
        self.build = self.enterContext(patch('Frontier.burning.AtomicTransaction'))
        self.perform = self.enterContext(patch('Frontier.burning.perform', side_effect=self.send))

    def send(self, user, kind, summary, build, record, details):
        action = ChainAction.objects.create(user=user, network_mode=self.land.network_mode, kind=kind, summary=summary,
                                            txid='a'*64, details=details, status=ChainAction.STATUS_SENT)
        record(action)
        return action

    def test_explicit_burn_reserves_only_retired_records_proof_and_refusal_restores(self):
        chest = self.has('chest')
        asset = self.land.wares['coin'].asset
        for amount, typed in [('31', asset), ('1', 'wrong')]:
            with self.assertRaises(ChainError):
                burning.settle_retired(self.land, self.user, amount, typed)
        action = burning.settle_retired(self.land, self.user, '10', asset)
        self.assertEqual(self.has(burning.BURNED), 20*SATS)
        self.assertEqual(self.has('chest'), chest)
        entry = LedgerEntry.objects.get(action=action)
        self.assertEqual(entry.amount, Decimal(10))
        self.assertTrue(entry.cid)
        self.assertEqual(self.build.return_value.move.call_args.args[1:], ('burn-address', asset, Decimal(10)))
        self.assertEqual(self.build.return_value.move.call_args.kwargs['message'], entry.cid)
        self.assertEqual(burning.summary(self.land)['pending'], 10)
        with self.assertRaises(ChainError):
            burning.settle_retired(self.land, self.user, '1', asset)
        fail_action(action, 'refused')
        self.assertEqual(self.has(burning.BURNED), 30*SATS)
        self.assertEqual(burning.summary(self.land)['pending'], 0)

    def test_confirmation_is_separate_and_underfunded_pot_refused(self):
        asset = self.land.wares['coin'].asset
        self.available.side_effect = None
        self.available.return_value = Decimal(0)
        with self.assertRaises(ChainError):
            burning.settle_retired(self.land, self.user, '1', asset)
        self.perform.assert_not_called()
        self.available.side_effect = lambda *_: Decimal(totals(self.land)['coin']) / SATS
        action = burning.settle_retired(self.land, self.user, '10', asset)
        ChainAction.objects.filter(pk=action.pk).update(status=ChainAction.STATUS_CONFIRMED)
        self.assertEqual(burning.summary(self.land)['confirmed'], 10)
        self.assertEqual(burning.summary(self.land)['pending'], 0)
        self.assertEqual(self.has(burning.BURNED), 20*SATS)

    def test_guarded_pot_is_refused(self):
        self.land.pot_script = 'guarded'
        with self.assertRaisesMessage(ChainError, 'guarded'):
            burning.settle_retired(self.land, self.user, '1', self.land.wares['coin'].asset)
        self.perform.assert_not_called()
        self.land.pot_script = ''

    def test_page_requires_a_new_password_and_exact_burn_amount(self):
        from django.urls import reverse
        self.user.is_staff = True
        self.user.save(update_fields=['is_staff'])
        self.client.force_login(self.user)
        url = reverse('frontier_retire_burn', args=[self.land.pk])
        page = self.client.get(url)
        self.assertContains(page, 'Internally retired and still in the town pot')
        self.assertContains(page, 'Confirmed on-chain burns of retired coins')
        asset = self.land.wares['coin'].asset
        data = {'amount': '10', 'typed_coin': asset}
        self.client.post(url, data)
        self.perform.assert_not_called()
        self.client.post(url, {**data, 'confirm_password': 'x'})
        self.perform.assert_called_once()
        self.assertEqual(self.has(burning.BURNED), 20*SATS)
