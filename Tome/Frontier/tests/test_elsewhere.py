"""Towns for players of other copies: how they hear of one, how they play there, and caravans. Both copies are this one."""
import json
import re
import time
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from Casino import shared_games
from Casino.models import SharedGame
from DeFi import shared_swaps
from Frontier import caravans, specialty, wharf
from Frontier.models import BERRY, COIN, Land, Resident, Settler, Shipment
from Frontier.turn import take_turn
from Lightning import nostr
from Listings.models import LimitOrder, TradingPair
from Lucky import letters, over
from Lucky.models import Guest
from Lucky.tests_elsewhere import HOME, HOST, Signer
from Chain.chain import EVR, Party, ChainError, to_sats
from Chain.models import ChainAction
from Quibloom.models import Quib
from Quibloom.test_coin import APPLES

from .network import NetworkCase
from .test_open import MIXED

PASSWORD = 'pw-for-tests-1'
OTHER = 'c' * 64  # the player's own site, as the copy with the town knows it


@override_settings(PUBLIC_SITE_URL=HOST, EVRLIGHT_RELAYS=['wss://relay.invalid'])
class ElsewhereCase(NetworkCase):
    """ben is at home, and self.there is his browser on the copy with the town."""

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

        def wallet(user):
            return Party({user.username: 'key'}, user.username)
        for target, stand_in in {
            'Lucky.letters.RPC': Signer(), 'Lucky.letters.ADDRESS': re.compile('.{3,40}'),
            'Lucky.game_elsewhere.user_party': wallet, 'Lucky.guest_wallet.user_party': wallet,
            'Lucky.game_elsewhere.user_addresses': lambda user: [user.username], 'Lucky.guest_wallet.user_addresses': lambda user: [user.username],
            'Lucky.guest_wallet.spendable_outputs': self.outputs, 'Lucky.guest_wallet.call': self.call,
            'Lucky.guest_wallet._ensure_external_address': lambda *_: None,
        }.items():
            self.enterContext(patch(target, stand_in))
        self.land = self.open_town(wares=MIXED)
        self.ben.set_password(PASSWORD)
        self.ben.save()
        self.ledger['ben', EVR] = to_sats(50)
        self.home, self.there = Client(), Client()
        self.home.force_login(self.ben)
        self.town = SharedGame.objects.create(
            site='a' * 64, network_mode='testnet', kind=SharedGame.FRONTIER, number=self.land.pk, title=self.land.title, coin=APPLES, coin_name='Apples',
            url=HOST, takes_guests=True, seen_at=timezone.now(),
        )

    def where(self):
        return reverse('game_elsewhere', args=[self.town.site, self.town.kind, self.town.number])

    def town_pass(self):
        return re.search('name="pass" value="([^"]+)"', self.home.get(self.where()).content.decode())[1]

    def guest(self):
        return Guest.objects.get(address='ben').user

    def fill(self, coin, amount):
        """From ben's own wallet to his guest wallet, over both sites."""
        letter = parse_qs(urlsplit(self.go('arcade_guest_ask', coin=coin, amount=amount)).query)['letter'][0]
        paid = self.home.post(reverse('arcade_fill'), {'letter': letter, 'confirm_password': PASSWORD})
        self.assertEqual(paid.status_code, 302, paid.content)
        self.confirm()
        return paid

    def go(self, name, *args, **data):
        """Send a form on the copy with the town. Returns where it leads."""
        response = self.there.post(reverse(name, args=args), data)
        self.assertEqual(response.status_code, 302, response.content)
        return response.headers['Location']


class TellingTests(ElsewhereCase):
    def setUp(self):
        super().setUp()
        SharedGame.objects.all().delete()
        self.enterContext(patch.object(shared_swaps, 'can_send', return_value=True))
        self.enterContext(patch.object(shared_games, '_coin_exists', side_effect=lambda coin, _network: coin == APPLES))

    def notes(self):
        events, arrived = shared_games.own_events()
        return {event['tags'][1][1]: event for event in events}, arrived

    def note(self, key=None, topic=shared_games.TOWN_TOPIC, age=5, **changes):
        content = {'v': 1, 'network': 'testnet', 'url': HOST, 'games': [['frontier', 3, 'Far Town', APPLES, 'Apples']], **changes}
        return nostr.make_event(
            key or nostr.new_key(), shared_swaps.KIND_SWAP, json.dumps(content), [['t', topic], shared_games.TAKES_GUESTS], time.time() - age)

    def shown(self):
        return sorted(one.title for one in shared_games.open_elsewhere())

    def test_a_town_has_a_note_of_its_own(self):
        notes, arrived = self.notes()
        games, towns = notes[shared_games.TOPIC], notes[shared_games.TOWN_TOPIC]
        # An older copy would drop the whole list of games because of a kind that it doesn't know.
        self.assertNotIn('frontier', games['content'])
        self.assertEqual(json.loads(towns['content'])['games'], [['frontier', self.land.pk, 'Harbour Town', APPLES, self.land.wares[COIN].name]])
        self.assertNotEqual(games['tags'][0], towns['tags'][0])
        for name in ('staff', 'anna', 'ben'):
            self.assertNotIn(name, towns['content'])
        arrived({towns['id']})
        self.assertEqual(list(self.notes()[0]), [shared_games.TOPIC])
        arrived({games['id']})
        self.assertEqual(self.notes()[0], {})
        Land.objects.update(status=Land.STATUS_PAUSED)
        [ended], _arrived = shared_games.own_events()
        self.assertEqual(json.loads(ended['content'])['games'], [])

    def test_what_a_town_is_rich_in_goes_along(self):
        shown = specialty.of(self.land.rules)
        notes, _arrived = self.notes()
        towns = notes[shared_games.TOWN_TOPIC]
        names = {unit: ware.name for unit, ware in self.land.wares.items()}
        rich, poor = shown['rich'], shown['poor']
        self.assertIn(['specialty', str(self.land.pk), rich, names[rich], '25', poor, names[poor], '25'], towns['tags'])
        # Not in the list itself, which older copies would drop.
        self.assertEqual(json.loads(towns['content'])['games'], [['frontier', self.land.pk, 'Harbour Town', APPLES, self.land.wares[COIN].name]])
        self.assertNotIn('specialty', notes[shared_games.TOPIC]['tags'][-1])

    def test_what_a_town_elsewhere_is_rich_in(self):
        key, ages = nostr.new_key(), iter(range(60, 0, -1))

        def told(*tags):
            event = self.note()
            return nostr.make_event(key, shared_swaps.KIND_SWAP, event['content'], [*event['tags'], *tags], time.time() - next(ages))
        self.client.force_login(self.ben)
        shared_games.remember([told(['specialty', '3', 'timber', '<i>Pine</i>', '30', 'crystal', 'Moonstone', '20'])])
        page = self.client.get(reverse('dec_poker_lobby'))
        self.assertContains(page, 'Rich in &lt;i&gt;Pine&lt;/i&gt;, short of Moonstone.')
        for wrong in (
            ['specialty', '3', 'timber', 'Pine', '30', 'timber', 'Pine', '20'], ['specialty', '3', 'gold', 'Gold', '30', '', '', ''],
            ['specialty', '3', 'timber', 'Pine', '500', '', '', ''], ['specialty', '3', 'timber', 'Pine'],
            ['specialty', 'x', 'timber', 'Pine', '30', '', '', ''],
            ['specialty', '4', 'timber', 'Pine', '30', '', '', ''],
        ):
            with self.subTest(wrong):
                shared_games.remember([told(wrong)])
                self.assertEqual([one.title for one in shared_games.open_elsewhere()], ['Far Town'])
                self.assertNotContains(self.client.get(reverse('dec_poker_lobby')), 'Pine')
        shared_games.remember([told(['specialty', '3', '', '', '', 'berry', 'Haws', '10'])])
        self.assertContains(self.client.get(reverse('dec_poker_lobby')), 'Short of Haws.')

    def test_both_lists_of_a_copy_stay(self):
        key = nostr.new_key()
        garden = [['quibloom', 1, 'Moss Garden', APPLES, 'Apples']]
        shared_games.remember([self.note(key), self.note(key, shared_games.TOPIC, games=garden)])
        self.assertEqual(self.shown(), ['Far Town', 'Moss Garden'])
        shared_games.remember([self.note(key, shared_games.TOPIC, age=1, games=[])])
        self.assertEqual(self.shown(), ['Far Town'])
        shared_games.remember([self.note(key, age=1, games=[])])
        self.assertEqual(self.shown(), [])

    def test_a_kind_in_the_wrong_list_is_not_believed(self):
        shared_games.remember([self.note(topic=shared_games.TOPIC), self.note(games=[['quibloom', 1, 'A', APPLES, 'Apples']]),
                               self.note(games=[['frontier', 1, 'A', 'NOSUCH', 'None']]), self.note(network='mainnet')])
        self.assertFalse(SharedGame.objects.exists())

    def test_in_the_arcade_of_the_other_copy(self):
        shared_games.remember([self.note(games=[['frontier', 3, '<b>Far</b>', APPLES, 'Apples']])])
        page = self.home.get(reverse('dec_poker_lobby'))
        self.assertContains(page, 'Towns on other sites')
        self.assertContains(page, '&lt;b&gt;Far&lt;/b&gt;', count=2)  # its name, and what its button is called
        self.assertNotContains(page, 'Games on other sites')
        found = SharedGame.objects.get()
        self.assertContains(page, f'href="{reverse("game_elsewhere", args=[found.site, "frontier", 3])}"')
        # Also where nobody has a town.
        Land.objects.update(status=Land.STATUS_PAUSED)
        self.assertContains(self.home.get(reverse('dec_poker_lobby')), 'Towns on other sites')

    def test_the_worker_asks_for_both(self):
        asked = []

        def exchange(events, filters):
            asked.extend(filters)
            sent = [event for event in events if ['t', shared_games.TOWN_TOPIC] in event['tags']]
            return type('Result', (), {'accepted': {event['id'] for event in events}, 'answered': ['x'], 'events': [self.note(), *sent]})
        with patch('DeFi.shared_swaps.relays.exchange', exchange):
            shared_swaps.exchange()
        self.assertIn([shared_games.TOWN_TOPIC], [one.get('#t') for one in asked])
        self.assertEqual(self.shown(), ['Far Town'])


class GuestTests(ElsewhereCase):
    def setUp(self):
        super().setUp()
        response = self.there.post(reverse('arcade_guest_in'), {'pass': self.town_pass()})
        self.assertRedirects(response, reverse('frontier', args=[self.land.pk]), fetch_redirect_response=False)

    def test_what_a_guest_sees(self):
        self.assertContains(self.home.get(self.where()), 'Bring only grown quibs')
        self.assertContains(self.there.get(reverse('frontier', args=[self.land.pk])), 'You play here as a guest from')
        state = self.there.get(reverse('frontier_state', args=[self.land.pk])).json()
        self.assertEqual(len(state['me']['residents']), 0)  # no free helper any more
        self.assertContains(self.there.get(reverse('frontier_wharf', args=[self.land.pk])), 'You play here as a guest from')
        self.assertTrue(self.guest().user_wallet)
        for url in ('/arcade/frontier/manage/', '/arcade/frontier/manage/new/', '/defi/p2p/dex/'):
            self.assertRedirects(self.there.get(url), reverse('frontier', args=[self.land.pk]), fetch_redirect_response=False)

    def test_coins_there_and_home_again(self):
        self.give_wallet(self.ben, self.land, COIN, 40)
        self.assertContains(self.there.get(reverse('arcade_guest_wallet')), f'value="{APPLES}"')
        self.fill(EVR, '10')
        self.fill(APPLES, '40')
        guest = self.guest()
        self.assertEqual((self.held('ben', APPLES), self.held(guest.username, APPLES)), (0, 40))
        home_evr = self.held('ben', EVR)

        self.payers.clear()
        self.go('frontier_bring', self.land.pk, unit=COIN, amount='30')
        self.confirm()
        self.assertEqual(self.in_town(self.land, guest), 30)
        self.go('frontier_take', self.land.pk, unit=COIN, amount='12.5')
        self.confirm()
        shipment = Shipment.objects.get(kind='out')
        self.assertTrue(wharf.check_statement(shipment.statement)[0])
        self.assertEqual((shipment.statement['sent']['to'], self.held(guest.username, APPLES)), (guest.username, Decimal('22.5')))
        # Every fee came out of the guest wallet, and nothing of it out of the wallet at home.
        self.assertEqual((set(self.payers), self.held('ben', EVR)), ({guest.username}, home_evr))

        self.go('arcade_guest_home', coin=APPLES, to='anna')
        self.assertEqual((self.held('ben', APPLES), self.held(guest.username, APPLES)), (Decimal('22.5'), 0))
        self.go('arcade_guest_home', coin='EVR')
        self.assertLess(self.held(guest.username, EVR), Decimal('0.01'))  # the fee is a guess here
        self.check_books(self.land)

    def test_a_grown_quib_there_and_home_again(self):
        quib = self.grown(self.ben)
        self.fill(EVR, '10')
        self.fill(quib.asset, '1')
        guest = self.guest()
        self.go('frontier_settle', self.land.pk, asset=quib.asset)
        self.confirm()
        resident = Resident.objects.get(quib=quib)
        self.assertEqual((resident.status, resident.settler.user), ('here', guest))
        self.go('frontier_leave', self.land.pk, resident=resident.pk)
        self.confirm()
        self.assertEqual(self.held(guest.username, quib.asset), 1)
        self.go('arcade_guest_home', coin=quib.asset)
        self.assertEqual((self.held('ben', quib.asset), Quib.objects.get(pk=quib.pk).status), (1, Quib.STATUS_OUT))

    def test_a_quib_of_another_copy_stays_out(self):
        self.ledger[self.guest().username, 'OTHER#QUIB-00000001'] = to_sats(1)
        with self.assertRaisesMessage(ChainError, 'not a quib that can move into this town'):
            wharf.settle_quib(self.land, self.guest(), 'OTHER#QUIB-00000001')

    def test_not_on_the_other_network(self):
        guest = self.guest()
        Guest.objects.update(network_mode='mainnet')
        guest = get_user_model().objects.get(pk=guest.pk)
        for try_it in (lambda: wharf.bring(self.land, guest, COIN, 1), lambda: wharf._to_address(guest)):
            with self.assertRaisesMessage(ChainError, 'other network now'):
                try_it()
        self.there.force_login(guest)
        told = self.there.post(reverse('frontier_act', args=[self.land.pk]), {'do': 'gather'}, content_type='application/json').json()
        self.assertIn('other network now', told['problem'])

    def test_a_town_that_closed_leads_to_the_wallet(self):
        text = self.town_pass()
        Land.objects.update(status=Land.STATUS_FAILED)
        self.assertRedirects(self.there.post(reverse('arcade_guest_in'), {'pass': text}), reverse('arcade_guest_wallet'), fetch_redirect_response=False)


@override_settings(PUBLIC_SITE_URL='', EVRLIGHT_RELAYS=['ws://127.0.0.1:1'])
class OverTests(ElsewhereCase):
    """The copy with the town has no address. Every question goes through the texts that would travel."""

    def setUp(self):
        super().setUp()
        self.copy = shared_swaps._site()
        self.door, self.asked = f'/arcade/over/{self.copy}', []
        self.enterContext(patch('Lucky.over._ask', self.ask_over))
        SharedGame.objects.update(url=letters.NOSTR + self.copy)
        response = self.home.post(f'{self.door}/arcade/guest/in/', {'pass': self.town_pass()})
        self.assertRedirects(response, f'{self.door}/arcade/frontier/{self.land.pk}/', fetch_redirect_response=False)

    def ask_over(self, site, asked):
        self.assertEqual(site, self.copy)
        self.asked.append(asked)
        return json.loads(json.dumps(over.answer(OTHER, json.loads(json.dumps(asked)))))

    def base(self, path=''):
        return f'{self.door}/arcade/frontier/{self.land.pk}/{path}'

    def test_the_game(self):
        page = self.home.get(self.base())
        self.assertContains(page, f'src="{self.base("game/")}"')
        self.assertContains(page, 'css/frontier.css')
        self.assertContains(page, 'You play here as a guest')
        # The game is our own, and only what it asks goes there.
        before = len(self.asked)
        frame = self.home.get(self.base('game/'))
        self.assertEqual(len(self.asked), before)
        site = json.loads(re.search('<script id="frontier-site"[^>]*>(.*?)</script>', frame.content.decode())[1])
        self.assertEqual(site['urls'], {'state': self.base('api/state/'), 'act': self.base('api/act/')})
        self.assertEqual(site['pages']['wharf'], self.base('wharf/'))
        self.assertEqual(self.home.get(site['pages']['arcade']).status_code, 200)

        # The free helper of a player who joined an older town, so that there is somebody to send out.
        from Frontier import play, residents
        settler = play.settler_of(self.land, self.guest())
        Resident.objects.filter(pk=residents.add_helper(settler).pk).update(power=2500)
        Settler.objects.filter(pk=settler.pk).update(started=True)
        state = self.home.get(site['urls']['state'], headers={'accept': 'application/json'}).json()
        [helper] = state['me']['residents']
        told = self.home.post(site['urls']['act'], json.dumps({'do': 'gather', 'key': 'k1', 'resident': helper['id'], 'good': BERRY, 'hours': 1}),
                              content_type='application/json', headers={'accept': 'application/json'}).json()
        self.assertTrue(told['ok'], told)
        self.assertEqual(Resident.objects.get(pk=helper['id']).job, 'gather')
        refused = self.home.post(site['urls']['act'], json.dumps({'do': 'gather', 'key': 'k2', 'resident': helper['id'], 'good': BERRY, 'hours': 1}),
                                 content_type='application/json', headers={'accept': 'application/json'}).json()
        self.assertFalse(refused['ok'])

    def test_the_answer_is_the_same_as_without_relays(self):
        direct = Client()
        direct.force_login(self.guest())
        there = direct.get(reverse('frontier_state', args=[self.land.pk])).json()
        here = self.home.get(self.base('api/state/'), headers={'accept': 'application/json'}).json()
        self.assertEqual({**here, 'work': 0}, {**there, 'work': 0})  # the weather counts seconds

    def test_a_picture_and_the_wharf(self):
        quib = self.grown(self.ben)
        self.give_wallet(self.ben, self.land, COIN, 20)
        for coin, amount in ((EVR, '10'), (APPLES, '20'), (quib.asset, '1')):
            gone = self.home.post(f'{self.door}/arcade/guest/ask/', {'coin': coin, 'amount': amount}).headers['Location']
            self.home.post(reverse('arcade_fill'), {'letter': parse_qs(urlsplit(gone).query)['letter'][0], 'confirm_password': PASSWORD})
        self.confirm()
        page = self.home.get(self.base('wharf/'))
        self.assertContains(page, 'js/frontier-wharf.js')
        for name in ('bring', 'quib-in'):
            self.assertContains(page, f'action="{self.base(f"wharf/{name}/")}"')
        self.home.post(self.base('wharf/bring/'), {'unit': COIN, 'amount': '20'})
        self.home.post(self.base('wharf/quib-in/'), {'asset': quib.asset})
        self.confirm()
        guest = self.guest()
        self.assertEqual(self.in_town(self.land, guest), 20)
        [mine] = self.home.get(self.base('api/state/'), headers={'accept': 'application/json'}).json()['me']['residents']
        self.assertTrue(mine['picture'].startswith(self.door), mine)
        self.assertEqual(self.home.get(mine['picture']).headers['Content-Type'], 'image/png')
        self.home.post(self.base('wharf/quib-out/'), {'resident': mine['id']})
        self.home.post(self.base('wharf/take/'), {'unit': COIN, 'amount': '20'})
        self.confirm()
        self.assertEqual((self.held(guest.username, APPLES), self.held(guest.username, quib.asset)), (20, 1))
        self.check_books(self.land)

    def test_running_towns_is_not_for_people_elsewhere(self):
        for path in ('/arcade/frontier/manage/', f'/arcade/frontier/manage/{self.land.pk}/pause/'):
            self.assertEqual(self.home.get(self.door + path).status_code, 404)
            asked = {'method': 'POST', 'path': path, 'query': '', 'type': '', 'body': '', 'cookies': {}}
            self.assertEqual(over.answer(OTHER, asked)['status'], 400)

    def test_when_it_does_not_answer(self):
        with patch('Lucky.over._ask', side_effect=over.NoAnswer):
            told = self.home.get(self.base('api/state/'), headers={'accept': 'application/json'})
        self.assertEqual((told.status_code, told.headers['Content-Type']), (504, 'application/json'))


class CaravanTests(ElsewhereCase):
    def setUp(self):
        super().setUp()
        self.arrive(self.ben, self.land, COIN, 1)
        self.asset = self.land.wares[BERRY].asset
        with take_turn(self.land) as turn:
            turn.move('wild', Settler.objects.get(user=self.ben).owner, BERRY, to_sats(30))
            turn.note('gift')
        self.enterContext(patch('Listings.views._fetch_user_token_balance', lambda user, coin: (self.held(user.username, coin), '')))
        self.enterContext(patch('Listings.views.normalize_amount_for_asset', self.read_amount))
        self.enterContext(patch('Listings.views.record_market_stage_event'))
        self.matched = []
        self.enterContext(patch('Listings.views._match_order', self.matched.append))

    @staticmethod
    def read_amount(value, *_args, **_more):
        amount = Decimal(value)
        if amount <= 0:
            raise ValueError('Amount must be greater than zero.')
        return amount

    def page(self, client=None, **query):
        return (client or self.home).get(reverse('frontier_caravan', args=[self.land.pk]), query)

    def send(self, name, client=None, **data):
        return (client or self.home).post(reverse(name, args=[self.land.pk]), {'confirm_password': PASSWORD, **data}, follow=True)

    def test_out_of_town_and_on_offer(self):
        self.assertContains(self.page(), '1. Load')
        page = self.send('frontier_caravan_load', unit=BERRY, amount='25', price='0.5')
        self.assertContains(page, 'Loading')
        self.assertEqual(self.held('ben', self.asset), 25)
        self.assertTrue(wharf.check_statement(Shipment.objects.get(kind='out').statement)[0])
        self.confirm()
        # What was typed at first is still filled in.
        page = self.home.get(page.redirect_chain[-1][0])
        self.assertContains(page, 'name="price" value="0.5"')
        self.assertContains(page, 'name="amount" value="25"')
        page = self.send('frontier_caravan_offer', unit=BERRY, amount='25', price='0.5')
        order = LimitOrder.objects.get()
        self.assertEqual((order.user, order.side, order.price, order.quantity), (self.ben, 'sell', Decimal('0.5'), 25))
        self.assertEqual((order.trading_pair.base_token, order.trading_pair.quote_token), (self.asset, EVR))
        self.assertEqual(self.matched, [order])
        self.assertContains(page, 'Your offers')
        # The same goods can't be offered twice, and stay in the wallet.
        self.send('frontier_caravan_offer', unit=BERRY, amount='1', price='0.5')
        self.assertEqual((LimitOrder.objects.count(), self.held('ben', self.asset)), (1, 25))
        self.check_books(self.land)

    def test_the_other_copies_hear_of_it(self):
        from Listings import shared_markets
        self.send('frontier_caravan_load', unit=BERRY, amount='25')
        self.confirm()
        self.send('frontier_caravan_offer', unit=BERRY, amount='25', price='0.5')
        with patch.object(shared_swaps, 'can_send', return_value=True), patch.object(shared_swaps, 'RPC', Signer()), \
                patch('Listings.views._get_user_primary_address', lambda user: user.username), \
                patch('Listings.views._derive_user_wif_for_address', lambda *_: 'key'), patch.object(shared_markets, '_covered', lambda rows, *_: rows):
            events, _arrived = shared_markets.own_events()
        [note] = [json.loads(event['content']) for event in events]
        self.assertEqual((note['base'], note['quote'], note['orders'][0][1:4]), (self.asset, EVR, ['sell', '0.5', '25']))

    def test_what_makes_no_sense(self):
        self.send('frontier_caravan_load', unit=BERRY, amount='31')
        self.send('frontier_caravan_load', unit='gold', amount='1')
        self.assertFalse(Shipment.objects.filter(kind='out').exists())
        for data in ({'unit': 'gold', 'amount': '1', 'price': '1'}, {'unit': BERRY, 'amount': '5', 'price': '1'}, {'unit': BERRY, 'amount': '-1', 'price': '1'},
                     {'unit': BERRY}, {'unit': BERRY, 'amount': '1', 'price': 'x'}):
            self.send('frontier_caravan_offer', **data)
        self.assertFalse(LimitOrder.objects.exists())
        self.assertFalse(TradingPair.objects.exists())
        self.assertEqual(self.page(unit='x', amount='"><b>', price='y').status_code, 200)

    def test_a_market_that_an_admin_closed_stays_closed(self):
        pair = TradingPair.objects.create(base_token=self.asset, quote_token=EVR, network_mode='testnet', is_active=False, created_by=self.staff)
        page = self.send('frontier_caravan_offer', unit=BERRY, amount='1', price='1')
        self.assertContains(page, 'has closed the market')
        pair.is_active, pair.created_by = True, self.ben
        pair.save()
        self.send('frontier_caravan_offer', unit=BERRY, amount='1', price='1')
        self.assertTrue(TradingPair.objects.filter(pk=pair.pk).exists())

    def test_the_lowest_price_is_filled_in(self):
        pair = TradingPair.objects.create(base_token=self.asset, quote_token=EVR, network_mode='testnet', created_by=self.staff)
        for price in ('0.7', '0.4'):
            LimitOrder.objects.create(user=self.staff, trading_pair=pair, side='sell', price=price, quantity=1, status='pending')
        self.assertEqual(caravans._best_price(self.land, self.asset), Decimal('0.4'))
        self.add('ben', self.asset, to_sats(3))
        self.assertContains(self.page(), 'name="price" value="0.4"')

    def test_towns_with_the_same_coin(self):
        self.assertContains(self.page(), 'Towns with the same coin')
        SharedGame.objects.update(coin='OTHER')
        self.assertNotContains(self.page(), 'Towns with the same coin')

    def test_a_guest_sends_it_home(self):
        self.there.post(reverse('arcade_guest_in'), {'pass': self.town_pass()})
        page = self.page(self.there)
        self.assertContains(page, 'send it home')
        self.assertNotContains(page, '2. Offer')
        self.assertContains(self.send('frontier_caravan_offer', self.there, unit=BERRY, amount='1', price='1'), 'You are a guest here')
        self.assertFalse(LimitOrder.objects.exists())
        self.assertFalse(ChainAction.objects.filter(kind='frontier_take').exists())
        self.assertEqual(self.guest().casino_guest.home, HOME)
