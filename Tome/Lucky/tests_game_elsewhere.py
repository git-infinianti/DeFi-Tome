"""Quibloom and Hold'em for players of another copy. Both sites are this one, which only sees a network stand-in."""
import json
import re
import time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from Casino import shared_games
from Casino.models import SharedGame
from DeFi import shared_swaps
from Lightning import nostr
from Poker.models import PokerTable
from Practice.chain import EVR, Party, PracticeError
from Practice.models import ChainAction
from Quibloom.models import Garden
from Quibloom.test_game import open_garden

from . import game_elsewhere, guest_wallet, guests, letters
from .models import Guest
from .tests_cashier import PASSWORD
from .tests_elsewhere import HOME, HOST, ElsewhereCase

TICKET = 'ab' * 32


class GuestCase(ElsewhereCase):
    def setUp(self):
        super().setUp()
        self.garden = open_garden()
        self.sent, self.home_wallet, self.guest_coins = [], {}, {}

        def perform(user, kind, summary, build, *, details=None, record=None):
            action = ChainAction.objects.create(user=user, kind=kind, summary=summary, details=details or {}, txid=f'{len(self.sent) + 1:e>64}', status='sent')
            if record:
                record(action)
            self.sent.append(build)
            return action

        def party(user):
            return Party({user.username: 'key'}, user.username)

        def call(_method, address):
            return self.home_wallet if address == 'ben' else self.guest_coins
        for target, stand_in in {
            'Lucky.game_elsewhere.user_party': party, 'Lucky.guest_wallet.user_party': party,
            'Lucky.game_elsewhere.perform': perform, 'Lucky.guest_wallet.perform': perform,
            'Lucky.game_elsewhere.balance': lambda *_: Decimal(50), 'Lucky.guest_wallet.balance': lambda _at, coin: self.guest_coins.get(coin, Decimal(20)),
            'Lucky.game_elsewhere.user_addresses': lambda user: [user.username], 'Lucky.guest_wallet.user_addresses': lambda user: [user.username],
            'Lucky.guest_wallet.spendable_outputs': lambda *_: [SimpleNamespace(sats=20 * 10 ** 8)],
            'Lucky.guest_wallet.quibloom.fee_for': lambda _size: Decimal('0.01'), 'Lucky.game_elsewhere.quibloom.fee_for': lambda _size: Decimal('0.01'),
            'Lucky.guest_wallet.call': call,
            'Lucky.guest_wallet.parse_amount': lambda value, _coin: self.parse(value),
            'Lucky.guest_wallet._ensure_external_address': lambda *_: None,
        }.items():
            self.enterContext(patch(target, stand_in))
        self.game = self.share(SharedGame.QUIBLOOM, self.garden.pk, self.garden.title)

    @staticmethod
    def parse(value):
        try:
            return Decimal(value)
        except ArithmeticError as exc:
            raise PracticeError('Amount must be a number.') from exc

    def share(self, kind, number, title, **more):
        return SharedGame.objects.create(**{
            'site': 'a' * 64, 'network_mode': 'testnet', 'kind': kind, 'number': number, 'title': title, 'coin': 'SPARK', 'coin_name': 'Spark',
            'url': HOST, 'takes_guests': True, 'seen_at': timezone.now(), **more,
        })

    def where(self, game=None):
        game = game or self.game
        return reverse('game_elsewhere', args=[game.site, game.kind, game.number])

    def game_pass(self, page=None, **changes):
        text = re.search('name="pass" value="([^"]+)"', self.home.get(page or self.where()).content.decode())[1]
        if not changes:
            return text
        content = letters.read('arcade pass', text, guest_wallet.PASS_FIELDS, lambda one: one['address'])
        return letters.sign('arcade pass', {**content, **changes}, 'key')

    def enter(self, text=None):
        return self.there.post(reverse('arcade_guest_in'), {'pass': self.game_pass() if text is None else text})

    def ask_home(self, **data):
        """The letter with which the game's site sends the browser home."""
        url = self.there.post(reverse('arcade_guest_ask'), data).headers['Location']
        self.assertTrue(url.startswith(f'{HOME}/arcade/elsewhere/fill/?letter='), url)
        return parse_qs(urlsplit(url).query)['letter'][0]

    def agree(self, letter, client=None):
        return (client or self.home).post(reverse('arcade_fill'), {'letter': letter, 'confirm_password': PASSWORD})


class ComingInTests(GuestCase):
    def test_into_quibloom_without_an_account(self):
        page = self.home.get(reverse('dec_poker_lobby'))
        self.assertContains(page, f'href="{self.where()}"')
        self.assertContains(self.home.get(self.where()), f'action="{HOST}/arcade/guest/"')
        response = self.there.post(reverse('arcade_guest'), {'pass': self.game_pass()})
        self.assertContains(response, 'Play here as a guest?')
        self.assertFalse(Guest.objects.exists())
        play = reverse('quibloom', args=[self.garden.pk])
        self.assertRedirects(self.enter(), play, fetch_redirect_response=False)
        guest = Guest.objects.get()
        self.assertEqual((guest.address, guest.home, guest.user.has_usable_password()), ('ben', HOME, False))
        self.assertTrue(guest.user.user_wallet.entropy)
        self.assertContains(self.there.get(play), 'You play here as a guest from')
        self.assertEqual(self.there.get(reverse('quibloom_state', args=[self.garden.pk])).status_code, 200)
        # Later they are the same guest with the same wallet.
        self.enter()
        self.assertEqual(Guest.objects.get().user.user_wallet, guest.user.user_wallet)

    def test_to_a_table(self):
        table = PokerTable.objects.create(name='Friday', host=self.anna, house=self.house, buy_in_sats=1)
        text = self.game_pass(self.where(self.share(SharedGame.HOLDEM, table.pk, 'Friday')))
        self.assertRedirects(self.enter(text), f'{reverse("lucky", args=[self.house.pk])}?at=table-{table.pk}', fetch_redirect_response=False)

    def test_a_game_that_closed_leads_to_the_wallet(self):
        Garden.objects.update(status=Garden.STATUS_FAILED)
        self.assertRedirects(self.enter(), reverse('arcade_guest_wallet'), fetch_redirect_response=False)

    def test_passes_that_do_not_count(self):
        now = int(time.time() * 1000)
        for changes in ({'to': 'https://other.example'}, {'network': 'mainnet'}, {'at': now - 11 * 60_000}, {'home': 'javascript:alert(1)'}, {'more': 1},
                        {'ticket': 'x'}, {'ticket': None}, {'game': 'quibloom'}, {'game': ['chess', 1]}, {'game': ['quibloom', '1']}, {'game': [[], 1]}):
            self.assertEqual(self.enter(self.game_pass(**changes)).status_code, 400, changes)
        content = letters.read('arcade pass', self.game_pass(), guest_wallet.PASS_FIELDS, lambda one: one['address'])
        for bad in (letters.sign('arcade pass', content, 'stranger'), letters.sign('pass', content, 'key'), 'x', ''):
            self.assertEqual(self.enter(bad).status_code, 400)
        self.assertFalse(Guest.objects.exists())
        text = self.game_pass()
        self.assertEqual(self.enter(text).status_code, 302)
        self.assertContains(self.enter(text), 'used already', status_code=400)
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(strict.post(reverse('arcade_guest_in'), {'pass': self.game_pass()}).status_code, 403)

    def test_where_guests_can_go(self):
        self.enter()
        play = reverse('quibloom', args=[self.garden.pk])
        for url in ('/', '/settings/', '/admin/', '/arcade/quibloom/manage/', '/arcade/elsewhere/fill/', '/arcade/admin/'):
            self.assertRedirects(self.there.get(url), play, fetch_redirect_response=False)
        self.assertRedirects(self.there.get(reverse('recieve_funds')), reverse('arcade_guest_wallet'), fetch_redirect_response=False)
        # A guest of the casino gets a wallet once they go to their quib.
        self.go()
        self.there.get(play)
        self.assertTrue(Guest.objects.get().user.user_wallet)

    def test_only_games_that_take_guests(self):
        SharedGame.objects.update(takes_guests=False)
        self.assertEqual(self.home.get(self.where()).status_code, 404)
        self.assertContains(self.home.get(reverse('dec_poker_lobby')), 'You need an account there')

    def test_the_note_says_whether_guests_can_come(self):
        def told(url, can_send):
            shared_games.cache.clear()
            with self.settings(PUBLIC_SITE_URL=url), patch.object(shared_swaps, 'can_send', return_value=can_send):
                [event], _arrived = shared_games.own_events()
            SharedGame.objects.all().delete()
            event = nostr.make_event(nostr.new_key(), event['kind'], event['content'], event['tags'])
            with patch.object(shared_games, '_coin_exists', return_value=True):
                shared_games.remember([event])
            self.assertEqual(set(json.loads(event['content'])), shared_games.NOTE_FIELDS)
            return SharedGame.objects.filter(kind='quibloom').get().takes_guests
        self.assertEqual([told(HOST, True), told(HOST, False), told('', True), told('', False)], [True, False, True, False])


class FillingTests(GuestCase):
    def setUp(self):
        super().setUp()
        self.enter()
        self.guest = Guest.objects.get()

    def test_there_and_back(self):
        letter = self.ask_home(coin='EVR', amount='10')
        page = self.home.get(reverse('arcade_fill'), {'letter': letter})
        self.assertContains(page, 'Send 10 test EVR')
        self.assertContains(page, HOST)
        self.assertContains(self.home.post(reverse('arcade_fill'), {'letter': letter}), 'to your guest wallet at https://casino.example')
        self.assertEqual(self.sent, [])
        response = self.agree(letter)
        self.assertTrue(response.headers['Location'].startswith(f'{HOST}/arcade/guest/filled/?txid='))
        [(_party, to, coin, sats, *_rest)] = self.sent[0].moves
        self.assertEqual((to, coin, sats), (self.guest.user.username, EVR, 10 ** 9))
        # Agreeing again sends nothing more.
        self.assertEqual(self.agree(letter).headers['Location'], response.headers['Location'])
        self.assertEqual(len(self.sent), 1)
        self.assertContains(self.there.get(response.headers['Location'].removeprefix(HOST), follow=True), 'It is on the way')

        self.there.post(reverse('arcade_guest_home'), {'coin': 'EVR'})
        [(_party, to, coin, sats, *_rest)] = self.sent[1].moves
        self.assertEqual((to, coin, sats), ('ben', EVR, 1999 * 10 ** 6))

    def test_the_way_back_stays(self):
        self.agree(self.ask_home(coin='EVR', amount='10'))
        SharedGame.objects.all().delete()
        page = reverse('arcade_back', args=[ChainAction.objects.get(kind='arcade_fill').pk])
        self.assertContains(self.home.get(reverse('dec_poker_lobby')), f'href="{page}"')
        self.assertRedirects(self.enter(self.game_pass(page)), reverse('arcade_guest_wallet'), fetch_redirect_response=False)
        other = Client()
        other.force_login(self.anna)
        self.assertEqual(other.get(page).status_code, 404)

    def test_quibs_and_coins_go_both_ways(self):
        self.home_wallet, self.guest_coins = {self.garden.coin: 7, 'OTHER': 3}, {'PRACTICE#QUIB-1': Decimal(1)}
        page = self.there.get(reverse('arcade_guest_wallet'))
        self.assertContains(page, f'value="{self.garden.coin}"')
        self.assertNotContains(page, 'value="OTHER"')
        self.there.post(reverse('arcade_guest_home'), {'coin': 'PRACTICE#QUIB-1', 'to': 'anna'})
        self.assertEqual(self.sent[0].moves[0][1:4], ('ben', 'PRACTICE#QUIB-1', 10 ** 8))
        self.agree(self.ask_home(coin=self.garden.coin, amount='7'))
        self.assertEqual(self.sent[1].moves[0][1:4], (self.guest.user.username, self.garden.coin, 7 * 10 ** 8))

    def test_letters_that_are_not_believed(self):
        letter = self.ask_home(coin='EVR', amount='10')
        ticket = self.home.session[game_elsewhere.SESSION_KEY][0][0]
        content, _ticket = letters.read_with_ticket(letter, game_elsewhere.LETTER_FIELDS, {letters.ticket_id(ticket): ticket})
        for bad in (
            letters.sign_with_ticket(TICKET, content), letters.sign_with_ticket(ticket, {**content, 'more': '1'}), letter[:-6], 'x', '', 'é',
            *(letters.sign_with_ticket(ticket, {**content, **changes}) for changes in (
                {'amount': '9'}, {'amount': '-10'}, {'amount': 'NaN'}, {'amount': 10}, {'network': 'mainnet'}, {'address': 'anna'}, {'to': ''}, {'token': 'x'},
                {'coin': 'A' * 33},
            )),
        ):
            self.assertEqual(self.agree(bad).status_code, 400, bad)
        # Another code for the same content, and somebody else at home.
        self.assertEqual(self.agree(letters.base64.urlsafe_b64encode(json.dumps(
            {'ticket': letters.ticket_id(ticket), 'content': {**content, 'to': 'thief'}, 'code': 'ab' * 32}).encode()).decode()).status_code, 400)
        self.anna.set_password(PASSWORD)
        self.anna.save()
        other = Client()
        other.force_login(self.anna)
        self.assertEqual(self.agree(letter, other).status_code, 400)
        self.assertEqual(self.sent, [])

    def test_without_a_ticket_and_with_nonsense(self):
        self.assertRedirects(self.there.post(reverse('arcade_guest_ask'), {'amount': 'x'}), reverse('arcade_guest_wallet'), fetch_redirect_response=False)
        self.there = Client()  # as when they came in at a casino
        self.assertEqual(self.go().status_code, 302)
        self.assertRedirects(self.there.post(reverse('arcade_guest_ask'), {'amount': '10'}), reverse('arcade_guest_wallet'), fetch_redirect_response=False)
        self.assertContains(self.there.get(reverse('arcade_guest_wallet')), 'open the game again from')

    def test_the_wallet_is_only_for_guests(self):
        for name in ('arcade_guest_wallet', 'arcade_guest_filled'):
            self.assertEqual(self.home.get(reverse(name)).status_code, 404)
        self.assertEqual(self.home.post(reverse('arcade_guest_home'), {'coin': 'EVR'}).status_code, 404)

    def test_guests_agree_instead_of_a_password(self):
        with patch('Quibloom.quibs.reroll') as reroll:
            reroll.side_effect = PracticeError('stop here')
            url, data = reverse('quibloom_reroll', args=[self.garden.pk]), {'agree': '1', 'asset': 'x'}
            self.assertContains(self.there.post(url, data), 'Are you sure?')
            reroll.assert_not_called()
            self.there.post(url, {**data, 'guest_agrees': '1'})
            reroll.assert_called_once()
            # Only for guests.
            self.home.post(url, {**data, 'guest_agrees': '1'})
            reroll.assert_called_once()

    def test_the_other_network(self):
        Guest.objects.update(network_mode='mainnet')
        self.there.post(reverse('arcade_guest_home'), {'coin': 'EVR'})
        self.assertEqual(self.sent, [])
        self.assertEqual(guests.guest_of(self.guest.user), self.guest)
