"""The casino as an app: its pages, and what the game asks besides the rounds."""
import json
import os

from django.conf import settings
from django.urls import reverse

from Casino.limits import confirm_adult, is_adult, take_break
from Casino.models import PlayerSettings
from Poker import engine, services
from Poker.models import PokerTable

from . import daily
from .games import GAMES
from .models import DailySpin, House, Machine
from .tests_daily import DailyCase
from .tests_holdem import HoldemTestCase


class Asking:
    def ask(self, what, data=None, *more, status=200, query=''):
        url = reverse(f'lucky_app_{what}', args=[self.house.pk, *more]) + query
        response = self.client.get(url) if data is None else self.client.post(url, json.dumps(data), content_type='application/json')
        self.assertEqual(response.status_code, status, response.content)
        return response.json()


class FloorTests(Asking, HoldemTestCase):
    def test_the_page_and_the_game_in_it(self):
        response = self.client.get(reverse('lucky', args=[self.house.pk]), {'at': 'machine-3'})
        self.assertContains(response, f'{reverse("lucky_frame", args=[self.house.pk])}?at=machine-3')
        self.assertNotContains(self.client.get(reverse('lucky', args=[self.house.pk]), {'at': '"><b>'}), '?at=')
        response = self.client.get(reverse('lucky_frame', args=[self.house.pk]), {'at': 'wheel'})
        self.assertEqual(response['X-Frame-Options'], 'SAMEORIGIN')
        self.assertEqual(response.context['site']['at'], 'wheel')
        for text in ('lucky/app/index.pck?v=', 'quibloom/engine.bin?v=', 'window.luckySite', '<title>Night Garden</title>'):
            self.assertContains(response, text)

    def test_the_floor_for_everyone(self):
        seats = self.house.seats.count()
        told = self.ask('floor')
        self.assertEqual((told['title'], told['is_signed_in'], told['balance'], told['open_round'], told['quib']), ('Night Garden', False, '0', None, None))
        against_the_bank = [game for game in GAMES if game.kind != 'slots']
        self.assertEqual({one['slug'] for one in told['games'] if one['machine'] is None}, {game.slug for game in against_the_bank})
        for one in told['games']:
            self.assertTrue(one['tables'] and one['how'] and one['returned'] and one['name'], one['slug'])
        self.assertFalse(told['holdem']['can_open'])
        self.assertEqual(self.house.seats.count(), seats)

    def test_machines_and_the_player(self):
        self.client.force_login(self.anna)
        machine = self.machine(self.house)
        told = self.ask('floor')
        one = next(one for one in told['games'] if one['machine'] == machine.pk)
        self.assertEqual((one['id'], one['slug'], one['pays_chips'], bool(one['rules']['reels'])), (f'machine-{machine.pk}', 'lucky-lanterns', True, True))
        self.assertEqual((told['balance'], told['is_adult'], told['is_on_break']), ('100', True, False))
        self.spin(self.house, 1, 'thorns', choice='3')
        self.assertEqual(self.ask('floor')['open_round'], {'game': 'thorns', 'name': 'Thorn Field', 'machine': None})
        Machine.objects.update(status='closed')
        self.assertFalse([one for one in self.ask('floor')['games'] if one['machine']])
        take_break(self.anna, 'day')
        told = self.ask('floor')
        self.assertEqual((told['is_on_break'], told['holdem']['can_open']), (True, False))

    def test_the_question_about_age(self):
        self.ask('adult', {}, status=401)
        self.client.force_login(self.anna)
        PlayerSettings.objects.filter(user=self.anna).delete()
        self.anna = type(self.anna).objects.get(pk=self.anna.pk)
        self.assertFalse(self.ask('floor')['is_adult'])
        self.assertTrue(self.ask('adult', {})['ok'])
        self.assertTrue(is_adult(type(self.anna).objects.get(pk=self.anna.pk)))
        self.assertTrue(self.ask('floor')['is_adult'])
        self.ask('adult', status=405)

    def test_a_paused_casino(self):
        House.objects.update(status=House.STATUS_PAUSED)
        self.assertTrue(self.ask('floor')['is_paused'])
        House.objects.update(status=House.STATUS_FAILED)
        self.assertEqual(self.client.get(reverse('lucky_app_floor', args=[self.house.pk])).status_code, 404)


class TableTests(Asking, HoldemTestCase):
    def test_a_game_from_opening_to_the_end(self):
        self.ask('tables', {'buy_in': '20', 'seat_count': 2}, status=401)
        self.client.force_login(self.anna)
        self.assertIn('at least 1 Chip', self.ask('tables', {'buy_in': 'x', 'seat_count': 2})['problem'])
        self.assertIn('seats', self.ask('tables', {'buy_in': '20', 'seat_count': '99'})['problem'])
        table = self.ask('tables', {'buy_in': '20', 'seat_count': 2, 'turn_seconds': 30, 'name': 'Night'})['id']
        told = self.ask('table', None, table)['table']
        self.assertEqual((told['status'], told['buy_in'], told['full_pot'], told['balance'], told['is_host']), ('waiting', '20', '40', '80', True))
        self.assertTrue(told['link'].endswith(f'?at=table-{table}'))
        self.assertEqual(self.ask('table', None, table, query=f'?version={told["version"]}')['table']['unchanged'], True)
        self.assertEqual([one['id'] for one in self.ask('floor')['holdem']['mine']], [table])

        self.client.force_login(self.ben)
        self.assertEqual([one['id'] for one in self.ask('floor')['holdem']['free']], [table])
        self.assertTrue(self.ask('table', {'do': 'nonsense'}, table)['problem'])
        told = self.ask('table', {'do': 'join', 'word': 'moon'}, table)['table']
        self.assertEqual((told['status'], told['balance'], len(told['seats'])), ('playing', '80', 2))
        self.assertEqual([bool(seat['cards']) for seat in told['seats']], [seat['is_you'] for seat in told['seats']])

        turn = next(seat for seat in told['seats'] if seat['is_turn'])
        self.client.force_login(self.anna if turn['name'] == 'anna' else self.ben)
        self.assertTrue(self.ask('table', {'do': 'fold', 'turn': 999}, table)['problem'])
        self.assertEqual(self.ask('table', {'do': 'fold', 'turn': told['turn']}, table)['problem'], '')
        one = self.play_out(PokerTable.objects.get())
        told = self.ask('table', None, table)['table']
        self.assertEqual((told['status'], told['pot_of_game'], told['winner']), ('finished', '40', one.winner.username))

    def test_leaving_before_it_starts(self):
        table = self.table(seats=3)
        self.client.force_login(self.ben)
        self.ask('table', {'do': 'join'}, table.pk)
        self.assertEqual(self.ask('table', {'do': 'leave'}, table.pk)['table']['balance'], '100')
        self.client.force_login(self.anna)
        self.assertEqual(self.ask('table', {'do': 'close'}, table.pk)['table']['status'], 'cancelled')

    def test_tables_of_other_places_are_not_here(self):
        self.client.force_login(self.anna)
        free = PokerTable.objects.create(name='Free', host=self.anna, network_mode='testnet', seat_count=2)
        self.assertEqual(self.client.get(reverse('lucky_app_table', args=[self.house.pk, free.pk])).status_code, 404)

    def test_the_question_about_age_comes_first(self):
        table = self.table(host=self.ben, seats=2)
        PlayerSettings.objects.filter(user=self.anna).delete()
        self.client.force_login(self.anna)
        self.assertTrue(self.ask('table', {'do': 'join'}, table.pk)['problem'])
        self.assertEqual(table.seats.count(), 1)


class WheelTests(Asking, DailyCase):
    def test_the_wheel_before_and_after(self):
        self.assertFalse(self.ask('daily')['ok'])
        self.places((1, 1), (2, 2), (0, 3))
        self.assertEqual(self.ask('daily')['obstacle']['label'], 'Sign in')
        self.client.force_login(self.anna)
        self.assertTrue(self.ask('floor')['daily']['can_spin'])
        told = self.ask('daily')
        self.assertEqual((told['can_spin'], told['today'], len(told['places']), told['seen']), (True, None, 3, daily.fingerprint(self.wheel.places)))
        self.assertAlmostEqual(told['pieces'][-1]['end'], 360, 2)
        self.assertTrue(told['commitment'])
        answer = self.client.post(reverse('lucky_daily_spin', args=[self.house.pk]), json.dumps({'word': 'mine', 'seen': told['seen']}), content_type='application/json').json()
        self.assertTrue(answer['ok'], answer)
        told = self.ask('daily')
        self.assertEqual((told['can_spin'], told['today']['place'], told['problem']), (False, answer['place'], ''))
        self.assertEqual(told['today']['is_win'], bool(DailySpin.objects.get().coin))
        self.assertTrue(self.ask('floor')['daily']['is_done'])


# What the game is tried with where there is no site: in its own tests and in the Godot editor.
SAMPLES = settings.BASE_DIR.parent / 'games' / 'lucky' / 'tests' / 'site.json'
# How each kind of game is played for the samples: the move after so many moves.
PLAYS = {
    'thorns': [0, 6, 12, 'stop'], 'blackjack': ['stand', 'stand'], 'video-poker': [[0, 2]], 'three-card': ['raise'], 'high-low': ['higher', 'lower', 'stop'],
}


class SampleTests(Asking, DailyCase):
    """The answers that the game is tested with have the shape of what the site says now.

    LUCKY_RECORD=1 python manage.py test Lucky.tests_app.SampleTests    writes them again
    """

    def api(self, what, data=None, machine=None):
        url = reverse(f'lucky_{what}', args=[self.house.pk])
        if data is None:
            return self.client.get(url, {'machine': machine} if machine else {}).json()
        return self.client.post(url, json.dumps(data | ({'machine': machine} if machine else {})), content_type='application/json').json()

    def play(self, game, machine):
        choice = str(game.choices[0][0]) if game.choices else ''
        answers = [self.api('start', {'game': game.slug, 'bet': '1', 'choice': choice, 'word': 'moon'}, machine)]
        self.assertTrue(answers[0]['ok'], answers[0])
        while not answers[-1]['round']['is_done']:
            one, plan = answers[-1]['round'], PLAYS[game.slug]
            move = plan[min(len(answers), len(plan)) - 1]
            if move not in one['can'] and isinstance(move, str):
                move = one['can'][0]
            answers.append(self.api('move', {'round': one['id'], 'count': one['count'], 'move': move}, machine))
            self.assertTrue(answers[-1]['ok'], answers[-1])
        return answers

    def wanted(self, game, answers):
        """What makes a round worth keeping: one of each."""
        one = answers[-1]['round']
        if game.kind == 'slots' and one['view']['free']:
            return 'free'
        return 'win' if one['is_win'] else 'lose'

    def record(self, times):
        machines = {game.slug: self.machine(self.house, game.slug).pk for game in GAMES if game.kind == 'slots'}
        self.client.force_login(self.anna)
        told = {'floor': self.ask('floor'), 'daily': self.ask('daily'), 'states': {}, 'rounds': {}}
        for game in GAMES:
            machine = machines.get(game.slug)
            told['states'][game.slug] = self.api('state', machine=machine)
            found, kinds = {}, 3 if game.kind == 'slots' else 2
            for _time in range(times):
                answers = self.play(game, machine)
                kind = self.wanted(game, answers)
                if kind not in found or len(answers) > len(found[kind]):
                    found[kind] = answers
                if len(found) == kinds and len(max(found.values(), key=len)) > min(2, len(PLAYS.get(game.slug, ()))):
                    break
            told['rounds'][game.slug] = [found[kind] for kind in ('win', 'lose', 'free') if kind in found]
        answer = self.client.post(reverse('lucky_daily_spin', args=[self.house.pk]), json.dumps({'word': 'mine', 'seen': told['daily']['seen']}), content_type='application/json').json()
        told['spin'], told['daily_after'] = {**answer, 'html': ''}, self.ask('daily')
        told['tables'] = self.record_table()
        return told

    def record_table(self):
        table = self.ask('tables', {'buy_in': '20', 'seat_count': 3, 'name': 'Night'})['id']
        views = [self.ask('table', None, table)['table']]
        for user in (self.ben, self.staff):
            self.give(self.house, 100, user)
            confirm_adult(user)
            services.join_table(user, table)
        views.append(self.ask('table', None, table)['table'])
        for _step in range(60):
            one = PokerTable.objects.get(pk=table)
            hand = one.state['hand']
            if hand['complete']:
                break
            legal = engine.legal_actions(hand)
            user = next(user for user in (self.anna, self.ben, self.staff) if user.pk == legal['player'])
            view = self.ask('table', None, table)['table']
            if view['choices']:
                views.append(view)
            services.act(user, table, one.state['turn'], 'check' if legal['can_check'] else 'call')
        views.append(self.ask('table', None, table)['table'])
        return views

    def shape(self, value):
        """The names in an answer, all the way down. Lists count as their first entry."""
        if isinstance(value, dict):
            return {name: self.shape(one) for name, one in value.items()}
        return [self.shape(value[0])] if isinstance(value, list) and value and isinstance(value[0], dict) else ''

    def test_the_samples_are_like_the_site(self):
        self.places((1, 3), (5, 2), (25, 1), (0, 6))
        is_new = bool(os.environ.get('LUCKY_RECORD'))
        self.give(self.house, 5000)
        told = json.loads(json.dumps(self.record(400 if is_new else 1)))
        if is_new:
            SAMPLES.write_text(json.dumps(told, separators=(',', ':'), sort_keys=True) + '\n')
        kept = json.loads(SAMPLES.read_text())
        self.assertEqual(kept['floor'].keys(), told['floor'].keys())
        self.assertEqual({game['slug']: game['rules'] for game in kept['floor']['games']}, {game['slug']: game['rules'] for game in told['floor']['games']})
        self.assertEqual(self.shape(kept['floor']['games']), self.shape(told['floor']['games']))
        self.assertEqual(self.shape(kept['daily']), self.shape(told['daily']))
        self.assertEqual(kept['tables'][1].keys(), told['tables'][1].keys())
        self.assertEqual(kept['tables'][1]['seats'][0].keys(), told['tables'][1]['seats'][0].keys())
        for slug, rounds in told['rounds'].items():
            now, then = rounds[0][-1], kept['rounds'][slug][0][-1]
            self.assertEqual((now.keys(), now['round'].keys(), now['round']['view'].keys()), (then.keys(), then['round'].keys(), then['round']['view'].keys()), slug)
