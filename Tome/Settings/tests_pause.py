"""The admin's switch that pauses sending to the network without a restart."""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import DatabaseError
from django.test import TestCase
from django.urls import reverse

from Tome.rpc_client import BroadcastBlockedError, assert_broadcast_allowed
from User.testing import confirm_password_recently

from . import alerts, pause
from .models import SendingPause


class PauseTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'pw-admin-123')
        self.staff = User.objects.create_user('staff', password='pw-staff-123', is_staff=True)

    def test_nothing_is_sent_while_paused(self):
        assert_broadcast_allowed('sendrawtransaction', 'testnet')
        pause.set_paused(True, self.admin, '  node   looks wrong ')
        with self.assertRaisesMessage(BroadcastBlockedError, 'paused by an admin of this site: node looks wrong'):
            assert_broadcast_allowed('sendrawtransaction', 'testnet')
        with self.assertRaises(BroadcastBlockedError):
            assert_broadcast_allowed('sendrawtransaction', 'mainnet')
        # Reading is not sending.
        assert_broadcast_allowed('getblockcount', 'testnet')
        pause.set_paused(False, self.admin)
        assert_broadcast_allowed('sendrawtransaction', 'testnet')
        self.assertEqual(SendingPause.objects.get().reason, 'node looks wrong')

    def test_a_database_that_cant_be_read_does_not_pause(self):
        with patch.object(SendingPause.objects, 'filter', side_effect=DatabaseError('gone')):
            self.assertEqual(pause.blocked_reason(), '')

    def test_an_admin_pauses_without_a_password_and_resumes_with_one(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse('settings'))
        self.assertContains(page, 'Pause sending')
        self.client.post(reverse('sending_pause'), {'action': 'pause', 'reason': 'checking a swap'})
        self.assertTrue(SendingPause.objects.get().is_paused)
        self.assertContains(self.client.get(reverse('settings')), 'Paused by admin since')
        asked = self.client.post(reverse('sending_pause'), {'action': 'resume'})
        self.assertContains(asked, 'start sending to the network again')
        self.assertTrue(SendingPause.objects.get().is_paused)
        confirm_password_recently(self.client)
        self.client.post(reverse('sending_pause'), {'action': 'resume'})
        self.assertFalse(SendingPause.objects.get().is_paused)

    def test_only_admins_see_or_use_it(self):
        self.client.force_login(self.staff)
        self.assertNotContains(self.client.get(reverse('settings')), 'Pause sending')
        self.client.post(reverse('sending_pause'), {'action': 'pause'})
        self.assertFalse(SendingPause.objects.exists())

    def test_staff_are_told_while_it_lasts(self):
        self.assertEqual(alerts.sending_paused(), [])
        pause.set_paused(True, self.admin, 'drill')
        [problem] = alerts.sending_paused()
        self.assertEqual(problem.key, 'sending:paused')
        self.assertIn('paused by admin since', problem.message)
        self.assertIn(': drill.', problem.message)
        pause.set_paused(False, self.admin)
        self.assertEqual(alerts.sending_paused(), [])
