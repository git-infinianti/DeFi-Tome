"""The admin's setting for whether coins the site makes can be added to later."""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import DatabaseError
from django.test import TestCase
from django.urls import reverse

from Chain.chain import AtomicTransaction, Party
from Chain.ledger_testing import fake_storage
from User.testing import confirm_password_recently

from . import coin_supply
from .models import NewCoinSupply


def _issue(kind='sub', **extra):
    owner = Party(keys={'owner': 'key'}, change='owner')
    build = AtomicTransaction(owner)
    name = {'main': 'ROOT', 'sub': 'ROOT/BERRY', 'unique': 'ROOT#ONE', 'channel': 'ROOT~NEWS'}[kind]
    build.issue_asset(kind, name, 'pot', quantity=10, owner=owner, **extra)
    return build


class SettingTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'pw-admin-123')
        self.enterContext(fake_storage())

    def test_new_coins_are_reissuable_until_an_admin_fixes_them(self):
        self.assertTrue(coin_supply.new_coins_reissuable())
        coin_supply.set_fixed(True, self.admin)
        self.assertFalse(coin_supply.new_coins_reissuable())
        coin_supply.set_fixed(False, self.admin)
        self.assertTrue(coin_supply.new_coins_reissuable())
        self.assertEqual(NewCoinSupply.objects.count(), 1)

    def test_a_database_that_cant_be_read_keeps_them_reissuable(self):
        with patch.object(NewCoinSupply.objects, 'filter', side_effect=DatabaseError):
            self.assertTrue(coin_supply.new_coins_reissuable())

    def test_forms_say_what_the_setting_says(self):
        self.assertEqual(coin_supply.supply_help('All of them start in the town.'), 'All of them start in the town. The site can make more later.')
        coin_supply.set_fixed(True, self.admin)
        self.assertEqual(coin_supply.supply_help('All of them start in the town.'), 'All of them start in the town. No more can ever be made.')


class IssueTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'pw-admin-123')
        self.enterContext(fake_storage())

    def test_coins_follow_the_setting(self):
        for kind in ('main', 'sub'):
            build = _issue(kind)
            self.assertTrue(build.issue['reissuable'], kind)
            payload = build._issue_payload()['issue']
            self.assertEqual((payload['reissuable'], payload['remintable']), (1, 1))
        coin_supply.set_fixed(True, self.admin)
        build = _issue('sub')
        self.assertFalse(build.issue['reissuable'])
        self.assertNotIn('remintable', build._issue_payload()['issue'])

    def test_a_choice_that_was_made_wins(self):
        self.assertFalse(_issue('sub', reissuable=False).issue['reissuable'])
        coin_supply.set_fixed(True, self.admin)
        self.assertTrue(_issue('sub', reissuable=True).issue['reissuable'])

    def test_items_and_channels_never_are(self):
        for kind in ('unique', 'channel'):
            self.assertFalse(_issue(kind).issue['reissuable'], kind)
            self.assertFalse(_issue(kind, reissuable=True).issue['reissuable'], kind)


class PageTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'pw-admin-123')
        self.staff = User.objects.create_user('staff', password='pw-staff-123', is_staff=True)
        self.enterContext(fake_storage())

    def test_an_admin_changes_it_with_a_password(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('settings')), 'Fix the supply of new coins')
        asked = self.client.post(reverse('new_coin_supply'), {'supply': 'fixed'})
        self.assertContains(asked, 'change whether new coins can be added to later')
        self.assertTrue(coin_supply.new_coins_reissuable())
        confirm_password_recently(self.client)
        self.client.post(reverse('new_coin_supply'), {'supply': 'fixed'})
        self.assertFalse(coin_supply.new_coins_reissuable())
        self.assertContains(self.client.get(reverse('settings')), 'Make new coins reissuable')
        self.client.post(reverse('new_coin_supply'), {'supply': 'reissuable'})
        self.assertTrue(coin_supply.new_coins_reissuable())

    def test_only_admins_see_or_use_it(self):
        self.client.force_login(self.staff)
        self.assertNotContains(self.client.get(reverse('settings')), 'Fix the supply of new coins')
        confirm_password_recently(self.client)
        self.client.post(reverse('new_coin_supply'), {'supply': 'fixed'})
        self.assertTrue(coin_supply.new_coins_reissuable())


class MoneyRecordTests(TestCase):
    """Changing the setting is a rule of the site's money, so it goes in the money record first."""

    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'pw-admin-123')

    def test_a_change_is_a_line_of_the_money_record(self):
        from Chain.models import LedgerEntry
        with fake_storage():
            coin_supply.set_fixed(True, self.admin, reason='testing')
            coin_supply.set_fixed(True, self.admin)
        line = LedgerEntry.objects.get()
        self.assertEqual((line.kind, line.place), ('rule', 'site'))
        self.assertIn('"before":"reissuable"', line.statement)
        self.assertIn('"after":"fixed"', line.statement)
        self.assertIn('"reason":"testing"', line.statement)
        self.assertNotIn('admin@example.com', line.statement)

    def test_nothing_changes_while_file_storage_is_off(self):
        from Chain.ledger import RecordUnavailable
        from Chain.ledger_testing import storage_off
        with storage_off(), self.assertRaises(RecordUnavailable):
            coin_supply.set_fixed(True, self.admin)
        self.assertTrue(coin_supply.new_coins_reissuable())
