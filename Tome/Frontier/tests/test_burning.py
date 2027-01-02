"""Coins that towns destroy, and rules that admins change in a town that is open."""
import json

from Chain.chain import ChainError
from Chain.ledger_testing import fake_storage, storage_off
from Chain.models import LedgerEntry
from Frontier import burning, deeds, open as opening
from Frontier.models import Deed, Land
from Frontier.testing import SATS, TownCase


class BurningTests(TownCase):
    CHOSEN = {'fee_burn_percent': 30}

    def test_a_share_of_each_fee_is_destroyed(self):
        ann = self.player('ann', coin=150)
        chest = self.has('chest')
        self.do(ann, 'guild_found', name='Moon Owls', crest=0)
        self.assertEqual((self.has(ann), self.has('chest'), self.has(burning.BURNED)), (50 * SATS, chest + 70 * SATS, 30 * SATS))
        self.assertEqual(burning.destroyed(self.land), 30 * SATS)

    def test_only_the_on_chain_settlement_can_depart_retired_coins(self):
        import pathlib
        import re
        moves_out = re.compile(r"(move|depart)\(\s*(burning\.)?(BURNED|'burned')")
        for source in pathlib.Path('Frontier').rglob('*.py'):
            if source.name == 'burning.py':
                self.assertEqual(len(moves_out.findall(source.read_text())), 1, source)
                self.assertIn('turn.depart(' + 'BURNED, COIN, sats)', source.read_text())
            else:
                self.assertIsNone(moves_out.search(source.read_text()), source)


class OldTownTests(TownCase):
    """A town from before there were burns keeps giving every fee to the chest."""

    def test_no_option_means_no_burn(self):
        from Frontier import options
        stored = {key: value for key, value in self.land.options.items() if key != 'fee_burn_percent'}
        self.assertEqual(options.from_json(stored)['fee_burn_percent'], 0)


class RuleChangeTests(TownCase):
    def setUp(self):
        super().setUp()
        self.statements = self.enterContext(fake_storage([]))

    def test_an_admin_changes_a_rule_and_guards_do_it_again(self):
        ann = self.player('ann', coin=300)
        before = self.land.rules_hash
        changed = opening.change_rules(self.land, {'fee_burn_percent': '50', 'guild_price': '80'}, reason='Too many coins')
        self.assertEqual(changed, {'fee_burn_percent': ('0', '50'), 'guild_price': ('100', '80')})
        self.land = Land.objects.get(pk=self.land.pk)
        self.assertNotEqual(self.land.rules_hash, before)
        self.assertEqual(opening.rules_hashes(self.land), [before, self.land.rules_hash])
        self.do(ann, 'guild_found', name='Moon Owls', crest=0)
        self.assertEqual((self.has(ann), self.has(burning.BURNED)), (220 * SATS, 40 * SATS))
        lines = LedgerEntry.objects.order_by('number')
        self.assertEqual([(line.kind, line.place) for line in lines], [('rule', f'frontier:{self.land.pk}')] * 2)
        facts = json.loads(lines[0].statement)
        self.assertEqual((facts['before'], facts['after'], facts['reason'], facts['by']), ('0', '50', 'Too many coins', 'a site admin'))
        self.assertEqual(facts['facts']['rules_after'], self.land.rules_hash)
        self.assertEqual(lines[1].previous, lines[0].digest)
        # tearDown replays every deed, the change of the rules too, in an empty town.

    def test_what_cant_change(self):
        for typed, problem in (
            ({'stall_seed': '20'}, 'can\'t be changed'), ({'nothing': '1'}, 'can\'t be changed'),
            ({'fee_burn_percent': '101'}, 'from 0 to 100'), ({'guild_price': '100'}, 'Nothing changed'),
        ):
            with self.assertRaisesMessage(ChainError, problem):
                opening.change_rules(self.land, typed)
        self.assertFalse(LedgerEntry.objects.exists())

    def test_nothing_changes_while_file_storage_is_off(self):
        before = self.land.rules_hash
        with storage_off(), self.assertRaisesMessage(ChainError, 'Nothing was changed'):
            opening.change_rules(self.land, {'guild_price': '80'})
        self.assertEqual((Land.objects.get(pk=self.land.pk).rules_hash, LedgerEntry.objects.count()), (before, 0))

    def test_a_guard_refuses_a_change_of_a_fixed_rule(self):
        opening.change_rules(self.land, {'guild_price': '80'})
        deed = Deed.objects.filter(land=self.land).order_by('-number').first()
        body = json.loads(deed.body)
        body['data']['options']['stall_seed'] = 20
        with self.assertRaisesMessage(ValueError, 'can\'t change'):
            with self.captureOnCommitCallbacks():
                from Frontier.turn import take_turn
                with take_turn(self.land) as turn:
                    body['data']['before'] = turn.land.rules_hash
                    deeds.change_rules(turn, body['data'])
