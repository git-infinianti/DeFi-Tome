"""An admin changes the rules of an open game, and proofs still check every reward with the rules it was earned under."""
import copy
import json
from decimal import Decimal

from django.test import TestCase

from Chain.chain import ChainError
from Chain.ledger_testing import fake_storage, storage_off
from Chain.models import LedgerEntry

from . import options, proof, rule_changes
from .models import Garden, ProofEntry
from .test_proof import ProofTests


class RuleChangeTests(ProofTests):
    """ProofTests with a rule change in the middle. All of its own tests run here too, without one."""

    def setUp(self):
        super().setUp()
        self.statements = self.enterContext(fake_storage([]))

    def change(self, reason='', **typed):
        changed = rule_changes.change_rules(self.garden, {key: str(value) for key, value in typed.items()}, reason)
        self.garden = Garden.objects.get(pk=self.garden.pk)
        return changed

    def test_rewards_before_and_after_a_change_are_both_proved(self):
        self.play_a_day()
        old_hash = self.garden.rules_hash
        self.assertEqual(self.change(care_per_hour='3', reason='Care pays too little'), {'care_per_hour': ('2', '3')})
        self.assertEqual(self.garden.rules['care_per_hour'], Decimal('3'))
        self.assertTrue(all(entry.data[proof.RULES] == old_hash for entry in ProofEntry.objects.filter(payout=None)))
        self.wait(hours=1)
        self.act('feed', kind='moon')
        self.wait(hours=1)
        built = self.collect()
        self.assertEqual(list(built['rule_sets']), [old_hash])
        self.assertEqual(built['rules_hash'], self.garden.rules_hash)
        old, new = built['entries'][0], built['entries'][-1]
        self.assertEqual((old['kind'], new['kind'], old['data'][proof.RULES], proof.RULES in new['data']), ('round', 'care', old_hash, False))
        findings = dict((label, detail) for label, detail, _ok in self.assertRight(built))
        self.assertIn('changed them 1 time', findings['Rules'])
        # New care is worth half as much again: checking it with the old rules fails.
        wrong = copy.deepcopy(built)
        wrong['entries'][-1]['data'][proof.RULES] = old_hash
        self.assertFalse(proof.check_proof(wrong)[0])
        # Nobody can swap the old rules for others.
        forged = copy.deepcopy(built)
        forged['rule_sets'][old_hash]['per_catch'] = '9'
        ok, found = proof.check_proof(forged)
        self.assertIn(('Rules', 'Earlier rules do not match their fingerprint.', False), found)
        missing = copy.deepcopy(built)
        del missing['rule_sets']
        self.assertFalse(proof.check_proof(missing)[0])

    def test_each_change_is_a_line_of_the_money_record(self):
        before = self.garden.rules_hash
        self.change(reason='testing', per_catch='0.5', grow_hours=6)
        lines = list(LedgerEntry.objects.order_by('number'))
        self.assertEqual([(line.kind, line.place, line.coin) for line in lines], [('rule', f'quibloom:{self.garden.pk}', self.garden.coin)] * 2)
        facts = [json.loads(line.statement) for line in lines]
        self.assertEqual([(one['rule'], one['before'], one['after']) for one in facts], [('per_catch', '0.25', '0.5'), ('grow_hours', 5, 6)])
        self.assertEqual({one['facts']['rules_before'] for one in facts}, {before})
        self.assertEqual({one['facts']['rules_after'] for one in facts}, {self.garden.rules_hash})
        self.assertEqual(self.garden.past_rules[before], options.to_json(options.from_json(self.garden.past_rules[before])))
        self.assertEqual(len(self.statements), 2)
        self.assertEqual([line.previous for line in lines], ['', lines[0].digest])

    def test_what_cant_change(self):
        before = self.garden.rules_hash
        for typed, problem in (
            ({'nothing': '1'}, 'can\'t be changed'), ({'per_catch': 'lots'}, 'enter a number'),
            ({'chance_uncommon': '90'}, 'cannot be more than 100'), ({'per_catch': '0.25'}, 'Nothing changed'),
        ):
            with self.assertRaisesMessage(ChainError, problem):
                rule_changes.change_rules(self.garden, typed)
        with storage_off(), self.assertRaisesMessage(ChainError, 'Nothing was changed'):
            rule_changes.change_rules(self.garden, {'per_catch': '1'})
        self.garden.refresh_from_db()
        self.assertEqual((self.garden.rules_hash, LedgerEntry.objects.count()), (before, 0))


del ProofTests  # so that its tests only run once, in test_proof.py


class PageTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        from User.testing import confirm_password_recently

        from .test_game import open_garden
        self.garden = open_garden(units=2)
        self.admin = get_user_model().objects.create_user('boss', password='pw-boss-123', is_staff=True)
        self.player = get_user_model().objects.create_user('lena', password='pw-lena-123')
        self.confirm = confirm_password_recently
        self.enterContext(fake_storage())

    def url(self):
        from django.urls import reverse
        return reverse('quibloom_manage_rules', args=[self.garden.pk])

    def test_an_admin_changes_the_rules_with_a_password(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url()), 'money record')
        typed = {f'rule-{option.key}': value for option in rule_changes.changeable(self.garden) for value in [options.to_json(self.garden.rules)[option.key]]}
        typed = {key: ('on' if value is True else '' if value is False else value) for key, value in typed.items()}
        asked = self.client.post(self.url(), {**typed, 'rule-per_catch': '3', 'reason': 'More for rounds'})
        self.assertContains(asked, 'change the rules of this game')
        self.confirm(self.client)
        self.client.post(self.url(), {**typed, 'rule-per_catch': '3', 'reason': 'More for rounds'}, follow=True)
        self.garden.refresh_from_db()
        self.assertEqual(options.from_json(self.garden.options)['per_catch'], 3)
        self.assertEqual(LedgerEntry.objects.get().place, f'quibloom:{self.garden.pk}')
        self.assertContains(self.client.get(self.url()), 'More for rounds')

    def test_players_cant(self):
        self.client.force_login(self.player)
        self.client.post(self.url(), {'rule-per_catch': '3'})
        self.assertFalse(LedgerEntry.objects.exists())
