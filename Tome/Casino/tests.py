import threading
import time
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import OperationalError, connection
from django.template import Context, Template
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from Listings.models import DecPokerGameInstance, DecPokerHand
from Poker.models import PokerSeat, PokerTable
from Wallet.models import UserWallet, WalletAddress, WalletProfile

from .leaderboard import casino_board, dealer_board, holdem_board, week_start
from .limits import (
    SpendingLimitReached,
    check_spend,
    confirm_adult,
    release_spend,
    limits_for,
    parse_cap,
    set_daily_cap,
    set_hidden,
    take_break,
)
from .models import PlayerSettings, SpendReservation
from .stats import casino_stats, dealer_stats, holdem_stats, recent_history


class CasinoTestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user('alice', password='safe-password-123')
        self.other = User.objects.create_user('bob', password='safe-password-123')
        wallet = UserWallet.objects.create(user=self.other, entropy='00', passphrase='')
        address = WalletAddress.objects.create(
            wallet=wallet, network_mode='testnet', address='mVault', wif='w', account=0, index=0,
        )
        self.dealer_table = DecPokerGameInstance.objects.create(
            creator=self.other, manager_account=self.other, title='Emerald', reward_asset_name='CHIP',
            system_fee_address='mFee', reward_supply=1000,
            vault_profile=WalletProfile.objects.create(
                wallet=wallet, address=address, network_mode='testnet', name='Vault',
            ),
        )
        confirm_adult(self.user)
        self.client.force_login(self.user)

    def hand(self, player=None, won=False, wager='1', status='settled', ago=timedelta(0), prize='10', asset='CHIP'):
        hand = DecPokerHand.objects.create(
            game_instance=self.dealer_table, player=player or self.user, wager_evr=Decimal(wager),
            result='win' if won else 'lose', settlement_status=status,
            reward_amount=Decimal(prize) if won else 0, reward_asset_name=asset if won else '',
        )
        DecPokerHand.objects.filter(pk=hand.pk).update(created_at=timezone.now() - ago)
        return hand

    def game(self, winner, *losers, entry='0', status='finished', entry_status=None, ago=timedelta(0)):
        entry = Decimal(entry)
        players = [winner, *losers]
        table = PokerTable.objects.create(
            name='Friday', host=winner, entry_evr=entry, status=status,
            winner=winner if status == 'finished' else None, prize_evr=entry * len(players),
            finished_at=timezone.now() - ago if status == 'finished' else None,
        )
        for index, player in enumerate(players):
            seat = PokerSeat.objects.create(
                table=table, player=player, position=index, place=index + 1,
                entry_status=entry_status or ('confirmed' if entry else 'free'),
            )
            PokerSeat.objects.filter(pk=seat.pk).update(joined_at=timezone.now() - ago)
        return table


class SpendingLimitTests(CasinoTestCase):
    def assert_refused(self, amount, *expected):
        with self.assertRaises(SpendingLimitReached) as caught:
            check_spend(self.user, amount)
        for text in expected:
            self.assertIn(text, str(caught.exception))

    def test_no_limits_allows_everything(self):
        check_spend(self.user, Decimal('1000000'))
        self.assertFalse(SpendReservation.objects.exists())

    def test_cap_counts_both_games_and_only_money_that_was_spent(self):
        for status in ('accepted', 'settling', 'settled', 'reconciliation_required', 'failed'):
            self.hand(status=status)
        self.game(self.other, self.user, entry='2')
        self.game(self.other, self.user, entry='50', entry_status='refunded', status='cancelled')
        self.hand(wager='70', ago=timedelta(hours=25))
        self.hand(player=self.other, wager='70')
        set_daily_cap(self.user, Decimal('10'))

        self.assertEqual(limits_for(self.user)['spent'], Decimal('6'))
        self.assert_refused('4.00000001', '4 EVR left')
        check_spend(self.user, Decimal('4'))

    def test_message_says_when_there_is_room_again(self):
        self.hand(wager='3', ago=timedelta(hours=20))
        self.hand(wager='7', ago=timedelta(hours=10))
        set_daily_cap(self.user, Decimal('10'))
        now = timezone.now()
        soon, later = now + timedelta(hours=4, minutes=1), now + timedelta(hours=14, minutes=1)
        with mock.patch('django.utils.timezone.now', return_value=now):
            self.assert_refused('3', f'{soon:%H:%M} UTC')
            self.assert_refused('4', f'{later:%H:%M} UTC')

    def test_amount_above_the_whole_cap(self):
        set_daily_cap(self.user, Decimal('10'))
        self.assert_refused('11', 'more than your daily limit of 10 EVR')

    def test_a_second_bet_sees_the_first_before_it_is_recorded(self):
        set_daily_cap(self.user, Decimal('10'))
        check_spend(self.user, Decimal('6'))
        self.assert_refused('6', '4 EVR left')

    def test_a_recorded_or_failed_bet_replaces_its_reservation(self):
        set_daily_cap(self.user, Decimal('10'))
        reservation = check_spend(self.user, Decimal('6'))
        hand = self.hand(wager='6')
        release_spend(reservation)
        self.assertEqual(limits_for(self.user)['spent'], Decimal('6'))
        DecPokerHand.objects.filter(pk=hand.pk).update(settlement_status='failed')
        self.assertEqual(limits_for(self.user)['spent'], Decimal('0'))

    def test_a_reservation_for_a_bet_that_never_happened_runs_out(self):
        set_daily_cap(self.user, Decimal('10'))
        check_spend(self.user, Decimal('6'))
        SpendReservation.objects.update(created_at=timezone.now() - timedelta(minutes=2))
        check_spend(self.user, Decimal('10'))
        self.assertEqual(SpendReservation.objects.count(), 1)

    def test_lowering_is_immediate_and_raising_or_removing_waits(self):
        self.assertIsNone(set_daily_cap(self.user, Decimal('10')))
        self.assertIsNone(set_daily_cap(self.user, Decimal('5')))
        for looser in (Decimal('20'), None):
            with self.subTest(looser=looser):
                starts_at = set_daily_cap(self.user, looser)
                # Asking again for the same change must not restart the wait.
                self.assertEqual(set_daily_cap(self.user, looser), starts_at)
                self.assert_refused('6')
        with mock.patch('django.utils.timezone.now', return_value=starts_at + timedelta(seconds=1)):
            self.assertIsNone(limits_for(self.user)['cap'])
            check_spend(self.user, Decimal('6'))

    def test_lowering_cancels_a_waiting_raise(self):
        set_daily_cap(self.user, Decimal('10'))
        starts_at = set_daily_cap(self.user, Decimal('20'))
        set_daily_cap(self.user, Decimal('8'))
        with mock.patch('django.utils.timezone.now', return_value=starts_at + timedelta(days=1)):
            self.assertEqual(limits_for(self.user)['cap'], Decimal('8'))

    def test_break_blocks_paid_play_only_and_cannot_be_shortened(self):
        until = take_break(self.user, 'week')
        self.assert_refused('0.1', 'taking a break', 'Free games')
        check_spend(self.user, Decimal('0'))
        with self.assertRaisesMessage(ValueError, 'cannot be made shorter'):
            take_break(self.user, 'day')
        self.assertGreater(take_break(self.user, 'month'), until)
        with mock.patch('django.utils.timezone.now', return_value=until + timedelta(days=30)):
            check_spend(self.user, Decimal('1'))

    def test_bad_limits_are_refused(self):
        for text in ('abc', '0', '-1', 'NaN', 'Infinity', '1e30', '0.000000001'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_cap(text)
        self.assertEqual(parse_cap(' 1,250.5 '), Decimal('1250.5'))


class SimultaneousBetTests(TransactionTestCase):
    def test_only_one_of_two_simultaneous_bets_fits(self):
        user = get_user_model().objects.create_user('alice')
        confirm_adult(user)
        set_daily_cap(user, Decimal('10'))
        start, results = threading.Barrier(2), []

        def bet():
            try:
                start.wait(timeout=5)
                # The in-memory test database refuses at once where a database file waits.
                for _ in range(200):
                    try:
                        check_spend(user, Decimal('6'))
                        break
                    except OperationalError:
                        time.sleep(0.02)
                results.append('allowed')
            except SpendingLimitReached:
                results.append('refused')
            finally:
                connection.close()

        threads = [threading.Thread(target=bet) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(sorted(results), ['allowed', 'refused'])


class StatsTests(CasinoTestCase):
    def test_dealer_numbers(self):
        for index, won in enumerate([True, True, True, False, True]):
            self.hand(won=won, wager='0.1', asset='GEM' if index == 0 else 'CHIP', ago=timedelta(hours=9 - index))
        self.hand(won=True, status='failed')
        self.hand(won=True, status='reconciliation_required')
        self.hand(player=self.other, won=True)

        stats = dealer_stats(self.user)

        self.assertEqual((stats['played'], stats['won'], stats['win_percent']), (5, 4, 80))
        self.assertEqual((stats['current_streak'], stats['best_streak']), (1, 3))
        self.assertEqual(stats['evr_bet'], Decimal('0.5'))
        self.assertEqual(stats['prizes'], [('CHIP', Decimal('30')), ('GEM', Decimal('10'))])
        self.assertEqual(stats['unfinished'], 1)

    def test_holdem_numbers(self):
        self.game(self.user, self.other, entry='5')
        self.game(self.other, self.user, entry='2')
        self.game(self.user, self.other)
        self.game(self.user, self.other, entry='9', status='playing')

        stats = holdem_stats(self.user)

        self.assertEqual((stats['played'], stats['won']), (3, 2))
        self.assertEqual((stats['evr_entries'], stats['evr_prizes'], stats['evr_net']), (7, 10, 3))

    def test_history_mixes_both_games_newest_first(self):
        self.hand(won=True, ago=timedelta(hours=3))
        self.game(self.other, self.user, ago=timedelta(hours=2))
        self.hand(ago=timedelta(hours=1))
        self.assertEqual([row['result'] for row in recent_history(self.user)], ['Lost', 'Place 2', 'Won'])

    def test_page_shows_only_the_players_own_numbers(self):
        self.hand(player=self.other, won=True, asset='SECRETCHIP')
        response = self.client.get(reverse('casino_stats'))
        self.assertContains(response, "You haven't finished a round yet.")
        self.assertNotContains(response, 'SECRETCHIP')
        self.hand(won=True)
        self.assertContains(self.client.get(reverse('casino_stats')), '10 CHIP')

    def test_pages_need_a_sign_in(self):
        self.client.logout()
        for name in ('casino_stats', 'casino_leaderboard'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 302)

    def test_limit_forms(self):
        def post(name, **data):
            return self.client.post(reverse(name), data, follow=True)

        self.assertContains(post('casino_save_limit', cap='10'), 'Your limit is now 10 EVR')
        self.assertContains(post('casino_save_limit', cap='x'), 'Enter your limit as a number')
        self.assertContains(post('casino_save_limit', cap=''), 'Enter how much EVR')
        self.assertContains(post('casino_save_limit', cap='20'), 'Your current limit stays until')
        self.assertContains(post('casino_save_limit', cap='10', remove='1'), 'Your limit ends')
        self.assertContains(post('casino_start_break', length='year'), 'Choose how long')
        self.assertContains(post('casino_start_break', length='day'), 'You are on a break until')
        self.assertEqual(self.client.get(reverse('casino_start_break')).status_code, 405)

    def test_notice_for_the_lobby(self):
        def notice(user):
            request = RequestFactory().get('/')
            request.user = user
            return Template('{% load casino_tags %}{% casino_notice %}').render(Context({'request': request})).strip()

        self.assertEqual(notice(self.user), '')
        set_daily_cap(self.user, Decimal('10'))
        self.assertIn('10 EVR left of your 10 EVR limit', notice(self.user))
        take_break(self.user, 'day')
        self.assertIn('taking a break', notice(self.user))


class LeaderboardTests(CasinoTestCase):
    def names(self, board):
        return [(row['place'], row['name']) for row in board]

    def test_dealer_board_ranks_wins_then_fewer_hands(self):
        carol = get_user_model().objects.create_user('carol')
        dave = get_user_model().objects.create_user('dave')
        for player, wins, losses in ((self.user, 2, 3), (self.other, 2, 1), (carol, 2, 1), (dave, 0, 4)):
            for won in [True] * wins + [False] * losses:
                self.hand(player=player, won=won)
        self.hand(player=self.user, won=True, status='failed')
        self.assertEqual(self.names(dealer_board('all')), [(1, 'bob'), (1, 'carol'), (3, 'alice')])

    def test_holdem_board_ranks_total_then_paid_wins(self):
        self.game(self.user, self.other)
        self.game(self.user, self.other)
        self.game(self.other, self.user, entry='1')
        self.game(self.other, self.user)
        self.game(self.user, self.other, status='cancelled')
        board = holdem_board('all')
        self.assertEqual(self.names(board), [(1, 'bob'), (2, 'alice')])
        self.assertEqual([(row['won'], row['paid_won'], row['played']) for row in board], [(2, 1, 4), (2, 0, 4)])

    def test_periods(self):
        since_monday = timezone.now() - week_start()
        self.hand(won=True)
        self.hand(player=self.other, won=True, ago=since_monday + timedelta(days=1))
        self.game(self.other, self.user, ago=since_monday + timedelta(days=1))
        self.assertEqual(self.names(dealer_board('week')), [(1, 'alice')])
        self.assertEqual(self.names(dealer_board('last_week')), [(1, 'bob')])
        self.assertEqual(len(dealer_board('all')), 2)
        self.assertEqual(holdem_board('week'), [])
        self.assertEqual(self.names(holdem_board('last_week')), [(1, 'bob')])
        self.assertEqual(dealer_board('all', network='mainnet'), [])

    def test_hidden_and_inactive_players_never_appear(self):
        self.hand(won=True)
        self.game(self.user, self.other)
        self.hand(player=self.other, won=True)
        self.game(self.other, self.user)
        set_hidden(self.user, True)
        for board in (dealer_board, holdem_board):
            self.assertEqual(self.names(board('all')), [(1, 'bob')])
        self.other.is_active = False
        self.other.save()
        for board in (dealer_board, holdem_board):
            self.assertEqual(board('all'), [])

    def test_a_row_of_settings_does_not_hide_anyone(self):
        set_daily_cap(self.user, Decimal('1'))
        self.hand(won=True)
        self.assertEqual(len(dealer_board('all')), 1)

    def test_length_and_query_count(self):
        for index in range(25):
            player = get_user_model().objects.create_user(f'player{index:02}')
            self.hand(player=player, won=True)
            self.game(player, self.other)
        with self.assertNumQueries(2):
            self.assertEqual((len(dealer_board('all')), len(holdem_board('all'))), (20, 20))

    def test_page_and_switch(self):
        self.hand(won=True)
        for query in ('', '?period=all', '?period=nonsense'):
            self.assertContains(self.client.get(reverse('casino_leaderboard') + query), 'alice <span')
        response = self.client.post(reverse('casino_visibility'), {'hidden': '1'}, follow=True)
        self.assertContains(response, 'You are hidden.')
        self.assertNotContains(response, 'alice <span')
        self.client.post(reverse('casino_visibility'), {'hidden': '0'})
        self.assertFalse(PlayerSettings.objects.get(user=self.user).hide_from_leaderboard)


class OldAddressTests(CasinoTestCase):
    def test_old_links_lead_to_the_same_page(self):
        for old, new in (
            ('/casino/stats/', reverse('casino_stats')),
            ('/casino/leaderboard/?period=all', reverse('casino_leaderboard') + '?period=all'),
            ('/casino/quibloom/3/api/state/', reverse('quibloom_state', args=[3])),
            ('/casino/', reverse('dec_poker_lobby')),
            ('/poker/7/', reverse('poker_table', args=[7])),
            ('/poker/new/', reverse('poker_new')),
            ('/listings/dec/', reverse('dec_poker_lobby')),
            ('/listings/dec/admin/', reverse('dec_poker_admin')),
            ('/listings/dec/practice/', reverse('dec_poker_practice')),
            ('/listings/dec/hands/', reverse('dec_poker_hands')),
            ('/listings/dec/5/', reverse('dec_poker_instance', args=[5])),
            ('/listings/dec/verify/9/', reverse('dec_poker_hand_verify', args=[9])),
        ):
            with self.subTest(old=old):
                response = self.client.get(old)
                self.assertEqual((response.status_code, response['Location']), (308, new))

    def test_the_practice_table_leads_to_the_arcade(self):
        for ask in (self.client.get, self.client.post):
            self.assertRedirects(ask(reverse('dec_poker_practice')), reverse('dec_poker_lobby'))

    def test_old_links_stay_on_this_site(self):
        response = self.client.get('/casino///example.com/')
        self.assertTrue(response['Location'].startswith('/arcade/'))

    def test_the_new_name_and_look_are_on_arcade_pages_only(self):
        page = self.client.get(reverse('dec_poker_lobby'))
        self.assertContains(page, '<h1>Arcade</h1>')
        self.assertContains(page, 'in-arcade')
        self.assertNotContains(self.client.get(reverse('learn')), 'in-arcade')


@override_settings(COMPANION_BOT_KEY='key')
class CompanionLeaderboardTests(CasinoTestCase):
    def get(self, key='key', **params):
        return self.client.get(
            reverse('companion_api_leaderboard'), {'network': 'testnet', **params},
            headers={'X-Companion-Key': key},
        )

    def test_shares_only_names_addresses_and_counts(self):
        wallet = UserWallet.objects.create(user=self.user, entropy='alice-entropy', passphrase='')
        WalletAddress.objects.create(
            wallet=wallet, network_mode='testnet', address='mAliceAddress', wif='', account=0, index=0, is_change=False,
        )
        self.hand(won=True, wager='7.5')
        self.game(self.user, self.other, entry='5')
        body = self.get().json()
        self.assertEqual(body['dealer'], [{'place': 1, 'name': 'alice', 'won': 1, 'played': 1, 'address': 'mAliceAddress'}])
        self.assertEqual(body['holdem'], [
            {'place': 1, 'name': 'alice', 'won': 1, 'paid_won': 1, 'played': 1, 'address': 'mAliceAddress'},
        ])
        self.assertEqual(body['path'], '/arcade/leaderboard/')
        self.assertEqual(set(body), {
            'success', 'network', 'period', 'starts_at', 'ends_at', 'dealer', 'holdem', 'casino', 'path',
        })

    def test_last_week_names_its_dates(self):
        body = self.get(period='last_week').json()
        self.assertEqual(body['ends_at'], week_start().isoformat())
        self.assertEqual(body['starts_at'], (week_start() - timedelta(days=7)).isoformat())

    def test_bad_requests(self):
        self.assertEqual(self.get(key='wrong').status_code, 401)
        self.assertEqual(self.get(period='year').status_code, 400)
        self.assertEqual(self.get(network='moon').status_code, 400)
