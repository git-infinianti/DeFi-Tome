"""Players of one copy of the site at a casino of another. Both sites are this one, which only sees the network stand-in."""
import json
import re
import time
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from Casino.limits import confirm_adult
from DeFi import shared_swaps
from Lightning import nostr
from Practice.actions import fail_action
from Practice.chain import EVR, Party, to_sats
from Practice.models import ChainAction
from Wallet.rpc import TRANSACTION_ABSENT, TRANSACTION_FOUND

from . import bank, elsewhere, guests, letters
from .models import Bill, Guest, House, SharedCasino, Transfer
from .tests_bank import CHIP, MachineCase
from .tests_cashier import PASSWORD

HOST = 'https://casino.example'
HOME = 'http://testserver'


class Signer:
    """Signs with a key and believes only what the key of these tests signed."""

    def signmessagewithprivkey(self, wif, text):
        return f'{hash(text)} by {wif}'

    def verifymessage(self, _address, proof, text):
        return proof == f'{hash(text)} by key'


@override_settings(PUBLIC_SITE_URL=HOST, EVRLIGHT_RELAYS=['wss://relay.invalid'])
class ElsewhereCase(MachineCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        self.found = TRANSACTION_FOUND
        for target, stand_in in {
            'Lucky.letters.RPC': Signer(), 'Lucky.elsewhere.shared_swaps.RPC': Signer(), 'Lucky.letters.ADDRESS': re.compile('.{3,40}'),
            'Lucky.guests.lookup_transaction': lambda txid: self.found, 'Lucky.guests.call': self.node, 'Lucky.guests.spendable_outputs': self.outputs,
            'Lucky.elsewhere.user_party': lambda user: Party({user.username: 'key'}, user.username),
        }.items():
            self.enterContext(patch(target, stand_in))
        self.ben.set_password(PASSWORD)
        self.ben.save()
        self.ledger['ben', EVR] = to_sats(50)
        self.home, self.there = Client(), Client()
        self.home.force_login(self.ben)
        self.casino = SharedCasino.objects.create(
            site='a' * 64, number=self.house.pk, network_mode='testnet', title=self.house.title, url=HOST, pot=self.house.pot.address,
            coin=CHIP, coin_name='Chip', games=9, jackpot=1, chip_price='0.01', seen_at=timezone.now(),
        )

    def node(self, method, value):
        if method == 'getrawtransaction':
            return value
        built = self.signed[value]
        outputs = [{'value': 0, 'scriptPubKey': {'type': 'nulldata', 'hex': f'6a20{built.note}'}}]
        for _sender, to, coin, sats, *_rest in built.moves:
            amount = Decimal(sats) / 10 ** 8
            script = {'type': 'pubkeyhash', 'addresses': [to]} if coin == EVR else {
                'type': 'transfer_asset', 'addresses': [to], 'asset': {'name': coin, 'amount': amount}}
            outputs.append({'value': amount if coin == EVR else 0, 'scriptPubKey': script})
        return {'vout': outputs}

    # ---------- What the browser of a player does ----------

    def pass_(self, **changes):
        page = self.home.get(reverse('casino_elsewhere', args=[self.casino.pk]))
        text = re.search('name="pass" value="([^"]+)"', page.content.decode())[1]
        if not changes:
            return text
        content = letters.read('pass', text, guests.PASS_FIELDS, lambda one: one['address'])
        return letters.sign('pass', {**content, **changes}, 'key')

    def go(self, text=None):
        return self.there.post(reverse('lucky_guest_in', args=[self.house.pk]), {'pass': text or self.pass_()})

    def arrive(self):
        self.assertRedirects(self.go(), reverse('lucky', args=[self.house.pk]), fetch_redirect_response=False)
        self.guest = Guest.objects.get()
        confirm_adult(self.guest.user)

    def ask(self, name='lucky_buy', **data):
        """The bill that the casino writes, as the address on the home site to which it sends the browser."""
        url = self.there.post(reverse(name, args=[self.house.pk]), data).headers['Location']
        self.assertTrue(url.startswith(f'{HOME}/arcade/elsewhere/pay/?bill='), url)
        return url.removeprefix(HOME)

    def pay(self, url):
        """Pay at home. Returns where the browser goes to tell the casino."""
        self.assertContains(self.home.get(url), 'You pay')
        response = self.home.post(reverse('casino_elsewhere_pay'), {
            'bill': parse_qs(urlsplit(url).query)['bill'][0], 'confirm_password': PASSWORD,
        })
        self.assertEqual(response.status_code, 302, response.content)
        self.assertTrue(response.headers['Location'].startswith(HOST), response.headers['Location'])
        # The two sites have a database each, and here there is only one.
        ChainAction.objects.filter(kind=elsewhere.KIND, txid__startswith='0').update(txid=f'{ChainAction.objects.count():f>64}')
        return response.headers['Location'].removeprefix(HOST)

    def bring_in(self, name='lucky_buy', **data):
        back = self.pay(self.ask(name, **data))
        self.assertEqual(self.there.get(back).status_code, 302)
        self.confirm()
        return back

    def at_seat(self):
        return self.seat(self.house, self.guest.user)

    def purse(self):
        return self.at_seat().purses.get(coin=EVR).balance_sats

    def said(self, name='lucky_cashier'):
        return self.there.get(reverse(name, args=[self.house.pk]))


class ComingInTests(ElsewhereCase):
    def test_an_account_for_an_address(self):
        response = self.there.post(reverse('lucky_guest', args=[self.house.pk]), {'pass': self.pass_()})
        self.assertContains(response, 'Play here as a guest?')
        self.assertContains(response, HOME)
        self.assertFalse(Guest.objects.exists())
        self.arrive()
        self.assertEqual((self.guest.address, self.guest.home), ('ben', HOME))
        self.assertFalse(self.guest.user.has_usable_password())
        self.assertContains(self.said('lucky_pages'), 'You play here as a guest from')
        # Later they are the same guest again.
        self.arrive()

    def test_passes_that_do_not_count(self):
        now = int(time.time() * 1000)
        for changes in ({'to': 'https://other.example'}, {'house': 999}, {'network': 'mainnet'}, {'at': now - 11 * 60_000}, {'at': now + 600_000},
                        {'at': 'x'}, {'home': 'javascript:alert(1)'}, {'home': f'{HOME}/path'}, {'more': 1}):
            self.assertEqual(self.go(self.pass_(**changes)).status_code, 400, changes)
        text = self.pass_()
        content = letters.read('pass', text, guests.PASS_FIELDS, lambda one: one['address'])
        for bad in (letters.sign('pass', content, 'stranger'), letters.sign('bill', content, 'key'), text[:-8], 'x', ''):
            self.assertEqual(self.go(bad or 'é').status_code, 400)
        self.assertFalse(Guest.objects.exists())
        self.assertEqual(self.go(text).status_code, 302)
        self.assertContains(self.go(text), 'used already', status_code=400)

    def test_nobody_is_sent_in_by_another_page(self):
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(strict.post(reverse('lucky_guest', args=[self.house.pk]), {'pass': self.pass_()}).status_code, 200)
        self.assertEqual(strict.post(reverse('lucky_guest_in', args=[self.house.pk]), {'pass': self.pass_()}).status_code, 403)

    def test_a_name_that_is_taken(self):
        type(self.ben).objects.create_user('Guest_bhyfKrY8')
        self.go(self.pass_(address='mfWxJ45yp2SFn7UciZyNpvDKrzbhyfKrY8'))
        self.assertEqual(Guest.objects.get().user.username, 'guest_mfWxJ45yp2SFn7UciZyNpvDKrzbhyfKrY8')

    def test_only_the_games(self):
        self.arrive()
        for url in ('/', '/user/settings/', '/arcade/quibloom/manage/', '/arcade/elsewhere/pay/', '/admin/'):
            self.assertRedirects(self.there.get(url), reverse('lucky', args=[self.house.pk]), fetch_redirect_response=False)
        self.assertContains(self.said('lucky'), 'As a guest you can only use the games here')
        for name in ('lucky', 'lucky_cashier'):
            self.assertEqual(self.said(name).status_code, 200)
        self.assertEqual(self.there.get(reverse('dec_poker_lobby')).status_code, 200)

    def test_the_age_is_asked_here_too(self):
        self.go()
        response = self.there.post(reverse('lucky_buy', args=[self.house.pk]), {'amount': '10'})
        self.assertFalse(Bill.objects.exists())
        self.assertNotIn('/arcade/elsewhere/', response.headers.get('Location', ''))


class PayingTests(ElsewhereCase):
    def setUp(self):
        super().setUp()
        self.arrive()

    def test_buying_playing_and_moving_out(self):
        self.house.refresh_from_db()
        bank_, till = self.house.bank_sats, self.house.till_sats
        back = self.bring_in(amount='1000')
        self.house.refresh_from_db()
        self.assertEqual(self.at_seat().balance_sats, to_sats(1000))
        self.assertEqual((bank_ - self.house.bank_sats, self.house.till_sats - till), (to_sats(1000), to_sats(8)))
        self.assertEqual(self.purse(), to_sats('0.1'))
        self.check_books(self.house)
        # Telling it again changes nothing.
        self.there.get(back)
        self.confirm()
        self.assertEqual((self.at_seat().balance_sats, Transfer.objects.filter(kind='buy', seat=self.at_seat()).count()), (to_sats(1000), 1))

        self.spin(self.house, user=self.guest.user)
        left, had = self.at_seat().balance_sats, self.ledger['ben', EVR]
        self.there.post(reverse('lucky_cash_out', args=[self.house.pk]), {'coin': CHIP})
        self.confirm()
        self.assertEqual((self.ledger['ben', CHIP], self.at_seat().balance_sats, self.ledger['ben', EVR]), (left, 0, had))
        self.assertEqual(self.payers[-1], self.house.till.address)
        self.assertLess(self.purse(), to_sats('0.1'))
        self.check_books(self.house)

        # What was set aside can leave too, but for the fee of that payment.
        rest, fee = bank.most_out(self.at_seat(), EVR), guests.fee_for(self.house, EVR)
        self.assertGreater(fee, 0)
        self.there.post(reverse('lucky_cash_out', args=[self.house.pk]), {'coin': EVR})
        self.confirm()
        self.assertEqual(self.ledger['ben', EVR] - had, to_sats(rest))
        self.check_books(self.house)

    def test_a_payment_out_that_never_happened(self):
        self.bring_in(amount='1000')
        before = self.at_seat().balance_sats, self.purse()
        for coin in (CHIP, EVR):
            transfer = bank.cash_out(self.house, self.guest.user, None, coin)
            self.assertNotEqual((self.at_seat().balance_sats, self.purse()), before)
            fail_action(transfer.action, 'no')
            self.assertEqual((self.at_seat().balance_sats, self.purse()), before)
        for coin in (CHIP, EVR):
            bank.cash_out(self.house, self.guest.user, None, coin)
            self.confirm()

    def test_nothing_set_aside(self):
        with patch.object(guests, 'KEPT_FOR_FEES', Decimal(0)):
            self.bring_in(amount='1000')
        self.assertContains(self.said(), 'you have less than that set aside here')
        with self.assertRaisesMessage(Exception, 'Taking this out costs a network fee'):
            bank.cash_out(self.house, self.guest.user)
        self.assertEqual(self.at_seat().balance_sats, to_sats(1000))
        self.bring_in('lucky_guest_fees')
        self.assertEqual(self.purse(), to_sats('0.1'))
        self.assertContains(self.said(), 'set aside for network fees')

    def test_bringing_chips(self):
        self.ledger['ben', CHIP], had = to_sats(70), self.ledger[self.house.pot.address, CHIP]
        self.bring_in('lucky_bring', amount='70')
        self.assertEqual((self.at_seat().balance_sats, self.ledger[self.house.pot.address, CHIP] - had), (to_sats(70), to_sats(70)))
        self.assertEqual(self.ledger['ben', CHIP], 0)

    def test_a_bill_is_paid_once(self):
        url = self.ask(amount='1000')
        self.pay(url)
        spent = self.ledger['ben', EVR]
        self.assertTrue(self.home.get(url).headers['Location'].startswith(HOST))
        self.home.post(reverse('casino_elsewhere_pay'), {'bill': parse_qs(urlsplit(url).query)['bill'][0], 'confirm_password': PASSWORD})
        self.assertEqual(self.ledger['ben', EVR], spent)
        self.assertContains(self.home.get(reverse('casino_elsewhere', args=[self.casino.pk])), 'Tell the casino again')

    def test_it_needs_the_password(self):
        url = self.ask(amount='1000')
        had = self.ledger['ben', EVR]
        response = self.home.post(reverse('casino_elsewhere_pay'), {'bill': parse_qs(urlsplit(url).query)['bill'][0]})
        self.assertContains(response, 'from your wallet to Night Garden at https://casino.example')
        self.assertEqual(self.ledger['ben', EVR], had)

    def test_bills_that_are_not_paid(self):
        self.ask(amount='1000')
        bill = Bill.objects.get()
        good = letters.read('bill', guests.letter_of(bill), guests.BILL_FIELDS, lambda one: one['pot'])

        def answer(text):
            return self.home.get(reverse('casino_elsewhere_pay'), {'bill': text})
        self.assertEqual(answer(letters.sign('bill', good, 'key')).status_code, 200)
        for changes in ({'pot': 'casino-other'}, {'address': 'anna'}, {'expires': int(time.time()) - 5}, {'token': 'x'}, {'outputs': []}, {'kind': 'gift'},
                        {'outputs': [['pot', 'PRACTICE/OTHER', '1']]}, {'outputs': [['pot', EVR, '-1']]}, {'outputs': [['pot', EVR, 'NaN']]},
                        {'outputs': [['pot', EVR, 1]]}, {'outputs': {'a': 1}}, {'amount': '1e9'}, {'expires': True}):
            self.assertContains(answer(letters.sign('bill', {**good, **changes}, 'key')), 'be paid', status_code=400)
        self.assertEqual(answer(letters.sign('bill', good, 'stranger')).status_code, 400)
        self.assertEqual(answer('x').status_code, 400)

    def test_payments_that_do_not_count(self):
        back = self.pay(self.ask(amount='1000'))
        txid = parse_qs(urlsplit(back).query)['txid'][0]
        self.found = TRANSACTION_ABSENT
        self.assertContains(self.there.get(back), 'Looking for your payment')
        self.found = TRANSACTION_FOUND
        # Somebody else's payment, for another bill.
        self.ask(amount='1000')
        other = reverse('lucky_guest_paid', args=[Bill.objects.latest('pk').token])
        self.assertContains(self.there.get(f'{other}?txid={txid}'), 'not for this bill')
        built = self.signed[txid]
        moves, built.moves = built.moves, built.moves[:-1]
        self.assertContains(self.there.get(back), 'not for this bill')
        built.moves = moves
        self.assertEqual(self.there.get(reverse('lucky_guest_paid', args=['0' * 32])).status_code, 404)
        # It can be told by any browser.
        self.assertContains(Client().get(back), 'Your payment arrived')
        self.assertEqual(Transfer.objects.filter(seat=self.at_seat()).count(), 1)

    def test_a_payment_that_never_happened(self):
        back = self.pay(self.ask(amount='1000'))
        self.there.get(back)
        fail_action(ChainAction.objects.get(kind='lucky_guest'), 'no')
        self.confirm()
        self.assertEqual((self.at_seat().balance_sats, Bill.objects.get().transfer), (0, None))
        self.assertContains(self.said(), 'It did not go through')

    def test_an_old_bill_brings_what_chips_cost_now(self):
        back = self.pay(self.ask(amount='1000'))
        House.objects.update(options={**self.house.options, 'chip_price': '0.02'})
        Bill.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.there.get(back)
        self.confirm()
        self.assertEqual(self.at_seat().balance_sats, to_sats(500))

    def test_a_bank_that_ran_low_pays_later(self):
        back = self.pay(self.ask(amount='1000'))
        House.objects.update(bank_sats=to_sats(5))
        self.there.get(back)
        self.confirm()
        self.assertEqual(self.at_seat().balance_sats, 0)
        House.objects.update(bank_sats=to_sats(5000))
        bank.settle()
        self.assertEqual(self.at_seat().balance_sats, to_sats(1000))

    def test_what_is_refused(self):
        def refused(text, **data):
            count = Bill.objects.count()
            response = self.there.post(reverse('lucky_buy', args=[self.house.pk]), data, follow=True)
            self.assertContains(response, text)
            self.assertEqual(Bill.objects.count(), count)
        self.house.refresh_from_db()
        most = self.house.bank_sats // 10 ** 8 // 100
        refused('at most', amount=str(most + 1000))
        for amount in ('', '-1', 'NaN', '0.5'):
            self.there.post(reverse('lucky_buy', args=[self.house.pk]), {'amount': amount})
        self.assertFalse(Bill.objects.exists())
        for _ in range(guests.MAX_OPEN_BILLS):
            self.ask(amount='1000')
        refused('several payments', amount='1000')

    def test_the_other_network(self):
        self.bring_in(amount='1000')
        Guest.objects.update(network_mode='mainnet')
        with self.assertRaisesMessage(Exception, 'on the other network'):
            bank.cash_out(self.house, Guest.objects.get().user)

    def test_the_daily_wheel_is_not_for_guests(self):
        from . import daily
        self.assertEqual(self.there.get(reverse('dec_poker_lobby')).status_code, 200)
        wheel = getattr(self.house, 'daily_wheel', None)
        if wheel:
            self.assertIn('accounts of this site', daily.obstacle(wheel, self.guest.user)['text'])


class NoteTests(ElsewhereCase):
    def setUp(self):
        super().setUp()
        SharedCasino.objects.all().delete()
        self.key = nostr.new_key()

    def note(self, key=None, age=5, wif='key', **changes):
        """A note as another copy sends it."""
        key = key or self.key
        with patch.object(shared_swaps, 'site_key', return_value=key), patch.object(shared_swaps, '_site', return_value=nostr.public_key(key)):
            cache.clear()
            content = json.loads(elsewhere._note(self.house)['content'])
        content.update({'url': 'https://there.example', **changes})
        signed = {'site': nostr.public_key(key), **{name: content[name] for name in elsewhere.SIGNED if name != 'site'}}
        content['proof'] = Signer().signmessagewithprivkey(wif, letters._statement('note', signed))
        return nostr.make_event(key, shared_swaps.KIND_SWAP, json.dumps(content), [['t', elsewhere.TOPIC]], time.time() - age)

    def shown(self):
        return [(one.title, one.url) for one in elsewhere.open_elsewhere()]

    def test_own_casinos_are_told_about(self):
        with patch.object(shared_swaps, 'can_send', return_value=True):
            events, arrived = elsewhere.own_events()
            self.assertEqual(len(events), 1)
            note = elsewhere.parse_note(events[0]['content'])
            self.assertEqual((note['title'], note['url'], note['coin'], note['chip_price']), ('Night Garden', HOST, CHIP, '0.01'))
            self.assertEqual(len(elsewhere.own_events()[0]), 1)
            arrived({events[0]['id']})
            self.assertEqual(elsewhere.own_events()[0], [])
            cache.clear()
            with override_settings(PUBLIC_SITE_URL=''):
                # Then people come over the relays.
                note = elsewhere.parse_note(elsewhere.own_events()[0][0]['content'])
                self.assertEqual(note['url'], f'nostr:{shared_swaps._site()}')
            cache.clear()
            bank.set_paused(self.house, True)
            self.assertEqual(elsewhere.own_events()[0], [])
        elsewhere.remember(events)
        self.assertEqual(self.shown(), [])

    def test_a_casino_whose_site_has_a_new_key_stays_the_same(self):
        elsewhere.remember([self.note()])
        first = SharedCasino.objects.get()
        elsewhere.remember([self.note(nostr.new_key(), age=2, wif='somebody else')])
        self.assertEqual(SharedCasino.objects.get().site, first.site)
        moved = nostr.new_key()
        elsewhere.remember([self.note(moved, age=2)])
        casino = SharedCasino.objects.get()
        self.assertEqual((casino.pk, casino.site), (first.pk, nostr.public_key(moved)))

    def test_a_casino_is_shown_in_the_arcade_until_it_is_quiet(self):
        elsewhere.remember([self.note(jackpot='12.5')])
        self.assertEqual(self.shown(), [('Night Garden', 'https://there.example')])
        page = self.home.get(reverse('dec_poker_lobby'))
        self.assertContains(page, 'Casinos on other sites')
        self.assertContains(page, 'https://there.example')
        casino = SharedCasino.objects.get()
        page = self.home.get(reverse('casino_elsewhere', args=[casino.pk]))
        self.assertContains(page, 'That site holds your chips')
        self.assertContains(page, f'action="https://there.example/arcade/lucky/{self.house.pk}/guest/"')
        elsewhere.remember([self.note(age=2, title='New name')])
        self.assertEqual(self.shown()[0][0], 'New name')
        elsewhere.remember([self.note(age=30)])
        self.assertEqual(self.shown()[0][0], 'New name')
        SharedCasino.objects.update(seen_at=timezone.now() - timedelta(minutes=16))
        self.assertEqual(self.shown(), [])
        self.assertContains(self.home.get(reverse('casino_elsewhere', args=[casino.pk])), 'quiet for a while')

    def test_notes_that_are_not_believed(self):
        for changes in ({'wif': 'stranger'}, {'network': 'mainnet'}, {'url': 'http://there.example'}, {'url': 'https://there.example/x'}, {'url': HOST},
                        {'coin': EVR}, {'title': 'x' * 61}, {'title': 'a\u202eb'}, {'title': ''}, {'games': -1}, {'games': True}, {'jackpot': 'NaN'},
                        {'v': 2}, {'more': 1}, {'number': '1'}, {'age': -1000}):
            elsewhere.remember([self.note(**changes)])
            self.assertEqual(self.shown(), [], changes)
        # The pot of a casino can't be shown by somebody else.
        elsewhere.remember([self.note()])
        elsewhere.remember([self.note(key=nostr.new_key(), url='https://thief.example')])
        self.assertEqual(self.shown(), [('Night Garden', 'https://there.example')])

    def test_one_site_can_not_fill_the_list(self):
        with patch.object(elsewhere, 'MAX_FROM_ONE_SITE', 2):
            elsewhere.remember([self.note(number=number, pot=f'casino-of-{number}') for number in range(1, 5)])
        self.assertEqual(len(self.shown()), 2)


class LetterTests(ElsewhereCase):
    def test_addresses_of_sites(self):
        for url, clean in {
            'https://A.example/': 'https://a.example', 'https://a.example:8443': 'https://a.example:8443', 'http://a.example': None, 'https://a.example/x': None,
            'https://me@a.example': None, 'https://a.example?x': None, 'https://a.example:x': None, 'javascript:x': None, '': None, None: None,
            'https://a b.example': None, "https://a'.example": None,
        }.items():
            self.assertEqual(letters.clean_url(url), clean, url)
        self.assertEqual(letters.clean_url('http://localhost:8000', any_scheme=True), 'http://localhost:8000')
