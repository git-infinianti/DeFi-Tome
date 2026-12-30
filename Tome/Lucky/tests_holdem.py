"""Hold'em with the chips of a casino: they are always at a seat or on a table, and never in two places."""
from datetime import timedelta
from unittest.mock import patch

from django.template import Context, Template
from django.urls import reverse
from django.utils import timezone

from Casino.leaderboard import casino_board, holdem_board
from Casino.limits import SpendingLimitReached, set_hidden, take_break
from Casino.models import PlayerSettings
from Casino.stats import casino_stats, holdem_stats, recent_history
from Poker import engine, services
from Poker.models import PokerSeat, PokerTable
from Practice.chain import to_sats

from . import bank, holdem, play
from .models import Book, Entry, House, Machine, Round, Transfer
from .proof import check_proof
from .tests_bank import BankTestCase


class HoldemTestCase(BankTestCase):
    def setUp(self):
        super().setUp()
        self.house = self.open_house()
        self.players = {user.pk: user for user in (self.anna, self.ben, self.staff)}
        for user in self.players.values():
            self.give(self.house, 100, user)
        self.bank_before = House.objects.get().bank_sats

    def chips(self, user):
        return self.seat(self.house, user).balance_sats / play.SATS

    def table(self, *guests, seats=None, buy_in='20', host=None):
        table = services.open_table(host or self.anna, 'Night', seats or len(guests) + 1, house=self.house, buy_in=buy_in)
        for user in guests:
            services.join_table(user, table.pk)
        table.refresh_from_db()
        return table

    def play_out(self, table):
        """Everyone goes all in until one person is left."""
        for _step in range(3000):
            table.refresh_from_db()
            if table.status != PokerTable.STATUS_PLAYING:
                return table
            hand = table.state['hand']
            if hand['complete']:
                PokerTable.objects.filter(pk=table.pk).update(turn_deadline=timezone.now() - timedelta(seconds=1))
                services.tick(table.pk)
                continue
            legal = engine.legal_actions(hand)
            action, amount = ('raise', legal['max_raise_to']) if legal['can_raise'] else ('check' if legal['can_check'] else 'call', None)
            services.act(self.players[legal['player']], table.pk, table.state['turn'], action, amount)
        self.fail('The game did not end.')

    def everyone_leaves(self, table):
        table.refresh_from_db()
        table.state['timeouts'] = {str(pk): services.AWAY_AFTER for pk in self.players}
        table.turn_deadline = timezone.now() - timedelta(seconds=1)
        table.save()

    def check_books(self, house):
        super().check_books(house)
        # The bank takes no part and no cut.
        self.assertEqual(House.objects.get(pk=house.pk).bank_sats, self.bank_before)


class ChipTests(HoldemTestCase):
    def test_the_winner_gets_the_pot_and_every_chip_stays_accounted_for(self):
        actions = Transfer.objects.count()
        table = self.table(self.ben, self.staff)
        self.assertEqual((table.status, holdem.on_tables(self.house)), ('playing', to_sats(60)))
        self.assertEqual([self.chips(user) for user in self.players.values()], [80, 80, 80])
        self.check_books(self.house)

        self.play_out(table)

        self.assertEqual((table.status, holdem.on_tables(self.house)), ('finished', 0))
        self.assertEqual([self.chips(user) for user in self.players.values()], [140 if user == table.winner else 80 for user in self.players.values()])
        self.assertEqual(table.seats.get(player=table.winner).paid_sats, to_sats(60))
        self.assertEqual((table.prize_status, table.prize_evr, Transfer.objects.count()), ('none', 0, actions))
        self.check_books(self.house)

    def test_the_proof_tells_of_the_table_and_adds_up(self):
        table = self.play_out(self.table(self.ben))
        loser = self.ben if table.winner == self.anna else self.anna
        self.spin(self.house, user=loser)
        for user, moves in ((table.winner, ['-20', '40']), (loser, ['-20'])):
            transfer = bank.cash_out(self.house, user)
            is_right, findings = check_proof(transfer.proof)
            self.assertTrue(is_right, findings)
            self.assertEqual([entry['amount'] for entry in transfer.proof['other'] if entry['kind'] == 'holdem'], moves)
            self.assertEqual({entry['table'] for entry in transfer.proof['other'] if entry['kind'] == 'holdem'}, {table.pk})

    def test_cashing_out_while_chips_are_on_the_table(self):
        table = self.table(self.ben)
        for user in (self.anna, self.ben):
            self.assertTrue(check_proof(bank.cash_out(self.house, user).proof)[0])
        self.confirm()
        self.check_books(self.house)
        self.play_out(table)
        self.assertEqual(self.chips(table.winner), 40)
        self.assertTrue(check_proof(bank.cash_out(self.house, table.winner).proof)[0])
        self.check_books(self.house)

    def test_everything_on_one_table(self):
        table = self.table(self.ben, buy_in='100')
        # Buying more while the balance is empty closes the books of the seat.
        self.give(self.house, 5)
        self.bank_before = House.objects.get().bank_sats
        self.play_out(table)
        winner = table.winner
        self.assertEqual(self.chips(winner), 205 if winner == self.anna else 200)
        self.assertTrue(check_proof(bank.cash_out(self.house, winner).proof)[0])
        self.check_books(self.house)

    def test_leaving_and_closing_return_the_chips_once(self):
        table = self.table(self.ben, seats=4)
        services.leave_table(self.ben, table.pk)
        with self.assertRaises(services.PokerError):
            services.leave_table(self.ben, table.pk)
        self.assertEqual((self.chips(self.ben), self.chips(self.anna)), (100, 80))
        services.join_table(self.ben, table.pk)
        services.cancel_table(self.anna, table.pk)
        with self.assertRaises(services.PokerError):
            services.cancel_table(self.anna, table.pk)
        self.assertEqual((self.chips(self.ben), self.chips(self.anna), holdem.on_tables(self.house)), (100, 100, 0))
        self.check_books(self.house)

    def test_the_last_to_leave_and_a_table_nobody_starts(self):
        table = self.table(seats=3)
        services.leave_table(self.anna, table.pk)
        self.table(self.ben, seats=3)
        self.assertEqual(services.cancel_stale_tables(timezone.now() + timedelta(hours=25)), 1)
        self.assertEqual((self.chips(self.ben), self.chips(self.anna)), (100, 100))
        self.check_books(self.house)

    def test_a_game_that_everyone_left_is_shared_by_points(self):
        table = self.table(self.ben, self.staff, buy_in='10')
        for user, points in ((self.anna, 1500), (self.ben, 1500), (self.staff, 0)):
            PokerSeat.objects.filter(player=user).update(chips=points)
        self.everyone_leaves(table)
        self.assertTrue(services.tick(table.pk, finish_abandoned=True))
        self.assertFalse(services.tick(table.pk, finish_abandoned=True))
        table.refresh_from_db()
        self.assertTrue(table.was_shared)
        self.assertEqual([self.chips(user) for user in self.players.values()], [105, 105, 90])
        self.check_books(self.house)
        self.client.force_login(self.anna)
        response = self.client.get(reverse('poker_table', args=[table.pk]))
        self.assertContains(response, 'nobody won')
        self.assertContains(response, 'anna (you): 15 Chip')

    def test_a_share_that_does_not_divide_goes_to_whoever_is_ahead(self):
        table = self.table(self.ben, buy_in='10')
        for user, points in ((self.anna, 667), (self.ben, 1333)):
            PokerSeat.objects.filter(player=user).update(chips=points)
        self.everyone_leaves(table)
        services.tick(table.pk)
        # The chips of this casino can't be divided.
        self.assertEqual((self.chips(self.anna), self.chips(self.ben)), (96, 104))
        self.check_books(self.house)


class RefusalTests(HoldemTestCase):
    def refused(self, message, **values):
        with self.assertRaisesMessage(ValueError, message):
            self.table(**values)
        self.assertEqual(holdem.on_tables(self.house), 0)
        self.check_books(self.house)

    def test_buy_ins(self):
        for typed in ('', 'x', '-5', '0', 'NaN', '1e400', '0.5'):
            with self.subTest(typed):
                self.refused('at least 1 Chip', buy_in=typed, seats=2)
        self.refused('whole numbers', buy_in='1.5', seats=2)
        self.refused('enough chips', buy_in='101', seats=2)

    def test_a_guest_without_chips_leaves_the_table_as_it_was(self):
        table = self.table(seats=2, buy_in='90')
        self.table(seats=2, buy_in='50', host=self.ben)
        with self.assertRaisesMessage(ValueError, 'enough chips'):
            services.join_table(self.ben, table.pk)
        self.assertEqual((table.seats.count(), holdem.on_tables(self.house)), (1, to_sats(140)))

    def test_age_and_breaks(self):
        table = self.table(seats=3)
        take_break(self.ben, 'day')
        with self.assertRaisesMessage(SpendingLimitReached, 'taking a break'):
            services.join_table(self.ben, table.pk)
        PlayerSettings.objects.filter(user=self.staff).update(adult_since=None)
        with self.assertRaisesMessage(SpendingLimitReached, '18 or older'):
            services.join_table(self.staff, table.pk)
        self.assertEqual((self.chips(self.ben), self.chips(self.staff)), (100, 100))

    def test_a_paused_casino_starts_nothing_and_finishes_what_runs(self):
        running, waiting = self.table(self.ben), self.table(self.ben, seats=4)
        bank.set_paused(self.house, True)
        self.house.refresh_from_db()
        for change in (
            lambda: self.table(seats=2), lambda: services.join_table(self.staff, waiting.pk), lambda: services.start_table(self.anna, waiting.pk),
        ):
            with self.assertRaisesMessage(ValueError, 'paused'):
                change()
        services.leave_table(self.ben, waiting.pk)
        services.cancel_table(self.anna, waiting.pk)
        self.play_out(running)
        self.assertEqual(self.chips(running.winner), 120)
        self.check_books(self.house)

    def test_a_casino_without_tables(self):
        House.objects.filter(pk=self.house.pk).update(options={**self.house.options, 'holdem': False})
        self.house = House.objects.get()
        self.refused("no Hold'em tables", seats=2)
        self.assertNotContains(self.client.get(reverse('lucky_pages', args=[self.house.pk])), 'id="holdem"')


class PageTests(HoldemTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.anna)
        self.floor = reverse('lucky_pages', args=[self.house.pk])

    def test_from_the_floor_to_the_table_and_back(self):
        response = self.client.get(self.floor)
        self.assertContains(response, 'Nobody is waiting for a game')
        response = self.client.post(
            reverse('poker_new_house', args=[self.house.pk]), {'buy_in': '20', 'seat_count': '2', 'turn_seconds': '30'}, follow=True,
        )
        self.assertContains(response, 'Each player puts in 20 Chip')
        self.assertContains(response, 'The pot of a full table is 40 Chip')
        self.assertContains(self.client.get(self.floor), 'Go to your seat')

        table = PokerTable.objects.get()
        self.client.force_login(self.ben)
        self.assertContains(self.client.get(self.floor), 'Hosted by anna')
        response = self.client.get(reverse('poker_table', args=[table.pk]))
        self.assertContains(response, 'Put in 20 Chip and join')
        self.assertContains(self.client.post(reverse('poker_join', args=[table.pk]), follow=True), 'Pot of the game')
        # Tables for chips are in their casino, not in the arcade.
        self.assertEqual(services.lobby_context(self.ben)['my_poker_tables'], [])
        # Where free tables were opened before.
        self.assertRedirects(self.client.get('/poker/new/', follow=True), f"{reverse('lucky', args=[self.house.pk])}?at=holdem", 308)

        self.play_out(table)
        loser = self.ben if table.winner == self.anna else self.anna
        self.client.force_login(loser)
        response = self.client.get(reverse('poker_table', args=[table.pk]))
        self.assertContains(response, 'You lost your 20 Chip')
        self.assertContains(self.client.get(reverse('poker_hand', args=[table.pk, 1])), 'Everything matches.')
        self.assertNotContains(self.client.get(self.floor), 'Go to your seat')

    def test_a_refusal_leads_back_to_the_floor(self):
        response = self.client.post(reverse('poker_new_house', args=[self.house.pk]), {'buy_in': '5000', 'seat_count': '2'})
        self.assertRedirects(response, f'{self.floor}#holdem', fetch_redirect_response=False)
        self.assertContains(self.client.get(self.floor), 'have enough chips')
        self.assertFalse(PokerTable.objects.exclude(status='cancelled').exists())

    def test_the_question_about_age_comes_first(self):
        table = self.table(host=self.ben, seats=2)
        PlayerSettings.objects.update(adult_since=None)
        for address in (reverse('poker_new_house', args=[self.house.pk]), reverse('poker_join', args=[table.pk])):
            response = self.client.post(address, {'buy_in': '5', 'seat_count': '2'})
            self.assertTrue(response['Location'].startswith(reverse('arcade_age')), address)
        self.assertEqual(self.chips(self.anna), 100)

    def test_the_floor_for_visitors_and_during_a_break(self):
        opener = reverse('poker_new_house', args=[self.house.pk])
        self.assertContains(self.client.get(self.floor), opener)
        take_break(self.anna, 'day')
        self.assertNotContains(self.client.get(self.floor), opener)
        self.client.logout()
        response = self.client.get(self.floor)
        self.assertContains(response, 'id="holdem"')
        self.assertNotContains(response, opener)

    def test_quibs_sit_with_their_players(self):
        table = self.table(self.ben)
        with (
            patch('Lucky.quib_link.quib_of', lambda _house, user: user == self.ben and 'quib'),
            patch('Lucky.quib_link._is_egg', return_value=True),
            patch('Lucky.quib_link._shown', return_value={'name': 'Your egg', 'picture': '/egg.png'}),
        ):
            self.assertEqual(holdem.quibs_at(table, [self.anna, self.ben]), {self.ben.pk: {'name': 'An egg', 'picture': '/egg.png'}})
            self.assertContains(self.client.get(reverse('poker_table', args=[table.pk])), '/egg.png')

    def test_points_are_not_called_chips(self):
        table = self.table(self.ben)
        self.assertEqual(services.table_view(table, self.anna)['unit'], 'points')

    def test_names_are_escaped_on_the_floor(self):
        self.table(seats=2)
        PokerTable.objects.update(name='<img src=x>')
        shown = Template('{% include "lucky/_holdem.html" %}').render(Context({'house': self.house, 'user': self.ben}))
        self.assertNotIn('<img src=x>', shown)


class EntryTests(HoldemTestCase):
    def test_entries_say_what_happened(self):
        table = self.table(seats=3)
        services.leave_table(self.anna, table.pk)
        self.assertEqual(
            list(Entry.objects.filter(kind=Entry.KIND_HOLDEM).values_list('amount_sats', 'data__table', 'data__what')),
            [(-to_sats(20), table.pk, 'Buy-in'), (to_sats(20), table.pk, 'Buy-in returned')],
        )


class ResultTests(HoldemTestCase):
    """Stats and leaderboard, which read the same records."""

    def round(self, user, staked, paid, **fields):
        seat = self.seat(self.house, user)
        book, _made = Book.objects.get_or_create(seat=seat, revealed_at=None, defaults={
            'secret': 'a' * 64, 'commitment': 'b' * 64, 'word': 'w',
        })
        return Round.objects.create(
            seat=seat, book=book, number=book.rounds.count() + 1, game='high-low', bet_sats=to_sats(staked),
            staked_sats=to_sats(staked), paid_sats=to_sats(paid), is_done=True, **fields,
        )

    def test_losses_and_wins_are_counted_alike(self):
        for paid in (0, 0, 5, 25):
            self.round(self.anna, 10, paid)
        row, = casino_stats(self.anna)
        self.assertEqual((row['played'], row['won'], row['lost']), (4, 1, 3))
        self.assertEqual((row['bet'], row['back'], row['net']), (40, 30, -10))
        self.assertEqual([one['result'] for one in recent_history(self.anna)], ['Won', 'Lost', 'Lost', 'Lost'])
        self.assertEqual(casino_stats(self.ben), [])
        self.client.force_login(self.anna)
        page = self.client.get(reverse('casino_stats'))
        self.assertContains(page, f'-10 {self.house.coin_name}')

    def test_other_coins_and_jackpots_stay_apart(self):
        machine = Machine.objects.create(
            house=self.house, title='Gems', game='high-low', coin='GEM', coin_name='GEM', units=8, status='open', terms={'rate': '3'},
        )
        self.round(self.anna, 10, 30, machine=machine, rate='3', jackpot_sats=to_sats(7))
        self.round(self.anna, 10, 45, machine=machine, rate='3')
        row, = casino_stats(self.anna)
        self.assertEqual((row['won'], row['back'], row['net'], row['others'], row['jackpots']), (1, 0, -20, [('GEM', 75)], 7))
        self.assertEqual([one['result'] for one in recent_history(self.anna)], ['Won', 'Even'])
        self.assertEqual(casino_board('all')[0]['best'], 1.5)

    def test_the_board_ranks_by_the_biggest_multiple(self):
        self.round(self.anna, 1, 3)
        self.round(self.anna, 1, 0)
        self.round(self.ben, 100, 300)
        self.round(self.staff, 1, 1)
        board = casino_board('week')
        self.assertEqual([(row['place'], row['name'], row['best'], row['won'], row['played']) for row in board], [
            (1, self.ben.username, 3, 1, 1), (2, self.anna.username, 3, 1, 2),
        ])
        self.assertEqual(casino_board('all', network='mainnet'), [])
        set_hidden(self.ben, True)
        self.assertEqual([row['name'] for row in casino_board('all')], [self.anna.username])
        self.client.force_login(self.anna)
        self.assertContains(self.client.get(reverse('casino_leaderboard')), '3 × the bet')

    def test_a_table_with_chips_counts_for_everyone_at_it(self):
        table = self.play_out(self.table(self.ben))
        loser = self.ben if table.winner_id == self.anna.pk else self.anna
        coin = self.house.coin_name
        self.assertEqual(holdem_stats(table.winner)['chips'], [{'coin': coin, 'entries': 20, 'prizes': 40, 'net': 20}])
        self.assertEqual(holdem_stats(loser)['chips'], [{'coin': coin, 'entries': 20, 'prizes': 0, 'net': -20}])
        self.assertEqual(holdem_board('all')[0]['paid_won'], 1)
        self.assertEqual([(one['result'], one['paid_unit']) for one in recent_history(loser)], [('Place 2', coin)])

    def test_a_shared_game_counts_too(self):
        table = self.table(self.ben)
        self.everyone_leaves(table)
        services.tick(table.pk)
        self.assertEqual(holdem_stats(self.anna)['chips'][0]['entries'], 20)
        self.assertEqual(recent_history(self.anna)[0]['result'], 'Shared')
