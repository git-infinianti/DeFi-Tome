import copy
import json
import time
from decimal import Decimal

from django.db import transaction
from django.test import TestCase

from Practice.models import ChainAction

from . import game, proof
from .care import HOUR
from .models import Payout
from .test_game import PlayerMixin


class ProofTests(PlayerMixin, TestCase):
    options = {'units': 2, 'per_catch': Decimal('0.25'), 'grow_hours': 5}

    def collect(self, part=None, status='sent'):
        """What collecting does, without a network. part: how much the fund can pay. Returns the proof as others read it."""
        self.state()
        with transaction.atomic():
            keeper = game.locked_keeper(self.garden, self.user)
            proof.seal_care(keeper)
            amount = min(game.earned(keeper), part or game.earned(keeper))
            built = proof.build_proof(keeper, amount, 'address')
            number = Payout.objects.count()
            payout = Payout.objects.create(
                keeper=keeper, amount=amount, proof=built, proof_cid=f'cid{number}',
                action=ChainAction.objects.create(user=self.user, kind='x', summary='x', txid=f'payout{number}', status=status),
            )
            proof.open_entries(keeper).update(payout=payout)
            keeper.earned_sats -= proof.sats(amount)
            keeper.save()
        return json.loads(json.dumps(built))

    def play_a_day(self):
        self.hatch()
        self.wait(hours=3)
        self.act('feed', kind='sun')
        self.play_round(every=40)
        self.wait(hours=1)
        self.act('wipe')
        self.play_round(every=12)
        self.wait(hours=2)
        self.state()

    def assertRight(self, built):
        ok, findings = proof.check_proof(built)
        self.assertTrue(ok, findings)
        return findings

    def test_a_day_is_proved(self):
        self.play_a_day()
        built = self.collect()
        self.assertEqual([entry['kind'] for entry in built['entries']], ['round', 'round', 'care', 'grown'])
        findings = self.assertRight(built)
        self.assertEqual([label for label, _detail, _ok in findings], ['Rules', 'Rounds', 'Care', 'Growing up', 'Total'])
        self.assertNotIn('lena', json.dumps(built))
        self.assertEqual(built['previous'], '')

    def test_the_next_proof_goes_on_from_there(self):
        self.play_a_day()
        first = self.collect(part=Decimal('3.5'))
        self.assertRight(first)
        self.assertEqual(first['amount'], '3.5')
        self.wait(hours=1)
        self.act('feed', kind='moon')
        self.wait(hours=1)
        second = self.collect()
        self.assertRight(second)
        self.assertEqual((second['previous'], second['carried_in']), ('cid0', first['carried_out']))

    def test_entries_of_a_payment_that_failed_are_proved_again(self):
        self.play_a_day()
        first = self.collect()
        keeper = self.keeper()
        payout = keeper.payouts.get()
        payout.entries.update(payout=None)
        ChainAction.objects.filter(pk=payout.action_id).update(status='failed')
        keeper.earned_sats += proof.sats(payout.amount)
        keeper.save()
        again = self.collect()
        self.assertRight(again)
        self.assertEqual(again, first)

    def test_care_goes_on_after_a_pause(self):
        self.play_a_day()
        self.collect()
        self.wait(hours=1)
        game.pause(self.garden)
        self.wait(days=3)
        game.reopen(self.garden)
        self.wait(hours=1)
        built = self.collect()
        self.assertRight(built)
        self.assertEqual([entry['kind'] for entry in built['entries']], ['care', 'care'])

    def test_several_pets_in_one_proof(self):
        self.play_a_day()
        self.take_out()
        self.hatch()
        self.wait(hours=1)
        self.assertRight(self.collect())

    def test_a_quib_that_was_out_goes_on(self):
        self.play_a_day()
        self.collect()
        quib = self.take_out()
        self.wait(days=2)
        self.bring_in(quib)
        self.wait(hours=1)
        built = self.collect()
        self.assertIn('1 quib came into the game', dict((f[0], f[1]) for f in self.assertRight(built))['Care'])
        self.assertEqual(built['entries'][0]['data']['quib'], quib.asset)
        del built['entries'][0]['data']['brought_in']
        built['previous'] = ''
        self.assertFalse(proof.check_proof(built)[0])

    def test_a_move_that_never_happened_leaves_no_gap(self):
        self.play_a_day()
        quib = self.take_out()
        self.wait(hours=1)
        with transaction.atomic():
            game.resume_quib(game.locked_keeper(self.garden, self.user), quib)
        self.wait(hours=1)
        built = self.collect()
        self.assertRight(built)
        self.assertNotIn('brought_in', json.dumps(built))

    def test_a_proof_from_before_players_paid_all_fees(self):
        old = {key: value for key, value in self.garden.options.items() if not key.startswith('chance_')}
        self.garden.options = {**old, 'free_fees_per_day': 20}
        self.garden.save()
        self.play_a_day()
        built = self.collect()
        self.assertEqual(built['rules']['free_fees_per_day'], 20)
        self.assertRight(built)

    def test_leaving_is_proved(self):
        self.hatch()
        self.wait(hours=5)
        self.act('feed', kind='sun')
        self.let_go()
        quib = self.quib()
        document = json.loads(json.dumps(proof.leaving_proof(quib)))
        ok, findings = proof.check_leaving(document)
        self.assertTrue(ok, findings)
        self.assertIn(f'{quib.left_at:%d %b %Y, %H:%M}', findings[1][1])
        self.assertNotIn('lena', json.dumps(document))
        for edit in (
            lambda d: d.update(asset='PRACTICE#OTHER'),
            lambda d: d['entry']['data'].update(until=quib.left_at.timestamp() - 60),
            lambda d: d['entry']['data'].update(log=[]) or d['entry']['data'].update(until=d['entry']['data']['pet']['last_time']),
            lambda d: d['rules'].update(leave_hours=2),
            lambda d: d['entry'].update(kind='round'),
            lambda d: d['entry']['data']['pet'].update(stage=3),
        ):
            forged = copy.deepcopy(document)
            edit(forged)
            self.assertFalse(proof.check_leaving(forged)[0])
        for junk in ({}, [], None, 'x', {**document, 'entry': None}, {**document, 'rules': 5}):
            self.assertFalse(proof.check_leaving(junk)[0])

    def test_leaving_in_a_skip_is_proved(self):
        self.hatch()
        self.give(skip_day=5)
        self.act('use', item='skip_day')
        self.assertIn('left', self.act('use', item='skip_day')[0])
        self.assertEqual(self.quib().left_at, self.moment)
        ok, findings = proof.check_leaving(proof.leaving_proof(self.quib()))
        self.assertTrue(ok, findings)

    def test_forgeries_are_found(self):
        self.play_a_day()
        good = self.collect()
        round_, _second, care, grown = range(4)

        def change(label, edit):
            forged = copy.deepcopy(good)
            edit(forged)
            ok, findings = proof.check_proof(forged)
            self.assertFalse(ok, label)
            self.assertIn(label, [name for name, _detail, right in findings if not right], findings)

        change('Rules', lambda p: p['rules'].update(per_catch='9'))
        change('Rules', lambda p: p.update(coin='OTHER'))
        change('Rounds', lambda p: p['entries'][round_]['data'].update(score=999))
        change('Rounds', lambda p: p['entries'][round_]['data']['taps'].pop())
        change('Rounds', lambda p: p['entries'][round_]['data'].update(seed='00' * 32))
        change('Rounds', lambda p: p['entries'][round_].update(amount='100'))
        change('Rounds', lambda p: p['entries'][round_]['data'].update(counted=10 ** 6))
        change('Rounds', lambda p: p['entries'][round_]['data'].update(started=p['entries'][round_]['data']['ended'] - 5))
        change('Rounds', lambda p: p['entries'].insert(0, p['entries'][round_]))
        change('Care', lambda p: p['entries'][care].update(amount='77'))
        change('Care', lambda p: p['entries'][care]['data'].update(until=p['entries'][care]['data']['until'] + HOUR))
        change('Care', lambda p: p['entries'][care]['data']['log'].pop(0))
        change('Care', lambda p: p['entries'][care]['data']['pet'].update(care_sum=1e9))
        change('Care', lambda p: p['entries'].append(p['entries'][care]))
        change('Growing up', lambda p: p['entries'].append(p['entries'][grown]))
        change('Growing up', lambda p: p['entries'][grown]['data'].update(form='lunquib'))
        change('Growing up', lambda p: p['entries'][grown].update(amount='1000'))
        change('Total', lambda p: p.update(amount='1000'))
        change('Total', lambda p: p.update(carried_in='5', amount=proof.plain(Decimal(p['amount']) + 5)))
        for key in good:
            for junk in (None, [], 'x', -1, {}):
                forged = {**good, key: junk}
                if key not in ('game', 'to', 'previous'):
                    self.assertFalse(proof.check_proof(forged)[0], (key, junk))
        for junk in ({}, [], None, 'x', 5):
            self.assertFalse(proof.check_proof(junk)[0])

    def test_a_full_day_is_checked_quickly(self):
        self.hatch()
        for _ in range(8):
            self.wait(minutes=70)
            self.act('light', on=False)
            self.act('light', on=True)
            self.play_round(every=20)
        built = self.collect()
        started = time.perf_counter()
        self.assertRight(built)
        self.assertLess(time.perf_counter() - started, 0.5)

    def test_amounts_are_plain_text(self):
        self.assertEqual([proof.plain(Decimal(n)) for n in ('100', '2.50', '0', '0.00000001')], ['100', '2.5', '0', '0.00000001'])
