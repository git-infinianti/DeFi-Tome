"""Playing on a copy without an address, over the relays. Both copies are this one, and a function stands in for the relays."""
import json
import re
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.test import SimpleTestCase
from django.urls import reverse

from Casino import shared_games
from Casino.limits import confirm_adult
from Casino.models import SharedGame
from DeFi import shared_swaps
from Practice.models import ChainAction

from . import clean, guests, letters, over
from .models import Guest, SharedCasino
from .tests_cashier import PASSWORD
from .tests_elsewhere import HOME
from .tests_game_elsewhere import GuestCase

OTHER = 'c' * 64  # the player's own site, as the copy with the game knows it


class CleanTests(SimpleTestCase):
    def setUp(self):
        self.links = clean.Links('/arcade/over/x', over.NOWHERE, ['http://localhost:8000'])

    def html(self, text):
        return clean.clean_html(text, self.links, 'TOKEN')[0]

    def test_nothing_runs(self):
        for bad in (
            '<script>alert(1)</script>', '<img src=x onerror=alert(1)>', '<a href="javascript:alert(1)">a</a>', '<a href="java\nscript:alert(1)">a</a>',
            '<svg><script>alert(1)</script></svg>', '<iframe src="javascript:alert(1)"></iframe>', '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
            '<p style="background:url(//bad)" onclick="alert(1)">', '<object data="x"></object>', '<meta http-equiv=refresh content="0;url=//bad">',
            '<base href="//bad">', '<math><mtext></p><style><img onerror=alert(1)></style>', '<button formaction="//bad">b</button>', '<!--><img onerror=alert(1)>-->',
            '<script type="application/json" id="a">{"a": "</p><script>alert(1)</script>', '<a data-x="javascript:alert(1)">b</a>', '<noscript><p title="</noscript><img src=x onerror=alert(1)>">',
        ):
            found = self.html(bad).lower()
            for word in ('<script>', 'onerror=alert', 'onclick', 'javascript:', '//bad', 'srcdoc', '<svg', '<style', '<base', '<meta', '<object'):
                self.assertNotIn(word, re.sub('&[a-z#0-9]+;', '', found), bad)

    def test_no_passwords(self):
        self.assertEqual(self.html('<input type="password" name="p"><input type="file"><input type="PASSWORD">'), '')
        self.assertIn('autocomplete="off"', self.html('<input name="amount">'))

    def test_addresses(self):
        to = self.links.to
        self.assertEqual(to('/arcade/lucky/1/?at=x'), '/arcade/over/x/arcade/lucky/1/?at=x')
        self.assertEqual(to('https://copy.invalid/arcade/lucky/1/'), '/arcade/over/x/arcade/lucky/1/')
        self.assertEqual(to('/wallet/receive/'), '/arcade/over/x/arcade/guest/wallet/')
        self.assertEqual(to('http://localhost:8000/arcade/elsewhere/fill/?letter=a'), '/arcade/elsewhere/fill/?letter=a')
        self.assertEqual((to('#a'), to('?level=2'), to('/explorer/tx/ab/')), ('#a', '?level=2', '/explorer/tx/ab/'))
        for bad in (
            '//bad/', 'https://bad/', '/wallet', '/settings/', '/admin/', '/arcade/../wallet/send/', '/arcade/%2e%2e/wallet/', '/\\bad', '\t//bad', 'wallet/send/', '../../wallet/',
            'http://localhost:8000/wallet/send/', 'http://localhost:8000/arcade/elsewhere/../../wallet/', '/arcade/elsewhere/fill/', '/arcade/over/y/', 'data:text/html,x', '/\t/bad',
        ):
            self.assertIsNone(to(bad), bad)

    def test_what_scripts_read(self):
        found = self.html('<div data-spin="/settings/" data-csrf="theirs" data-get="/arcade/lucky/1/api/state/" data-up="../../wallet/" data-coin="Spark" data-http="http://localhost:8000/wallet/">')
        self.assertEqual(found, '<div data-spin="" data-csrf="TOKEN" data-get="/arcade/over/x/arcade/lucky/1/api/state/" data-up="" data-coin="Spark" data-http=""></div>')
        data = clean.clean_data({'urls': ['/settings/', '/arcade/a/'], 'card': '<b onclick=x>1</b><script>2</script>', 'n': 1, 'words': 'a < b'}, self.links, 'T')
        self.assertEqual(data, {'urls': ['', '/arcade/over/x/arcade/a/'], 'card': '<b>1</b>', 'n': 1, 'words': 'a < b'})

    def test_only_our_own_scripts_by_name(self):
        text = '<script src="/static/js/lucky.js?v=1"></script><script src="//bad/static/js/lucky.js"></script><script src="/static/js/../x.js"></script><script src="/static/js/site.js"></script>'
        self.assertEqual(clean.clean_html(text, self.links, 'T'), ('', ['lucky.js']))

    def test_forms_only_reach_the_other_copy(self):
        for own in ('http://localhost:8000/arcade/elsewhere/pay/', 'http://localhost:8000/arcade/', '/explorer/tx/ab/', '/wallet/send/x', 'https://bad/'):
            self.assertNotIn(own.removeprefix('http://localhost:8000'), self.html(f'<form method="post" action="{own}"><button>Look</button></form>'))
        self.assertIn('action="/arcade/over/x/arcade/a/"', self.html('<form action="/arcade/a/">'))

    def test_boxes_stay_closed(self):
        self.assertEqual(self.html('</div></main><div><p>a</div>b</section>'), '<div><p>a</p></div>b')
        self.assertEqual(self.html('<form><input name="csrfmiddlewaretoken" value="theirs">'),
                         '<form action="" method="get"><input type="hidden" name="csrfmiddlewaretoken" value="TOKEN"></form>')


class OverCase(GuestCase):
    """The game's copy has no address. Every question goes through the texts that would travel."""

    def setUp(self):
        super().setUp()
        self.enterContext(self.settings(PUBLIC_SITE_URL='', EVRLIGHT_RELAYS=['ws://127.0.0.1:1']))
        self.site = shared_swaps._site()
        self.door, self.asked, self.came_from = f'/arcade/over/{self.site}', [], OTHER
        self.enterContext(patch('Lucky.over._ask', self.ask_over))
        SharedGame.objects.filter(pk=self.game.pk).update(url=letters.NOSTR + self.site)

    def ask_over(self, site, asked):
        self.assertEqual(site, self.site)
        self.asked.append(asked)
        return json.loads(json.dumps(over.answer(self.came_from, json.loads(json.dumps(asked)))))

    def get(self, path, **more):
        return self.home.get(self.door + path, **more)

    def post(self, path, data=None, **more):
        return self.home.post(self.door + path, data or {}, **more)

    def go_in(self):
        text = self.game_pass()
        page = self.post('/arcade/guest/', {'pass': text})
        self.assertContains(page, 'Play here as a guest?')
        self.assertContains(page, f'action="{self.door}/arcade/guest/in/"')
        return self.post('/arcade/guest/in/', {'pass': text})


class PlayTests(OverCase):
    def test_into_quibloom(self):
        page = self.home.get(self.where())
        self.assertContains(page, 'a copy without a web address')
        self.assertContains(page, f'action="{self.door}/arcade/guest/"')
        self.assertRedirects(self.go_in(), f'{self.door}/arcade/quibloom/{self.garden.pk}/', fetch_redirect_response=False)
        guest = Guest.objects.get(address='ben')
        page = self.get(f'/arcade/quibloom/{self.garden.pk}/')
        self.assertContains(page, 'You play here as a guest')
        self.assertContains(page, 'Never type a password')
        self.assertContains(page, f'src="{self.door}/arcade/quibloom/{self.garden.pk}/frame/"')
        self.assertContains(page, f'data-wallet="{self.door}/arcade/quibloom/{self.garden.pk}/wallet/"')
        self.assertContains(page, 'js/quibloom-page.js')
        policy = page.headers['Content-Security-Policy']
        nonce = re.search("nonce-([^']+)'", policy)[1]
        for script in re.findall('<script[^>]*>', page.content.decode()):
            self.assertIn(nonce, script)
        # What this browser gets never holds the session of the other copy.
        self.assertNotIn(self.home.session[over.SESSION_KEY][self.site]['sessionid'], page.content.decode() + str(page.cookies))
        self.assertNotEqual(guest.user, self.ben)
        self.assertEqual(self.home.get('/wallet/').wsgi_request.user, self.ben)

    def test_the_game_asks(self):
        self.go_in()
        frame = self.get(f'/arcade/quibloom/{self.garden.pk}/frame/')
        self.assertContains(frame, 'arcade/over/')
        before = len(self.asked)
        state = self.get(f'/arcade/quibloom/{self.garden.pk}/api/state/', headers={'accept': 'application/json'})
        self.assertEqual(state.status_code, 200)
        self.assertIn('state', state.json())
        told = self.home.post(f'{self.door}/arcade/quibloom/{self.garden.pk}/api/act/', '{"nonsense": 1}', content_type='application/json')
        self.assertLess(told.status_code, 500)
        self.assertEqual(self.asked[-1]['body'], '{"nonsense": 1}')
        self.assertEqual(len(self.asked), before + 2)

    def test_filling_the_guest_wallet_and_going_home(self):
        self.go_in()
        page = self.get('/arcade/guest/wallet/')
        self.assertContains(page, f'action="{self.door}/arcade/guest/ask/"')
        gone = self.post('/arcade/guest/ask/', {'coin': 'EVR', 'amount': '10'})
        self.assertTrue(gone.headers['Location'].startswith('/arcade/elsewhere/fill/?letter='), gone.headers)
        paid = self.agree(parse_qs(urlsplit(gone.headers['Location']).query)['letter'][0])
        self.assertTrue(paid.headers['Location'].startswith(f'{self.door}/arcade/guest/filled/?txid='), paid.headers)
        self.assertContains(self.home.get(paid.headers['Location'], follow=True), 'It is on the way')
        self.assertIn('a copy without a web address', ChainAction.objects.get(kind='arcade_fill').summary)
        self.post('/arcade/guest/home/', {'coin': 'EVR', 'amount': '5'})
        self.assertEqual(ChainAction.objects.get(kind='guest_home').user, Guest.objects.get().user)

    def test_a_password_stays_here(self):
        self.go_in()
        self.post('/arcade/guest/ask/', {'amount': '10', 'confirm_password': 'secret', 'new_Password1': 'secret'})
        self.assertNotIn('secret', json.dumps(self.asked))

    def test_when_it_does_not_answer(self):
        self.go_in()
        with patch('Lucky.over._ask', side_effect=over.NoAnswer):
            page = self.get(f'/arcade/quibloom/{self.garden.pk}/')
            self.assertContains(page, 'answer', status_code=504)
            self.assertContains(self.post('/arcade/guest/home/', {'amount': '1'}), 'may have arrived', status_code=504)
            told = self.get(f'/arcade/quibloom/{self.garden.pk}/api/state/', headers={'accept': 'application/json'})
        self.assertEqual((told.status_code, told.headers['Content-Type']), (504, 'application/json'))

    def test_nonsense_from_the_other_copy(self):
        for told in (
            [], {}, {'status': 'x'}, {'status': 200}, {'status': 200, 'json': '{'}, {'status': 200, 'json': '[' * 9000}, {'status': 302, 'to': 'https://bad/'},
            {'status': 302, 'to': '/wallet'}, {'status': 200, 'png': 'PGI+'}, {'status': 200, 'main': 5}, {'status': 200, 'cookies': []},
            {'status': 200, 'main': 'a', 'css': [5, '../x.css']}, {'status': 200, 'main': '<b>', 'title': 7, 'cookies': {'sessionid': 5, 'x': 'y'}},
        ):
            with patch('Lucky.over._ask', return_value=told):
                page = self.get('/arcade/lucky/1/')
            self.assertIn(page.status_code, (200, 404, 502), told)
            self.assertNotIn('Location', page.headers)

    def test_who_can_look(self):
        url = f'{self.door}/arcade/'
        self.home.logout()
        self.assertIn('login', self.home.get(url).headers['Location'])
        for path in ('/wallet/', '/arcade/admin/', '/arcade/elsewhere/fill/', '/arcade/quibloom/manage/', '/arcade/over/x/'):
            self.home.force_login(self.ben)
            self.assertEqual(self.get(path).status_code, 404, path)


class CasinoTests(OverCase):
    def test_buying_chips(self):
        SharedCasino.objects.update(url=letters.NOSTR + self.site)
        page = self.home.get(reverse('casino_elsewhere', args=[self.casino.pk]))
        guest_in = f'/arcade/lucky/{self.house.pk}/guest/'
        self.assertContains(page, f'action="{self.door}{guest_in}"')
        text = self.pass_()
        self.assertContains(self.post(guest_in, {'pass': text}), 'Play here as a guest?')
        self.assertRedirects(self.post(f'{guest_in}in/', {'pass': text}), f'{self.door}/arcade/lucky/{self.house.pk}/', fetch_redirect_response=False)
        self.assertContains(self.get(f'/arcade/lucky/{self.house.pk}/'), 'iframe')
        frame = self.get(f'/arcade/lucky/{self.house.pk}/app/')
        self.assertContains(frame, f'{self.door}/arcade/lucky/{self.house.pk}/api/floor/')
        self.assertContains(self.get(f'/arcade/lucky/{self.house.pk}/pages/'), 'You play here as a guest from')
        confirm_adult(Guest.objects.get().user)
        floor = self.get(f'/arcade/lucky/{self.house.pk}/api/floor/', headers={'accept': 'application/json'}).json()
        self.assertEqual((floor['is_adult'], floor['guest_from']), (True, HOME))
        gone = self.post(f'/arcade/lucky/{self.house.pk}/cashier/buy/', {'amount': '100'}).headers['Location']
        self.assertTrue(gone.startswith('/arcade/elsewhere/pay/?bill='), gone)
        paid = self.home.post(reverse('casino_elsewhere_pay'), {'bill': parse_qs(urlsplit(gone).query)['bill'][0], 'confirm_password': PASSWORD})
        self.assertTrue(paid.headers['Location'].startswith(f'{self.door}/arcade/lucky/guest/paid/'), paid.headers)
        ChainAction.objects.filter(kind='casino_elsewhere').update(txid='f' * 64)  # two sites have a database each
        self.assertRedirects(self.home.get(paid.headers['Location']), f'{self.door}/arcade/lucky/{self.house.pk}/cashier/', fetch_redirect_response=False)
        self.confirm()
        self.assertContains(self.get(f'/arcade/lucky/{self.house.pk}/cashier/'), 'js/lucky-cashier.js')
        self.assertEqual(self.seat(self.house, Guest.objects.get().user).balance_sats, 100 * 10 ** 8)


class AnswerTests(OverCase):
    """The copy with the game, asked by somebody who made up the request."""

    def request(self, path='/arcade/', **changes):
        return {'method': 'GET', 'path': path, 'query': '', 'type': '', 'body': '', 'cookies': {}, **changes}

    def test_only_games(self):
        self.assertIn('main', over.answer(OTHER, self.request(f'/arcade/quibloom/{self.garden.pk}/quibs/')))
        for path in ('/', '/admin/', '/wallet/', '/settings/', '/user/login/', '/arcade/admin/', '/arcade/quibloom/manage/', '/arcade/../admin/', '/arcade//', '/arcade/elsewhere/fill/', '/arcade/over/a/b'):
            self.assertEqual(over.answer(OTHER, self.request(path)), {'status': 400}, path)
        for wrong in (None, [], {}, self.request(method='PUT'), self.request(cookies={'a': 'b'}), self.request(cookies={'sessionid': 'a; b=c'}),
                      self.request(query='a\r\nb'), self.request(extra=1), self.request(body='a' * 50_000), self.request(type='multipart/form-data')):
            self.assertEqual(over.answer(OTHER, wrong), {'status': 400})

    def test_an_account_of_this_site_is_not_for_strangers(self):
        self.home.force_login(self.ben)
        found = over.answer(OTHER, self.request(f'/arcade/quibloom/{self.garden.pk}/', cookies={'sessionid': self.home.cookies['sessionid'].value}))
        self.assertEqual(found['status'], 403)

    def test_a_guest_belongs_to_the_site_they_came_through(self):
        self.go_in()
        path = f'/arcade/quibloom/{self.garden.pk}/'
        cookies = self.home.session[over.SESSION_KEY][self.site]
        self.assertEqual(over.answer(OTHER, self.request(path, cookies=cookies))['status'], 200)
        self.assertEqual(over.answer('d' * 64, self.request(path, cookies=cookies))['status'], 403)
        # Nor in a browser.
        self.there.cookies['sessionid'] = cookies['sessionid']
        self.assertEqual(self.there.get(path).status_code, 403)

    def test_a_pass_for_another_copy(self):
        for to in ('', 'nostr:' + 'e' * 64, 'https://else.example'):
            page = self.post('/arcade/guest/in/', {'pass': self.game_pass(to=to)})
            self.assertEqual(page.status_code, 400, to)
        self.assertFalse(Guest.objects.exists())


class NoteTests(OverCase):
    def note(self):
        events, _arrived = shared_games.own_events()
        return events[0]

    def test_a_copy_without_an_address_says_that_guests_can_come(self):
        event = self.note()
        self.assertIn(shared_games.GUESTS_OVER, event['tags'])
        self.assertNotIn(shared_games.TAKES_GUESTS, event['tags'])
        self.assertEqual(json.loads(event['content'])['url'], '')
        SharedGame.objects.all().delete()
        with patch('DeFi.shared_swaps._site', return_value='d' * 64), patch('Casino.shared_games._coin_exists', return_value=True):
            shared_games.remember([event])
        game = SharedGame.objects.get(kind=SharedGame.QUIBLOOM)
        self.assertEqual((game.url, game.takes_guests), (letters.NOSTR + self.site, True))
        SharedGame.objects.all().delete()
        old = {**event, 'tags': [tag for tag in event['tags'] if tag[0] != 'guests']}
        with patch('DeFi.shared_swaps._site', return_value='d' * 64), patch('Casino.shared_games._coin_exists', return_value=True):
            shared_games.remember([old])
        game = SharedGame.objects.get(kind=SharedGame.QUIBLOOM)
        self.assertEqual((game.url, game.takes_guests), ('', False))

    def test_places(self):
        place = 'nostr:' + 'a' * 64
        self.assertEqual(letters.clean_place(place), place)
        for bad in ('nostr:a', 'nostr:' + 'g' * 64, place + '/', 'http://a.example', None):
            self.assertFalse(letters.clean_place(bad))
        self.assertEqual(letters.own_place(), letters.NOSTR + self.site)
        with self.settings(PUBLIC_SITE_URL='https://a.example'):
            self.assertEqual(letters.own_place(), 'https://a.example')
        with self.settings(EVRLIGHT_RELAYS=[]):
            self.assertEqual(letters.own_place(), '')
