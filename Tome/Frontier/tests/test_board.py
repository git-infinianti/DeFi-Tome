from decimal import Decimal

from Frontier.certificates import interest_for
from Frontier.clock import DAY
from Frontier.models import BoardOffer, Certificate
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, take_turn
from Frontier.wharf import _statement, check_statement


class BoardCase(TownCase):
    def setUp(self):
        super().setUp()
        self.ann, self.ben = self.player('ann', coin=5000, berry=300), self.player('ben', coin=5000)

    def adds_up(self, *players):
        """What a statement would say to each of them."""
        for one in players:
            with take_turn(self.land, one) as turn:
                document, _last = _statement(turn, self.land.wares['coin'], SATS, 'x')
            self.assertTrue(check_statement(document)[0], check_statement(document)[1])


class CertificateTests(BoardCase):
    def test_interest(self):
        self.assertEqual(interest_for(1000 * SATS, 365, Decimal('7.5')), 75 * SATS)
        self.assertEqual(interest_for(365 * SATS, 30, Decimal('4.5')), int(Decimal('1.35') * SATS))

    def test_it_is_paid_when_its_time_is_over(self):
        chest = self.has('chest')
        made = self.do(self.ann, 'fix_savings', amount='1000', days=30)['result']
        interest = interest_for(1000 * SATS, 30, Decimal('4.5'))
        self.assertEqual(self.has(f'term:{made["certificate"]}'), 1000 * SATS + interest)
        self.assertEqual(self.has('chest'), chest - interest)
        with self.assertRaisesMessage(TownError, 'not over yet'):
            self.do(self.ann, 'cash_certificate', certificate=made['certificate'])
        self.wait(30 * DAY)
        before = self.has(self.ann)
        shown = self.see(self.ann)['certificates']['mine'][0]
        self.assertTrue(shown['is_over'])
        self.do(self.ann, 'cash_certificate', certificate=made['certificate'])
        self.assertEqual(self.has(self.ann) - before, 1000 * SATS + interest)
        with self.assertRaises(TownError):
            self.do(self.ann, 'cash_certificate', certificate=made['certificate'])
        self.adds_up(self.ann)

    def test_early_there_is_no_interest(self):
        chest, had = self.has('chest'), self.has(self.ann)
        number = self.do(self.ann, 'fix_savings', amount='1000', days=365)['result']['certificate']
        self.assertEqual(self.do(self.ann, 'cash_certificate', certificate=number, early=True)['result']['interest'], '0')
        self.assertEqual((self.has('chest'), self.has(self.ann)), (chest, had))

    def test_the_chest_promises_only_a_part(self):
        most = Decimal(next(one['most'] for one in self.see(self.ann)['certificates']['terms'] if one['days'] == 365))
        rich = self.player('rich', coin=int(most) + 100)
        with self.assertRaisesMessage(TownError, 'can promise interest for at most'):
            self.do(rich, 'fix_savings', amount=str(int(most) + 50), days=365)
        self.do(rich, 'fix_savings', amount=str(most), days=365)
        with self.assertRaisesMessage(TownError, 'right now'):
            self.do(self.ann, 'fix_savings', amount='4000', days=365)

    def test_what_is_refused(self):
        for typed in ({'days': 31}, {'days': '30'}, {'days': True}, {}, {'days': 30, 'amount': '-1'}, {'days': 30, 'amount': '9999999'}, {'days': 30, 'amount': '0.00000001'}):
            with self.assertRaises(TownError):
                self.do(self.ann, 'fix_savings', **{'amount': '10', **typed})

    def test_somebody_else_can_not_cash_it(self):
        number = self.do(self.ann, 'fix_savings', amount='10', days=30)['result']['certificate']
        for typed in (number, str(number), None, 1.5, 10 ** 30, float('inf'), float('nan')):
            with self.assertRaises(TownError):
                self.do(self.ben, 'cash_certificate', certificate=typed, early=True)


class GivingTests(BoardCase):
    def test_goods_and_coins(self):
        self.do(self.ann, 'give', player=self.ben.pk, what='berry', amount='12.5')
        self.do(self.ann, 'give', player=self.ben.pk, what='coin', amount='1')
        self.assertEqual((self.has(self.ben, 'berry'), self.has(self.ben)), (1250 * SATS // 100, 5001 * SATS))
        self.assertEqual(self.do(self.ann, 'look_up_player', player=self.ben.pk)['result'], {'player': self.ben.pk, 'address': '', 'guild': '', 'quibs': 0})
        self.adds_up(self.ann, self.ben)

    def test_savings_keep_what_was_put_in(self):
        self.do(self.ann, 'save', amount='1000')
        self.do(self.ann, 'give', player=self.ben.pk, what='savings', amount='400')
        ann, ben = (self.see(one)['granary']['mine'] for one in (self.ann, self.ben))
        self.assertAlmostEqual(float(ann['worth']), 600, 4)
        self.assertAlmostEqual(float(ben['worth']), 400, 4)
        self.assertAlmostEqual(float(ben['put_in']), 400, 4)
        self.do(self.ben, 'take_savings', all=True)
        self.do(self.ann, 'give', player=self.ben.pk, what='savings', all=True)
        self.assertEqual(self.see(self.ann)['granary']['mine']['worth'], '0')
        self.adds_up(self.ann, self.ben)

    def test_a_share_of_a_stall(self):
        self.do(self.ann, 'stock', good='berry', coins='4', most_goods='300')
        self.do(self.ben, 'trade', good='berry', side='buy', amount='50', least='0.01')
        self.do(self.ann, 'give', player=self.ben.pk, what='stall:berry', part=50)
        self.assertEqual(self.has(self.ann, '~stall:berry'), self.has(self.ben, '~stall:berry'))
        for one in (self.ann, self.ben):
            self.do(one, 'unstock', good='berry', part=100)
        self.adds_up(self.ann, self.ben)

    def test_a_certificate(self):
        number = self.do(self.ann, 'fix_savings', amount='100', days=30)['result']['certificate']
        self.do(self.ann, 'give', player=self.ben.pk, what='certificate', certificate=number)
        self.wait(30 * DAY)
        with self.assertRaises(TownError):
            self.do(self.ann, 'cash_certificate', certificate=number)
        self.do(self.ben, 'cash_certificate', certificate=number)
        self.assertGreater(self.has(self.ben), 5100 * SATS)

    def test_what_is_refused(self):
        other = self.player('far', land=self.open_land())
        for typed in (
            {'player': self.ann.pk}, {'player': 10 ** 9}, {'player': other.pk}, {'player': 'x'}, {'player': True}, {'player': float('nan')},
            {'what': 'quib'}, {'what': 'stall:coin'}, {'what': 'stall:berry', 'part': 10}, {'what': 'savings'}, {'what': '~granary'}, {'what': None},
            {'amount': '6000'}, {'amount': '-1'}, {'what': 'certificate', 'certificate': 1}, {'what': ['coin']},
        ):
            with self.assertRaises(TownError, msg=typed):
                self.do(self.ann, 'give', **{'player': self.ben.pk, 'what': 'coin', 'amount': '1', **typed})


class OfferTests(BoardCase):
    def test_somebody_buys_it(self):
        self.do(self.ann, 'board_offer', what='berry', amount='100', price='33')
        shown = self.see(self.ben)['board']['offers'][0]
        self.assertEqual((shown['what'], shown['amount'], shown['price'], shown['is_mine']), ('berry', '100', '33', False))
        self.do(self.ben, 'board_buy', offer=shown['id'])
        self.assertEqual((self.has(self.ann), self.has(self.ben), self.has(self.ben, 'berry')), (5033 * SATS, 4967 * SATS, 100 * SATS))
        with self.assertRaisesMessage(TownError, 'faster'):
            self.do(self.player('carl', coin=100), 'board_buy', offer=shown['id'])
        self.adds_up(self.ann, self.ben)

    def test_shares_and_certificates(self):
        self.do(self.ann, 'save', amount='1000')
        self.do(self.ann, 'stock', good='berry', coins='4', most_goods='300')
        number = self.do(self.ann, 'fix_savings', amount='100', days=90)['result']['certificate']
        self.do(self.ann, 'board_offer', what='savings', all=True, price='900')
        self.do(self.ann, 'board_offer', what='stall:berry', part=100, price='5')
        self.do(self.ann, 'board_offer', what='certificate', certificate=number, price='99')
        with self.assertRaisesMessage(TownError, 'on the board already'):
            self.do(self.ann, 'board_offer', what='certificate', certificate=number, price='98')
        offers = self.see(self.ben)['board']['offers']
        self.assertEqual({one['what'] for one in offers}, {'savings', 'stall:berry', 'certificate'})
        for one in offers:
            self.do(self.ben, 'board_buy', offer=one['id'])
        self.assertEqual(Certificate.objects.get(pk=number).holder, self.ben)
        self.assertGreater(float(self.see(self.ben)['granary']['mine']['worth']), 999)
        self.assertEqual(self.see(self.ben)['board']['offers'], [])
        self.adds_up(self.ann, self.ben)

    def test_an_offer_without_the_thing_is_not_shown_and_not_sold(self):
        number = self.do(self.ann, 'board_offer', what='berry', amount='300', price='33')['result']['offer']
        self.do(self.ann, 'give', player=self.ben.pk, what='berry', amount='1')
        self.assertEqual(self.see(self.ben)['board']['offers'], [])
        with self.assertRaisesMessage(TownError, 'doesn\'t have that'):
            self.do(self.ben, 'board_buy', offer=number)
        self.assertEqual(self.has(self.ben), 5000 * SATS)

    def test_only_the_owner_takes_it_down(self):
        number = self.do(self.ann, 'board_offer', what='berry', amount='3', price='33')['result']['offer']
        with self.assertRaises(TownError):
            self.do(self.ben, 'board_end', offer=number)
        with self.assertRaisesMessage(TownError, 'your own'):
            self.do(self.ann, 'board_buy', offer=number)
        self.do(self.ann, 'board_end', offer=number)
        self.assertEqual(BoardOffer.objects.get(pk=number).status, BoardOffer.ENDED)

    def test_ten_at_once(self):
        for _ in range(10):
            self.do(self.ann, 'board_offer', what='berry', amount='30', price='1')
        with self.assertRaisesMessage(TownError, '10 offers'):
            self.do(self.ann, 'board_offer', what='berry', amount='30', price='1')
        with self.assertRaises(TownError):
            self.do(self.ann, 'board_offer', what='coin', amount='30', price='1')


class AddressTests(TownCase):
    """Players know each other by their public address, whose last characters the board shows."""
    ANN, BEN = 'EQkqMYTWa2vxzmV7HN6nAPR5s1Lb4u3c9Z', 'EbQ4tYp1Rkz8NvW5mH2cXsJ7uLd3AaF6e9'

    def setUp(self):
        super().setUp()
        from unittest.mock import patch
        addresses = iter((self.ANN, self.BEN, 'E' + 'x' * 21 + self.BEN[-12:]))
        with patch('Frontier.wharf.home_of', lambda user: next(addresses)):
            self.ann, self.ben = self.player('ann', coin=100), self.player('ben', coin=100)

    def test_offers_show_the_address(self):
        self.give(self.ann, berry=10)
        self.do(self.ann, 'board_offer', what='berry', amount='5', price='6')
        board = self.see(self.ben)['board']
        self.assertEqual((board['offers'][0]['address'], board['address']), (self.ANN, self.BEN))

    def test_giving_by_the_end_of_an_address(self):
        who = self.do(self.ann, 'look_up_player', player=self.BEN[-12:])['result']
        self.assertEqual((who['player'], who['address']), (self.ben.pk, self.BEN))
        got = self.do(self.ann, 'give', player=self.BEN[-12:], what='coin', amount='7')['result']
        self.assertEqual(got, {'player': self.ben.pk, 'address': self.BEN})
        self.assertEqual(self.has(self.ben), 107 * SATS)
        self.do(self.ann, 'give', player=self.BEN, what='coin', amount='1')
        self.assertEqual(self.has(self.ben), 108 * SATS)

    def test_what_is_not_enough(self):
        with self.assertRaisesMessage(TownError, 'at least the last 12 characters'):
            self.do(self.ann, 'look_up_player', player=self.BEN[-6:])
        with self.assertRaisesMessage(TownError, 'Nobody in this town'):
            self.do(self.ann, 'look_up_player', player='Ezzzzzzzzzzzzzzz')
        with self.assertRaisesMessage(TownError, 'That is you'):
            self.do(self.ann, 'look_up_player', player=self.ANN[-12:])
        from unittest.mock import patch
        with patch('Frontier.wharf.home_of', lambda user: 'E' + 'x' * 21 + self.BEN[-12:]):
            self.player('cat')
        with self.assertRaisesMessage(TownError, 'Type all of it'):
            self.do(self.ann, 'look_up_player', player=self.BEN[-12:])
        self.assertEqual(self.do(self.ann, 'look_up_player', player=self.BEN)['result']['player'], self.ben.pk)

    def test_numbers_still_work(self):
        self.assertEqual(self.do(self.ann, 'look_up_player', player=self.ben.pk)['result']['address'], self.BEN)
