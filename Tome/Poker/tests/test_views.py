from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse

from Poker import services
from Poker.models import PokerTable
from User.testing import confirm_password_recently

from .test_services import FreeTableMixin


class PokerPageTests(FreeTableMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.users[0])

    def test_pages_need_a_sign_in(self):
        table = self.started()
        self.client.logout()
        for name in ('poker_table', 'poker_state'):
            self.assertEqual(self.client.get(reverse(name, args=[table.pk])).status_code, 302)

    def test_open_free_table_without_a_password(self):
        response = self.client.post(
            reverse('poker_new'),
            {'name': 'Night', 'seat_count': '3', 'entry_evr': '0', 'turn_seconds': '30'}, follow=True,
        )
        self.assertContains(response, 'Night')
        self.assertContains(response, 'Send them this link')
        self.assertContains(response, '1 of 3 seats taken')

    def test_paid_table_and_seat_ask_for_the_password(self):
        response = self.client.post(
            reverse('poker_new'), {'seat_count': '3', 'entry_evr': '5', 'turn_seconds': '30'},
        )
        self.assertTemplateUsed(response, 'site/confirm_password.html')
        self.assertContains(response, 'Entry: 5 EVR')
        table = PokerTable.objects.create(name='Paid', host=self.users[1], entry_evr=Decimal('5'))
        response = self.client.post(reverse('poker_join', args=[table.pk]))
        self.assertTemplateUsed(response, 'site/confirm_password.html')
        self.assertEqual(table.seats.count(), 0)

    def test_bad_choices_are_explained(self):
        for fields in ({'seat_count': '9'}, {'entry_evr': '-3'}, {'turn_seconds': 'x'}, {'entry_evr': 'NaN'}):
            with self.subTest(fields=fields):
                confirm_password_recently(self.client)
                response = self.client.post(
                    reverse('poker_new'), {'seat_count': '3', 'entry_evr': '0', 'turn_seconds': '30', **fields},
                )
                self.assertContains(response, 'Choose', status_code=200)
        self.assertEqual(PokerTable.objects.count(), 0)

    def test_state_is_short_when_nothing_changed(self):
        table = self.started()
        url = reverse('poker_state', args=[table.pk])
        full = self.client.get(url).json()['table']
        self.assertEqual(len(full['seats']), 3)
        self.assertTrue(self.client.get(url, {'version': full['version']}).json()['table']['unchanged'])

    def test_move_over_http_reports_refusals(self):
        table = self.started()
        url = reverse('poker_act', args=[table.pk])
        answer = self.client.post(url, {'action': 'call', 'turn': '99'}).json()
        self.assertIn('moved on', answer['error'])
        self.assertEqual(len(answer['table']['seats']), 3)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_names_are_escaped(self):
        self.users[1].username = '<img src=x>'
        self.users[1].save()
        table = self.started()
        response = self.client.get(reverse('poker_table', args=[table.pk]))
        self.assertNotContains(response, '<img src=x>')

    def test_finished_page_lists_places_and_hands(self):
        table = self.started()
        self.play_out(table)
        response = self.client.get(reverse('poker_table', args=[table.pk]))
        self.assertContains(response, 'won the game')
        self.assertContains(response, reverse('poker_hand', args=[table.pk, 1]))

    def test_unknown_table(self):
        for name in ('poker_table', 'poker_state'):
            self.assertEqual(self.client.get(reverse(name, args=[999])).status_code, 404)

    def test_lobby_lists_open_tables_and_own_games(self):
        mine = services.open_table(self.users[0], 'Mine', 3)
        other = services.open_table(self.users[1], 'Theirs', 3)
        context = services.lobby_context(self.users[0])
        self.assertEqual(context['my_poker_tables'], [mine])
        self.assertEqual(context['open_poker_tables'], [other])


    def test_odd_entries_are_refused_without_doing_work(self):
        self.client.force_login(self.users[0])
        for entry in ('1e200000000', 'sNaN', 'NaN', 'Infinity', '-5', '3'):
            with self.subTest(entry=entry):
                response = self.client.post(reverse('poker_new'), {'entry_evr': entry, 'seat_count': 2, 'turn_seconds': 30})
                self.assertEqual(response.status_code, 200)
                self.assertLess(len(response.content), 100_000)
        self.assertFalse(PokerTable.objects.exists())


class RunPokerTablesTests(FreeTableMixin, TestCase):
    def test_command_finishes_abandoned_games(self):
        table = self.started()
        table.state['timeouts'] = {str(user.pk): services.AWAY_AFTER for user in self.users}
        table.save()
        out = StringIO()
        call_command('run_poker_tables', stdout=out)
        table.refresh_from_db()
        self.assertEqual(table.status, PokerTable.STATUS_FINISHED)
        self.assertIn('moved=1', out.getvalue())

    def test_command_reports_problems(self):
        self.started()
        with patch.object(services, 'tick', side_effect=RuntimeError('broken')), self.assertRaises(CommandError):
            call_command('run_poker_tables', stdout=StringIO(), stderr=StringIO())
