"""Everything goes live together, and what is open on the other network is not lost."""
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from Lightning.models import LightningPurchase
from Poker.models import PokerSeat, PokerTable

from .networks import left_open, set_site_network, unfinished


class GoingLiveTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('boss', password='pw')
        self.player = User.objects.create_user('player', password='pw')

    def seat(self, network, status=PokerTable.STATUS_WAITING):
        table = PokerTable.objects.create(
            name=f'Table on {network}', host=self.player, network_mode=network, entry_evr=Decimal('0'), seat_count=2,
            status=status,
        )
        return PokerSeat.objects.create(table=table, player=self.player, position=0)

    def test_the_confirmation_names_everything_that_goes_live(self):
        self.seat('testnet')
        self.client.force_login(self.admin)
        page = self.client.post(reverse('change_network_mode'), {'network_mode': 'mainnet'})
        for part in ('Swaps and markets', 'Creating coins and items', 'Token pools, lending, savings and price reports',
                     'The dealer game and Hold', 'Quibloom', 'real bitcoin', 'Switch to real coins'):
            self.assertContains(page, part)
        self.assertContains(page, 'type="password"')
        self.assertContains(page, "1 Hold&#x27;em table")
        self.assertNotContains(page, 'they close')

    def test_every_part_opens_on_both_networks(self):
        self.client.force_login(self.player)
        for network in ('testnet', 'mainnet'):
            set_site_network(network)
            for name in ('testnet_home', 'dec_poker_lobby', 'lightning_sell', 'asset_creation_wizard', 'markets',
                         'available_swap_offers', 'home', 'portfolio'):
                with self.subTest(network=network, page=name), patch('Tome.rpc_client.requests.post', side_effect=OSError):
                    self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_open_things_on_the_other_network_can_be_finished(self):
        self.seat('testnet')
        self.seat('testnet', status=PokerTable.STATUS_FINISHED)
        LightningPurchase.objects.create(
            buyer=self.player, network_mode='testnet', asset_name='GOLD', quantity=1, sats=1, evr_bundle=0,
            offer_id='o', payment_hash='00', buyer_pubkey='', refund_pubkey='', timelock=1, lock_address='',
        )
        self.assertEqual(left_open('testnet'), [(1, "Hold'em table"), (1, 'bitcoin purchase')])
        self.assertEqual(left_open('mainnet'), [])
        self.assertEqual(unfinished(self.player, 'testnet'), [])
        self.assertEqual(len(unfinished(self.player, 'mainnet')), 2)
        self.client.force_login(self.player)
        self.assertNotContains(self.client.get(reverse('home')), 'Still open for you')
        set_site_network('mainnet')
        self.assertContains(self.client.get(reverse('home')), 'Still open for you on Testnet')
        table = PokerTable.objects.get(status=PokerTable.STATUS_WAITING)
        self.assertEqual(self.client.get(reverse('poker_table', args=[table.pk])).status_code, 200)
