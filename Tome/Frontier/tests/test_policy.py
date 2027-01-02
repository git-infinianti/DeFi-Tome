from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse

from Chain import ledger
from Chain.ledger_testing import fake_storage
from Chain.chain import ChainError, EVR, Party, to_sats
from Chain.models import ChainAction, LedgerEntry
from Frontier import bonds, certificates, granary, open as opening, options, policy
from Frontier.models import COIN, Deed, Granary, Land, Shipment
from Frontier.testing import TownCase
from Frontier.turn import take_turn
from Quibery import bank
from .network import NetworkCase

D = Decimal


class LocalPolicyTests(TownCase):
    CHOSEN = {'follows_reference': False, 'local_policy': True}

    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser('policy-admin', password='x')
        self.enterContext(fake_storage())

    def test_new_setup_is_independent_even_if_shared_rate_requested(self):
        new = options.read({'follows_reference': 'on', 'local_policy': False, 'bond_base_rate': '6'})
        self.assertFalse(new['follows_reference'])
        self.assertTrue(new['local_policy'])
        self.assertEqual(granary.rates_of(new, D(99)), [D(4), D(14), D(62)])

    def test_one_town_policy_change_does_not_affect_others(self):
        other = self.open_land(bond_base_rate='7')
        self.assertFalse(Granary.objects.get(land=self.land).reference)
        bank.set_rate('8', self.admin, 'Shared rate changes', network='testnet')
        self.assertFalse(bank.town_catch_up(self.land))
        opening.change_rules(self.land, {'bond_base_rate': '5.5'}, reason='Local policy')
        with take_turn(self.land) as turn:
            self.assertEqual(granary.Books(turn).rates, [D('3.5'), D('13.5'), D('61.5')])
            self.assertEqual(certificates.rate_for(turn, 365), D('9'))
            self.assertEqual(bonds.reference(turn), 550)
        with take_turn(other) as turn:
            self.assertEqual(granary.Books(turn).rates, [D(5), D(15), D(63)])
            self.assertEqual(certificates.rate_for(turn, 365), D('10.5'))
        with self.assertRaisesMessage(ChainError, 'cannot return'):
            opening.change_rules(self.land, {'follows_reference': True, 'local_policy': False})
        self.assertTrue(LedgerEntry.objects.filter(coin=self.land.wares[COIN].asset, kind=ledger.RULE).exists())

    def test_fixed_certificate_terms_do_not_change(self):
        resident = self.player(coin=1000)
        self.do(resident, 'fix_savings', days=365, amount=100)
        opening.change_rules(self.land, {'bond_base_rate': '8'}, reason='Local policy')
        self.assertEqual(self.see(resident)['certificates']['mine'][0]['interest'], '7.5')
        self.assertEqual(self.see()['certificates']['terms'][-1]['rate'], '11.5')


class DetachTests(TownCase):
    CHOSEN = {'follows_reference': True, 'local_policy': False}

    def test_detach_preserves_current_effective_rates(self):
        admin = get_user_model().objects.create_superuser('detach-admin', password='x')
        with fake_storage():
            bank.set_rate('6', admin, 'Shared rate before transition', network='testnet')
            self.land.refresh_from_db()
            with take_turn(self.land) as turn:
                before = granary.Books(turn).rates
                fixed = certificates.rate_for(turn, 365)
            opening.detach_rate(self.land)
            self.assertTrue(self.land.rules['local_policy'])
            self.assertFalse(self.land.rules['follows_reference'])
            self.assertEqual(self.land.rules['bond_base_rate'], D(6))
            bank.set_rate('8', admin, 'Shared rate no longer affects the town', network='testnet')
        with take_turn(self.land) as turn:
            self.assertEqual(granary.Books(turn).rates, before)
            self.assertEqual(certificates.rate_for(turn, 365), fixed)
            self.assertEqual(bonds.reference(turn), 600)
        self.assertFalse(bank.town_catch_up(self.land))
        self.assertEqual(Deed.objects.filter(land=self.land, body__contains='"what":"quibery_rate"').count(), 1)


class IssuanceTests(NetworkCase):
    def setUp(self):
        super().setUp()
        self.land = self.open_town(mint_cap='1000125')
        self.coin = self.land.wares[COIN].asset
        cache.clear()
        self.addCleanup(cache.clear)
        self.ledger['staff', EVR] = to_sats(1000)
        self.ledger['staff', f'{self.coin}!'] = to_sats(1)
        self.enterContext(patch.object(policy, 'user_party', lambda user: Party({user.username: 'key'}, user.username)))
        self.enterContext(patch('Exchange.founding._owner', lambda payer, coin: payer))
        self.enterContext(patch.object(policy, 'fetch_metadata_json', lambda cid: {'name': 'Town', 'practice': {'company': {'name': 'Company'}}}))
        self.enterContext(patch.object(policy, 'store_asset_metadata', self.publish))
        self.enterContext(fake_storage())

    def test_positive_mint_to_chest_only_after_confirmation(self):
        before = self.in_town(self.land, 'chest')
        action = policy.mint(self.land, self.staff, '100', self.coin, 'Fund town operations')
        self.assertEqual(action.kind, 'frontier_mint')
        self.assertEqual(self.in_town(self.land, 'chest'), before)
        self.assertEqual(self.held('staff', self.coin), 0)
        self.assertTrue(Shipment.objects.filter(action=action, settled_at=None).exists())
        self.confirm()
        self.assertEqual(self.in_town(self.land, 'chest'), before + 100)
        self.check_books(self.land)
        self.confirm()
        self.assertEqual(self.in_town(self.land, 'chest'), before + 100)
        entry = LedgerEntry.objects.get(action=action, kind=ledger.MINT)
        self.assertEqual(entry.amount, D(100))
        self.assertEqual(self.metadata[-1]['practice']['company'], {'name': 'Company'})

    def test_cap_disable_wrong_confirmation_and_pending(self):
        with self.assertRaisesMessage(ChainError, 'ceiling'):
            policy.mint(self.land, self.staff, '126', self.coin, 'Too much')
        with self.assertRaisesMessage(ChainError, 'Type'):
            policy.mint(self.land, self.staff, '10', 'WRONG', 'wrong')
        with self.assertRaisesMessage(ChainError, 'Say why'):
            policy.mint(self.land, self.staff, '10', self.coin, '')
        policy.mint(self.land, self.staff, '20', self.coin, 'Fund')
        with self.assertRaisesMessage(ChainError, 'waiting'):
            policy.mint(self.land, self.staff, '10', self.coin, 'Duplicate')
        self.confirm()
        opening.change_rules(self.land, {'mint_enabled': False}, reason='Pause supply growth')
        with self.assertRaisesMessage(ChainError, 'disabled'):
            policy.mint(self.land, self.staff, '1', self.coin, 'Not allowed')

    def test_company_and_garden_cannot_bypass_town_policy(self):
        from Exchange.companies import why_not_more
        from Quibloom.coin import _why_not_more
        from types import SimpleNamespace
        self.assertIn('town currency', why_not_more(self.staff, SimpleNamespace(coin=self.coin, network_mode='testnet'), D(1)))
        self.assertIn('town currency', _why_not_more(SimpleNamespace(coin=self.coin, network_mode='testnet'), self.staff, D(1), True))

    def test_public_dashboard_does_not_invent_circulating_supply(self):
        with patch.object(policy, 'coin_data', return_value={'amount': 1_000_000}), \
                patch.object(policy, 'call', return_value={self.coin: 123}), \
                patch.object(policy, '_resolve_burn_address', return_value='burn'):
            data = policy.summary(self.land)
        self.assertEqual(data['supply'], 1_000_000)
        self.assertEqual(data['chain_burned'], 123)
        self.assertEqual(data['circulating'], 999877)
        self.assertGreater(data['chest'], 0)
        page = self.client.get(reverse('frontier_how', args=[self.land.pk]))
        self.assertContains(page, 'Monetary policy and reserves')
        self.assertContains(page, 'Internally retired (not a chain burn)')
        cache.clear()
        with patch.object(policy, 'coin_data', side_effect=ChainError('offline')):
            self.assertIsNone(policy.summary(self.land)['circulating'])
