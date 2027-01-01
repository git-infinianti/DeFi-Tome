"""Towns that several sites guard, without a network. scripts/chain_scenarios/guards.py does it with real ones."""
import json
import sqlite3
import tempfile
import time
from contextlib import closing
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase
from django.urls import reverse

from Frontier import deeds, guards, play, wharf
from Frontier.models import Deed
from Frontier.testing import SATS, TownCase
from Frontier.turn import take_turn, totals


class LockTests(SimpleTestCase):
    KEYS = ['02' + f'{number:02x}' * 32 for number in range(1, 10)]

    def test_more_than_half_have_to_sign(self):
        self.assertEqual([guards.needed_of(count) for count in (3, 4, 5, 9)], [2, 3, 3, 5])
        needed, keys = guards.read_script(guards.script_for(self.KEYS[:4]))
        self.assertEqual((needed, sorted(keys)), (3, self.KEYS[:4]))

    def test_a_lock_that_opens_too_easily_is_not_read(self):
        script = guards.script_for(self.KEYS[:3])
        self.assertTrue(script.startswith('52'))
        for wrong in ('51' + script[2:], script[:-2] + 'ac', script + '00', '', '00'):
            with self.assertRaises((ValueError, IndexError)):
                guards.read_script(wrong)

    def test_packed_deeds_can_not_fill_the_memory(self):
        texts = ['{"a":"ü"}', '{"b":2}']
        self.assertEqual(guards.unpack(guards.pack(texts)), texts)
        with self.assertRaises(ValueError):
            guards.unpack(guards.pack(['x' * 1000]), most=500)


class ReplayTests(TownCase):
    """In a process and a database of its own, as a guard does it."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch('Frontier.guards.folder', lambda: Path(folder.name)))
        self.keeping = SimpleNamespace(pk=1, number=0)

    def with_coins(self):
        ann = self.player('ann')
        data = {'unit': 'coin', 'sats': 500 * SATS, 'txid': 'ab' * 32, 'shipment': 1}
        with take_turn(self.land, ann, self.time, deed=('come_in', data)) as turn:
            wharf._come_in(turn, data)
        return ann

    def rows(self):
        texts = list(Deed.objects.filter(land=self.land).order_by('number').values_list('number', 'body', 'digest'))
        return [[number, body, texts[place - 1][2] if place else ''] for place, (number, body, _digest) in enumerate(texts)]

    def replay(self, rows):
        found = guards.replay(self.keeping, rows)
        self.keeping.number = found['number']
        return found

    def test_it_comes_out_the_same_in_parts(self):
        ann = self.with_coins()
        play.act(self.land, ann.user, 'trade', {'good': 'berry', 'side': 'buy', 'amount': '20', 'least': '0.01', 'key': 'a'})
        rows = self.rows()
        self.assertEqual(self.replay(rows[:3])['number'], 3)
        found = self.replay(rows)
        self.assertEqual((found['number'], found['problem']), (len(rows), ''))
        self.assertEqual(found['held'], totals(self.land))

    def test_a_site_that_followed_the_town_before_an_update(self):
        """Its database of the town has neither the tables nor the columns that came since."""
        ann = self.with_coins()
        self.replay(self.rows())
        with closing(sqlite3.connect(guards.folder() / f'{self.keeping.pk}.sqlite3')) as old:
            for table in ('lease', 'pantry', 'wear'):
                old.execute(f'DROP TABLE "Frontier_{table}"')
            old.execute('ALTER TABLE "Frontier_settler" DROP COLUMN "next_home"')
            old.commit()
        play.act(self.land, ann.user, 'trade', {'good': 'berry', 'side': 'buy', 'amount': '20', 'least': '0.01', 'key': 'a'})
        rows = self.rows()
        found = self.replay(rows)
        self.assertEqual((found['number'], found['problem'], found['held']), (len(rows), '', totals(self.land)))

    def test_what_was_held_is_told_again(self):
        """The payment behind a move may need a block more until it can be looked up."""
        self.with_coins()
        data = {'pot': 'x', 'script': '', 'txid': ''}
        with take_turn(self.land, now=self.time, deed=('guarded', data)) as turn:
            guards.set_guarded(turn, data)
        rows = self.rows()
        held = {str(rows[-1][0]): totals(self.land)}
        self.assertEqual(self.replay(rows)['facts'], held)
        self.assertEqual(self.replay(rows)['facts'], held)

    def test_anybody_can_check_the_file(self):
        self.with_coins()
        page = self.client.get(reverse('frontier_record', args=[self.land.pk]))
        self.assertContains(page, 'Something came from a wallet')
        body = b''.join(self.client.get(reverse('frontier_record_file', args=[self.land.pk])).streaming_content).decode()
        with tempfile.TemporaryDirectory() as folder:
            file, said = Path(folder) / 'record.jsonl', StringIO()
            file.write_text(body, encoding='utf-8')
            call_command('frontier_check', str(file), stdout=said)
            self.assertIn(deeds.last_of(self.land).digest, said.getvalue())
            file.write_text(body.replace('50000000000', '50000000001'), encoding='utf-8')
            with self.assertRaisesMessage(CommandError, 'WRONG'):
                call_command('frontier_check', str(file), stdout=said)

    def test_a_deed_that_never_happened_is_found(self):
        ann = self.with_coins()
        play.act(self.land, ann.user, 'trade', {'good': 'berry', 'side': 'buy', 'amount': '20', 'least': '0.01', 'key': 'a'})
        rows = self.rows()
        body = json.loads(rows[-1][1])
        body['data']['amount'] = '600'
        rows[-1][1] = deeds.pack(body)
        found = self.replay(rows)
        self.assertEqual(found['number'], len(rows) - 1)
        self.assertTrue(found['problem'])


class LookingUpTests(SimpleTestCase):
    """What a guard compares with its own node."""

    POT, COIN = 'pot', 'TOWN/COIN'

    def setUp(self):
        self.blocks, self.paid = {}, []
        self.sent = {'in': ([('ann', 5)], [('pot', 5)]), 'out': ([('pot', 100)], [('ann', 1), ('pot', 99)]), 'ann': ([], [('ann', 5)])}
        self.enterContext(patch('Frontier.guards.call', self.call))
        self.enterContext(patch('Frontier.guards._count', lambda _keeping, name, _number, **_more: self.paid.append(name)))
        self.keeping = SimpleNamespace(pot=self.POT, script='00', wares={'coin': self.COIN}, town=1)

    def call(self, what, *asked):
        if what == 'getblockcount':
            return 1000
        if what == 'getblockhash':
            return f'hash{asked[0]}'
        if what == 'getblock':
            return {'time': self.blocks.get(asked[0], 0)}
        # Every transaction spends the whole of one with all that it spends in it.
        name = asked[0]
        spent = name.startswith('spent ')
        came, went = self.sent[name.removeprefix('spent ')]
        outputs = [{'scriptPubKey': {'addresses': [who], 'asset': {'name': self.COIN, 'amount': amount}}} for who, amount in (came if spent else went)]
        return {'confirmations': 1, 'vout': outputs, 'vin': [{'txid': f'spent {name}', 'vout': place} for place in range(len(came))]}

    def look(self, what, data, at=0, **more):
        guards._look_up(self.keeping, 7, {'what': what, 'data': data, 'at': at, **more}, None)

    def test_a_payment(self):
        self.look('come_in', {'txid': 'in', 'unit': 'coin', 'sats': 5 * SATS})
        self.assertEqual(self.paid, ['in'])
        with self.assertRaisesMessage(deeds.Broken, 'did not come in'):
            self.look('come_in', {'txid': 'in', 'unit': 'coin', 'sats': 6 * SATS})

    def test_rent_of_the_helper_and_of_the_night_district(self):
        """Also a guarded town rents out its helper and gets rent from its casino. Each is a payment that must really be there."""
        for what in ('helper_hired', 'night_rent'):
            self.paid.clear()
            self.look(what, {'txid': 'in', 'unit': 'coin', 'sats': 5 * SATS, 'shipment': 1})
            self.assertEqual(self.paid, ['in'])
            with self.subTest(what), self.assertRaisesMessage(deeds.Broken, 'did not come in'):
                self.look(what, {'txid': 'in', 'unit': 'coin', 'sats': 6 * SATS, 'shipment': 1})
        # Opening or closing the district moves nothing that the rules don't decide.
        self.look('night', {'open': True, 'name': 'Casino'})

    def test_change_is_no_payment(self):
        with self.assertRaisesMessage(deeds.Broken, 'did not come in'):
            self.look('come_in', {'txid': 'out', 'unit': 'coin', 'sats': 99 * SATS})

    def test_nothing_else_brings_coins(self):
        for what in ('opened', 'begin', 'come_back', 'unnamed'):
            with self.assertRaisesMessage(deeds.Broken, 'any more'):
                self.look(what, {'wares': {}})

    def test_the_time_does_not_run_ahead(self):
        self.look('tick', {}, at=int(time.time()))
        with self.assertRaises(guards.Later):
            self.look('tick', {}, at=int(time.time()) + 3600)

    def test_a_draw_from_a_known_block(self):
        now = int(time.time())
        self.blocks['hash910'] = now - 300
        self.look('tick', {}, at=now, tip=900)
        self.look('tick', {}, at=now, tip=995)
        self.blocks['hash910'] = now - 9000
        with self.assertRaisesMessage(deeds.Broken, 'known already'):
            self.look('tick', {}, at=now, tip=900)
        with self.assertRaisesMessage(deeds.Broken, 'another one'):
            self.look('tick', {}, at=now, blocks={'900': 'other'})


class EvrTests(SimpleTestCase):
    """EVR is not an asset: it also pays for the network, and comes back to the wallet of the player."""

    def setUp(self):
        # Transaction -> its outputs as (who, asset or None, amount). 'pay' spends the first output of 'pot' and of 'wallet'.
        self.sent = {'pot': [('pot', None, 10)], 'wallet': [('ann', None, 3)], 'goods': [('pot', 'TOWN/COIN', 50)], 'pay': [], 'rune': [('burn', 'ROOT#RUNE-1', 1)]}
        self.spends = {'pay': ['pot', 'wallet']}
        self.enterContext(patch('Frontier.guards.call', self.call))
        self.enterContext(patch('Frontier.guards._resolve_burn_address', lambda _name: 'burn'))
        self.keeping = SimpleNamespace(pot='pot', script='00', wares={'coin': 'TOWN/COIN'}, town=1)

    def call(self, what, name, *_more):
        return {
            'confirmations': 1, 'vin': [{'txid': one, 'vout': 0} for one in self.spends.get(name, ())],
            'vout': [{'value': 0 if asset else amount, 'scriptPubKey': {'addresses': [who], **({'asset': {'name': asset, 'amount': amount}} if asset else {})}}
                     for who, asset, amount in self.sent[name]],
        }

    def check(self, *outputs, sats=4 * SATS):
        self.sent['pay'] = outputs
        return guards._check_payment(self.keeping, {'raw': 'pay', 'unit': 'evr', 'to': 'ann', 'sats': sats})

    def test_the_player_pays_the_fee(self):
        self.assertEqual(self.check(('ann', None, 4), ('pot', None, 6), ('ann', None, 2)), [('pot', 0)])

    def test_the_town_never_does(self):
        for outputs in (
            [('ann', None, 4), ('pot', None, 5), ('ann', None, 3)],  # the fee from the town
            [('ann', None, 4), ('pot', None, 5), ('site', None, 3)],  # something for its site
            [('site', None, 4), ('pot', None, 6), ('ann', None, 2)],  # all of it for somebody else
        ):
            with self.subTest(outputs), self.assertRaisesMessage(deeds.Broken, 'not what the player had'):
                self.check(*outputs)

    def test_nothing_else_of_the_town_comes_along(self):
        self.spends['pay'] = ['pot', 'goods']
        with self.assertRaisesMessage(deeds.Broken, 'something else of the town'):
            self.check(('ann', None, 4), ('pot', None, 6), ('site', 'TOWN/COIN', 50))

    def test_what_comes_back_to_the_town_is_no_payment(self):
        self.sent['pay'] = [('pot', None, 6), ('ann', None, 6)]
        self.assertEqual(guards._paid('pay', 'pot')['EVR'], -4 * SATS)

    def test_a_rune_that_comes_back_was_given_up(self):
        data = {'was': 'coming', 'is': 'here', 'txid': 'rune', 'asset': 'ROOT#RUNE-1'}
        guards._look_up(self.keeping, 7, {'what': 'rune_moves', 'data': data, 'at': 0}, None)
        with self.assertRaisesMessage(deeds.Broken, 'not given up'):
            guards._look_up(self.keeping, 7, {'what': 'rune_moves', 'data': {**data, 'asset': 'ROOT#RUNE-2'}, 'at': 0}, None)
