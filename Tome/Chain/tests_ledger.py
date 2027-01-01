"""The money record: every mint, burn and rule change, chained and public."""
import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import ledger
from .ledger_testing import fake_cid, fake_storage, storage_off
from .models import ChainAction, LedgerEntry


class LedgerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('admin')
        self.stored = self.enterContext(fake_storage([]))

    def action(self, txid, status=ChainAction.STATUS_SENT):
        return ChainAction.objects.create(user=self.user, kind='test', summary='test', txid=txid, status=status)

    def test_lines_are_chained_and_can_be_checked(self):
        made = ledger.note(ledger.MINT, action=self.action('a1'), coin='ROOT/SPARK', amount=Decimal(100), place='quibloom:1', what='Made 100', by=ledger.ADMIN)
        burned = ledger.note(ledger.BURN, action=self.action('a2'), coin='ROOT/SPARK', amount=Decimal('2.5'), place='quibloom:1', what='Burned', by='Eaddress')
        rule = ledger.note(ledger.RULE, place='site', what='A rule', by=ledger.ADMIN, rule='x', before=1, after=2, reason='why not')
        self.assertEqual([line.number for line in (made, burned, rule)], [1, 2, 3])
        self.assertEqual((made.previous, burned.previous, rule.previous), ('', made.digest, burned.digest))
        self.assertEqual((made.cid, burned.txid), (fake_cid(made.statement), 'a2'))
        self.assertEqual(len(self.stored), 3)
        entries = LedgerEntry.objects.order_by('number')
        self.assertIsNone(ledger.check(entries))
        self.assertEqual(ledger.head(), (3, rule.digest))
        LedgerEntry.objects.filter(pk=burned.pk).update(statement=burned.statement.replace('2.5', '0.5'))
        self.assertEqual(ledger.check(LedgerEntry.objects.order_by('number')), 2)

    def test_a_failed_transaction_counts_for_nothing_but_stays(self):
        ledger.note(ledger.MINT, action=self.action('a1'), coin='ROOT/SPARK', amount=Decimal(100), place='p', what='w', by=ledger.ADMIN)
        failed = self.action('a2', status=ChainAction.STATUS_FAILED)
        ledger.note(ledger.BURN, action=failed, coin='ROOT/SPARK', amount=Decimal(40), place='p', what='w', by='E')
        ledger.note(ledger.BURN, action=self.action('a3'), coin='ROOT/SPARK', amount=Decimal(10), place='p', what='w', by='E')
        self.assertEqual(ledger.totals('ROOT/SPARK'), (100, 10))
        # A failed action can give up its id later. The line keeps the one it was written with.
        ChainAction.objects.filter(pk=failed.pk).update(txid='failed-2')
        self.assertIsNone(ledger.check(LedgerEntry.objects.order_by('number')))

    def test_statements_wait_for_file_storage_and_the_record_stays_the_same(self):
        with storage_off():
            line = ledger.note(ledger.BURN, coin='ROOT/SPARK', amount=Decimal(1), place='p', what='w', by='E')
            self.assertEqual(line.cid, '')
            with self.assertRaises(ledger.RecordUnavailable):
                ledger.prepare(ledger.RULE, place='site', what='w', by=ledger.ADMIN, rule='x', before=1, after=2, required=True)
            self.assertEqual(ledger.store_waiting(), 0)
        digest = line.digest
        self.assertEqual(ledger.store_waiting(), 1)
        line.refresh_from_db()
        self.assertEqual((line.cid, line.digest), (fake_cid(line.statement), digest))

    def test_statements_name_nobody(self):
        line = ledger.note(ledger.RULE, place='site', what='w', by=ledger.ADMIN, rule='x', before=1, after=2)
        facts = json.loads(line.statement)
        self.assertEqual((facts['by'], facts['record'], facts['kind']), ('a site admin', ledger.TITLE, 'rule'))
        self.assertNotIn('admin"', line.statement.replace('site admin', ''))

    def test_the_page_and_the_file_are_for_anybody(self):
        ledger.note(ledger.MINT, action=self.action('a1'), coin='ROOT/SPARK', amount=Decimal(100), place='p', what='Made 100 ROOT/SPARK', by=ledger.ADMIN)
        ledger.note(ledger.RULE, place='site', what='Changed a rule', by=ledger.ADMIN, rule='x', before=1, after=2, reason='Too much money')
        page = self.client.get(reverse('money_record'))
        self.assertContains(page, 'Made 100 ROOT/SPARK')
        self.assertContains(page, 'Too much money')
        self.assertNotContains(page, 'does not add up')
        self.assertContains(self.client.get(reverse('money_record') + '?kind=rule'), 'Changed a rule')
        data = self.client.get(reverse('money_record_json')).json()
        self.assertEqual([line['n'] for line in data['lines']], [1, 2])
        self.assertEqual(data['lines'][1]['previous'], data['lines'][0]['digest'])
        self.assertEqual(self.client.get(reverse('money_record_json') + '?after=1').json()['lines'][0]['n'], 2)

    def test_policy_terms_for_metadata(self):
        ledger.note(ledger.MINT, action=self.action('a1'), coin='ROOT/SPARK', amount=Decimal(100), place='p', what='w', by=ledger.ADMIN)
        terms = ledger.policy_terms('ROOT/SPARK', making=Decimal(50))
        self.assertEqual((terms['made_in_all'], terms['destroyed_in_all'], terms['record']['lines']), ('150', '0', 1))
        self.assertEqual(ledger.policy_terms(None, making=Decimal(7))['made_in_all'], '7')
