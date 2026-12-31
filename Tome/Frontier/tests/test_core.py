from django.urls import reverse

from Frontier import residents
from Frontier.models import BERRY, COIN, Line
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, plain, read_sats, take_turn


class CoreTests(TownCase):
    def test_moving(self):
        ann, bob = self.player(coin=5), self.player()
        with take_turn(self.land, ann) as turn:
            turn.move(turn.me, bob.owner, COIN, 2 * SATS)
            turn.note('gift')
        self.assertEqual((self.has(ann), self.has(bob)), (3 * SATS, 2 * SATS))
        with self.assertRaisesMessage(TownError, 'You have only 3 Spark here, and this takes 4.'), take_turn(self.land, ann) as turn:
            turn.move(turn.me, bob.owner, COIN, 4 * SATS)
        self.assertEqual(self.has(ann), 3 * SATS)

    def test_a_move_without_a_note_is_undone(self):
        ann = self.player(coin=5)
        with self.assertRaises(AssertionError), take_turn(self.land, ann) as turn:
            turn.move(turn.me, 'chest', COIN, 1)
        self.assertEqual(self.has(ann), 5 * SATS)
        self.assertEqual(Line.objects.filter(source=ann.owner).count(), 0)

    def test_amounts(self):
        self.assertEqual((read_sats('0.00000001'), read_sats(2.5), plain(250_000_000), plain(0)), (1, 250_000_000, '2.5', '0'))
        for wrong in ('0', '-1', 'x', None, 'nan', 'inf', '0.000000001', '1e30', {}):
            with self.assertRaises(TownError):
                read_sats(wrong)

    def test_the_api(self):
        ann = self.player(helper=True, coin=3)
        quib = self.quib(ann)
        url = reverse('frontier_state', args=[self.land.pk])
        self.assertIsNone(self.client.get(url).json()['me'])
        self.client.force_login(ann.user)
        me = self.client.get(url).json()['me']
        self.assertEqual((me['purse'][COIN], me['purse'][BERRY], len(me['residents'])), ('3', '0', 2))
        self.assertEqual((me['residents'][0]['is_helper'], me['residents'][1]['id']), (True, quib.pk))
        self.assertEqual(self.client.get(me['residents'][1]['picture'])['Content-Type'], 'image/png')
        act = reverse('frontier_act', args=[self.land.pk])
        self.assertFalse(self.client.post(act, {'do': 'nothing'}, content_type='application/json').json()['ok'])
        self.assertEqual(self.client.post(act, [], content_type='application/json').status_code, 400)

    def test_whose_quib(self):
        ann, bob = self.player(), self.player()
        quib = self.quib(ann)
        with take_turn(self.land, bob) as turn, self.assertRaises(TownError):
            residents.mine_idle(turn, {'resident': quib.pk})
