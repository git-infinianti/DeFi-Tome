"""What copies of the site tell each other about their arcade games, and what is believed."""
import json
import time
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from DeFi import shared_swaps
from DeFi.models import SiteIdentity
from Lightning import nostr
from Lucky.models import House
from Lucky.tests_bank import MachineCase
from Poker.models import PokerTable
from Settings.networks import set_site_network
from Tome.rpc_client import using_network_mode

from . import shared_games
from .models import SharedGame

GAMES = [['quibloom', 3, 'Moss Garden', 'SPARK', 'Spark'], ['holdem', 4, 'Friday', 'SPARK', 'Spark']]


class FakeNode:
    is_away = False

    def getassetdata(self, name):
        if self.is_away:
            raise ConnectionError('away')
        return {'name': name} if name == 'SPARK' else None


@override_settings(EVRLIGHT_RELAYS=['wss://relay.invalid'], PUBLIC_SITE_URL='')
class SharedGameTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.node, self.key = FakeNode(), nostr.new_key()
        self.enterContext(patch.object(shared_swaps, 'RPC', self.node))
        self.ann = User.objects.create_user('ann')

    def note(self, key=None, age=5, **changes):
        content = {'v': 1, 'network': 'testnet', 'url': '', 'games': GAMES, **changes}
        return nostr.make_event(
            key or self.key, shared_swaps.KIND_SWAP, json.dumps(content), [['t', shared_games.TOPIC]], time.time() - age,
        )

    def shown(self):
        return [one.title for one in shared_games.open_elsewhere()]

    def test_games_elsewhere_are_in_the_arcade(self):
        shared_games.remember([self.note(), self.note(nostr.new_key(), url='https://there.example', games=[
            ['quibloom', 1, '<b>Fern</b>', 'SPARK', 'Spark'],
        ])])
        self.client.force_login(self.ann)
        page = self.client.get(reverse('dec_poker_lobby'))
        self.assertContains(page, 'Games on other sites')
        self.assertContains(page, 'Moss Garden')
        self.assertContains(page, 'That site has no public address', count=2)
        self.assertContains(page, 'href="https://there.example/arcade/"', count=1)
        self.assertContains(page, '&lt;b&gt;Fern&lt;/b&gt;')

    def test_the_newest_note_replaces_the_others(self):
        newer = self.note(age=1, games=GAMES[:1])
        shared_games.remember([newer, self.note()])
        self.assertEqual(self.shown(), ['Moss Garden'])
        shared_games.remember([self.note()])
        self.assertEqual(self.shown(), ['Moss Garden'])
        shared_games.remember([self.note(age=0, games=[])])
        self.assertEqual(self.shown(), [])

    def test_quiet_copies_and_other_networks_are_not_shown(self):
        shared_games.remember([self.note(age=16 * 60), self.note(nostr.new_key(), network='mainnet')])
        self.assertEqual(self.shown(), [])
        shared_games.remember([self.note()])
        self.assertEqual(len(self.shown()), 2)
        set_site_network('mainnet')
        with using_network_mode('mainnet'):
            self.assertEqual(self.shown(), [])

    def test_notes_that_make_no_sense_are_dropped(self):
        for changes in (
            {'v': 2}, {'extra': 1}, {'url': 'javascript:alert(1)'}, {'url': 'http://there.example'}, {'url': None}, {'games': None},
            {'games': GAMES * 2}, {'games': [['chess', 1, 'A', 'SPARK', 'Spark']]}, {'games': [['quibloom', 1, 'A', '', '']]},
            {'games': [['quibloom', True, 'A', 'SPARK', 'Spark']]}, {'games': [['quibloom', 1, 'A\u202e', 'SPARK', 'Spark']]},
            {'games': [['quibloom', 1, 'A' * 61, 'SPARK', 'Spark']]}, {'games': [['quibloom', 1, 'A', 'spark!', 'Spark']]},
            {'games': [[[], 1, 'A', 'SPARK', 'Spark']]}, {'network': []},
        ):
            with self.subTest(changes):
                shared_games.remember([self.note(**changes)])
                self.assertFalse(SharedGame.objects.exists())

    def test_free_tables_of_older_copies_are_left_out(self):
        shared_games.remember([self.note(games=[GAMES[0], ['holdem', 4, 'Free', '', '']])])
        self.assertEqual(self.shown(), ['Moss Garden'])

    def test_the_coin_has_to_exist(self):
        shared_games.remember([self.note(games=[['quibloom', 1, 'A', 'NOSUCH', 'None'], GAMES[0]])])
        self.assertEqual(self.shown(), ['Moss Garden'])

    def test_it_waits_for_the_node(self):
        self.node.is_away = True
        shared_games.remember([self.note()])
        self.assertEqual(self.shown(), [])
        self.node.is_away = False
        cache.clear()
        shared_games.remember([self.note()])
        self.assertEqual(len(self.shown()), 2)

    def test_copies_with_the_same_secret_key_see_each_other(self):
        first = shared_swaps.site_key()
        self.assertEqual(shared_swaps.site_key(), first)
        SiteIdentity.objects.all().delete()  # another database
        self.assertNotEqual(shared_swaps.site_key(), first)
        shared_games.remember([self.note(first)])
        self.assertEqual(len(self.shown()), 2)


@override_settings(EVRLIGHT_RELAYS=['wss://relay.invalid'])
class CasinoNoteTests(MachineCase):
    def test_a_casino_is_listed_here_only_when_nobody_can_come(self):
        def titles():
            return [game[2] for game in shared_games._own_games('testnet') if game[0] == 'casino']
        with patch.object(shared_swaps, 'can_send', return_value=True):
            with override_settings(PUBLIC_SITE_URL=''):
                self.assertEqual(titles(), [self.house.title])
            with override_settings(PUBLIC_SITE_URL='https://here.example'):
                self.assertEqual(titles(), [])
        House.objects.update(status=House.STATUS_PAUSED)
        self.assertEqual(titles(), [])

    @override_settings(PUBLIC_SITE_URL='')
    def test_a_copy_without_an_address_tells_about_its_games(self):
        cache.clear()
        self.addCleanup(cache.clear)
        House.objects.update(status=House.STATUS_PAUSED)  # so that only its tables are listed
        PokerTable.objects.create(name='Friday', host=self.anna, house=self.house, buy_in_sats=1)
        PokerTable.objects.create(name='Over', host=self.anna, house=self.house, buy_in_sats=1, status='finished')
        PokerTable.objects.create(name='Free', host=self.anna)
        PokerTable.objects.create(name='Old', host=self.anna, entry_evr=1)
        [event], arrived = shared_games.own_events()
        note = shared_games.parse_note(event['content'])
        self.assertEqual([game[2] for game in note['games']], ['Friday'])
        self.assertEqual(note['url'], '')
        self.assertNotIn('anna', event['content'])
        arrived({event['id']})
        self.assertEqual(shared_games.own_events()[0], [])
        # Once it is over, the others hear that at once, and only once.
        PokerTable.objects.all().delete()
        [ended], arrived = shared_games.own_events()
        self.assertEqual(json.loads(ended['content'])['games'], [])
        self.assertGreater(ended['created_at'], event['created_at'])
        arrived({ended['id']})
        self.assertEqual(shared_games.own_events()[0], [])
        shared_games.remember([event])
        self.assertFalse(SharedGame.objects.exists())
