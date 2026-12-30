"""The front room, the page of each game, and rounds to look back at."""
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse

from Casino.models import PlayerSettings
from Practice.chain import to_sats

from . import floor, play
from .games import BY_SLUG, GAMES
from .models import House, Machine, Round
from .proof import coins
from .tests_bank import APPLES, BankTestCase


class FloorTests(BankTestCase):
    def setUp(self):
        super().setUp()
        self.house = self.open_house(House.FROM_WALLET, coin=APPLES, deposit='1000', min_bet='0.01', max_bet='10', risk_percent='10', game_scratch=False, machine_share='5')

    def get(self, name, *args, status=200):
        response = self.client.get(reverse(name, args=args))
        self.assertEqual(response.status_code, status)
        return response

    def test_the_front_room_for_everyone(self):
        response = self.get('lucky_pages', self.house.pk)
        self.assertContains(response, 'Sign in')
        self.assertContains(response, 'Gives back 96.17% of all bets in the long run')
        self.assertContains(response, 'Highest bet now: 10')
        self.assertNotContains(response, 'Garden Scratch')
        self.assertFalse(self.house.seats.exists())

    def test_what_to_do_first(self):
        self.client.force_login(self.anna)
        self.assertContains(self.get('lucky_pages', self.house.pk), 'First, get some chips')
        self.give(self.house, 5)
        response = self.get('lucky_pages', self.house.pk)
        self.assertNotContains(response, 'First, get some chips')
        self.spin(self.house, '0.1', 'thorns', choice='3')
        self.assertContains(self.get('lucky_pages', self.house.pk), 'Your round of Thorn Field is still open')

    def test_a_paused_casino_says_so(self):
        House.objects.update(status=House.STATUS_PAUSED)
        self.assertContains(self.get('lucky_pages', self.house.pk), 'This casino is paused')

    def test_a_failed_casino_is_not_there(self):
        House.objects.update(status=House.STATUS_FAILED)
        self.get('lucky_pages', self.house.pk, status=404)

    def test_every_game_has_a_page(self):
        self.get('lucky_game', self.house.pk, 'blackjack', status=302)
        self.client.force_login(self.anna)
        for game in GAMES:
            response = self.get('lucky_game', self.house.pk, game.slug, status=404 if game.slug == 'scratch' or game.kind == 'slots' else 200)
            if response.status_code == 200:
                self.assertEqual(response.context['config']['slug'], game.slug)
                self.assertContains(response, floor.gives_back(game))
        self.get('lucky_game', self.house.pk, 'no-such-game', status=404)

    def test_a_slot_machine_that_pays_another_coin(self):
        self.client.force_login(self.anna)
        chips = self.house.machines.first()
        self.assertContains(self.get('lucky_machine', self.house.pk, chips.pk), 'Bets go into it')
        Machine.objects.filter(pk=chips.pk).update(coin='GEMS', coin_name='Gems', terms={'min_bet': '2', 'max_bet': '5', 'rate': '0.5'})
        response = self.get('lucky_machine', self.house.pk, chips.pk)
        self.assertContains(response, 'A bet of 1 APPLES wins 0.4753 Gems on average')
        self.assertContains(response, 'for a bet of 2 APPLES')
        Machine.objects.update(status='closed')
        self.assertRedirects(self.get('lucky_machine', self.house.pk, chips.pk, status=302), reverse('lucky', args=[self.house.pk]))

    def test_the_question_about_age_comes_once(self):
        PlayerSettings.objects.update(adult_since=None)
        self.client.force_login(self.anna)
        page = reverse('lucky_game', args=[self.house.pk, 'blackjack'])
        question = self.client.get(page).headers['Location']
        self.assertContains(self.client.get(question), '18 or older')
        self.assertEqual(self.client.get(page).status_code, 302)
        self.assertRedirects(self.client.post(reverse('arcade_age'), {'next': page}), page)
        self.assertRedirects(self.client.post(reverse('arcade_age'), {'next': 'https://evil.example'}), reverse('dec_poker_lobby'))

    def test_the_jackpot_is_shown_where_it_can_be_won(self):
        self.assertNotContains(self.get('lucky_pages', self.house.pk), 'Jackpot:')
        till = self.house.pot
        House.objects.filter(pk=self.house.pk).update(till=till, till_sats=to_sats('3482.7561'))
        self.assertContains(self.get('lucky_pages', self.house.pk), 'Jackpot: 3,482.75 test EVR')
        self.give(self.house, 50)
        House.objects.filter(pk=self.house.pk).update(till_sats=to_sats('3482.7561'))
        self.client.force_login(self.anna)
        machine = self.house.machines.first()
        self.assertContains(self.get('lucky_machine', self.house.pk, machine.pk), 'data-jackpot>3,482.75<')
        self.spin(self.house, '0.1')
        Round.objects.update(jackpot_sats=to_sats('12.5'))
        self.assertContains(self.get('lucky_rounds', self.house.pk), 'and the jackpot of 12.5 test EVR')

    def test_totals_are_of_every_round(self):
        self.give(self.house, 50)
        for _round in range(floor.ROUNDS_ON_A_PAGE + 1):
            self.spin(self.house, '0.1')
        self.client.force_login(self.anna)
        response = self.get('lucky_rounds', self.house.pk)
        paid = sum(Round.objects.values_list('paid_sats', flat=True))
        self.assertEqual((response.context['staked'], response.context['paid']), (Decimal('3.1'), coins(paid)))
        self.assertEqual(len(response.context['rows']), floor.ROUNDS_ON_A_PAGE)
        self.client.force_login(self.ben)
        self.assertContains(self.get('lucky_rounds', self.house.pk), 'No rounds yet')

    def test_a_round_is_for_its_player_until_the_secret_is_out(self):
        self.give(self.house, 5)
        one, _result = self.spin(self.house, '0.1')
        self.get('lucky_round', one.pk, status=404)
        self.client.force_login(self.ben)
        self.get('lucky_round', one.pk, status=404)
        self.client.force_login(self.anna)
        response = self.get('lucky_round', one.pk)
        self.assertContains(response, 'comes later')
        self.assertNotContains(response, one.book.secret)
        play.reveal(self.house, self.seat(self.house))
        self.client.logout()
        response = self.get('lucky_round', one.pk)
        self.assertContains(response, 'came out the same')
        self.assertContains(response, one.book.secret)
        self.assertNotContains(response, 'anna')
        Round.objects.filter(pk=one.pk).update(paid_sats=one.paid_sats + 1)
        self.assertContains(self.get('lucky_round', one.pk), 'comes out differently')

    def test_an_open_round_leads_to_its_game(self):
        self.give(self.house, 5)
        one, _result = self.spin(self.house, '0.1', 'thorns', choice='3')
        self.client.force_login(self.anna)
        self.assertRedirects(self.get('lucky_round', one.pk, status=302), reverse('lucky_game', args=[self.house.pk, 'thorns']))

    def test_nothing_to_reveal_before_the_first_round(self):
        self.client.force_login(self.anna)
        answer = self.client.post(reverse('lucky_reveal', args=[self.house.pk]), '{}', content_type='application/json').json()
        self.assertFalse(answer['ok'])
        self.assertNotIn('revealed', answer)


class WordsTests(SimpleTestCase):
    def test_what_comes_back(self):
        self.assertEqual(
            floor.gives_back(BY_SLUG['baccarat']), 'Gives back 98.94% on Bank, 98.76% on Player and 85.64% on Tie in the long run')
        self.assertEqual(
            floor.gives_back(BY_SLUG['blackjack']), 'Gives back 99.43% of the first bet, with the best choices, in the long run')

    def test_moves_in_words(self):
        self.assertEqual(floor.describe(Round(game='thorns', moves=['3', 0, 'stop'])), [
            'Chose 3 thorns', 'Turned over leaf 1', 'Stopped and took the win'])
        self.assertEqual(floor.describe(Round(game='video-poker', moves=['', [0, 2]])), ['Kept cards 1, 3'])
        self.assertEqual(floor.describe(Round(game='video-poker', moves=['', []])), ['Kept no cards'])
