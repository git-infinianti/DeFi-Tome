"""What the pages ask for."""
import json

from django.urls import reverse

from .models import House, Machine, Round
from .tests_bank import APPLES, BankTestCase


class ApiTests(BankTestCase):
    def setUp(self):
        super().setUp()
        self.house = self.open_house(House.FROM_WALLET, coin=APPLES, deposit='1000', min_bet='0.01', max_bet='10')
        self.give(self.house, 100)
        self.client.force_login(self.anna)

    def ask(self, what, data=None, prefix='lucky', args=None):
        url = reverse(f'{prefix}_{what}', args=[self.house.pk] if args is None else args)
        response = self.client.get(url) if data is None else self.client.post(url, json.dumps(data), content_type='application/json')
        return response.json()

    def test_a_round_from_start_to_end(self):
        before = self.ask('state')
        self.assertEqual((before['balance'], before['coin'], before['step'], before['round']), ('100', 'APPLES', '0.01', None))
        self.assertEqual(before['highest']['blackjack'], '2.25')
        answer = self.ask('start', {'game': 'thorns', 'bet': '0.01', 'choice': '3', 'word': 'mine'})
        self.assertEqual((answer['ok'], answer['round']['can'], answer['balance'], answer['book']['word']), (True, ['turn'], '99.99', 'mine'))
        round = answer['round']
        self.assertEqual(self.ask('state')['round'], round)
        answer = self.ask('move', {'round': round['id'], 'count': round['count'], 'move': 4})
        self.assertTrue(answer['ok'])
        again = self.ask('move', {'round': round['id'], 'count': round['count'], 'move': 4})
        self.assertFalse(again['ok'])
        self.assertTrue(again['problem'])

    def test_nonsense_is_refused(self):
        for data in ({}, {'game': 'x'}, {'game': 'wheel', 'bet': 'NaN'}, {'game': 'wheel', 'bet': [], 'choice': {}}, {'game': ['wheel']},
                     {'game': 'wheel', 'bet': '-1'}, {'game': 'wheel', 'bet': '0.01', 'choice': ['calm'], 'word': 'x'},
                     {'game': 'wheel', 'bet': '1e400', 'choice': 'calm', 'word': 'x'}):
            self.assertFalse(self.ask('start', data)['ok'], data)
        self.assertFalse(self.ask('move', {'round': 'x', 'count': None})['ok'])
        self.assertFalse(Round.objects.exists())

    def test_reveal(self):
        first = self.ask('start', {'game': 'wheel', 'bet': '0.01', 'choice': 'calm', 'word': 'mine'})
        after = self.ask('reveal', {})
        self.assertEqual(after['revealed']['commitment'], first['book']['commitment'])
        self.assertNotEqual(after['book']['commitment'], first['book']['commitment'])

    def test_only_for_players(self):
        self.client.logout()
        self.assertFalse(self.ask('state')['ok'])

    def test_a_slot_machine(self):
        machine = self.machine(self.house, amount=100, max_bet='0.1')
        url = f"{reverse('lucky_state', args=[self.house.pk])}?machine={machine.pk}"
        shown = self.client.get(url).json()['machine']
        self.assertEqual((shown['pool'], shown['min_bet'], shown['highest'], shown['pays_chips']), ('100', '0.01', '0.1', True))
        self.assertFalse(self.ask('start', {'game': 'lucky-lanterns', 'bet': '0.01', 'word': 'x'})['ok'])
        answer = self.ask('start', {'game': 'lucky-lanterns', 'bet': '0.01', 'word': 'x', 'machine': machine.pk})
        self.assertEqual((answer['ok'], answer['round']['paid_coin'], answer['machine']['id']), (True, 'APPLES', machine.pk))
        Machine.objects.update(status='closed')
        self.assertIsNone(self.client.get(url).json()['machine'])
