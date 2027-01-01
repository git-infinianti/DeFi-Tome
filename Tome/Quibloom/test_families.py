"""Quib families and retirement. The network is a small ledger, as in test_quibs.py."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from Chain.actions import fail_action
from Chain.chain import EVR, to_sats
from Chain.models import ChainAction, LedgerEntry
from Quibery.models import Clerk, Vault
from User.testing import confirm_password_recently
from Wallet.rpc import TransactionRejected

from . import coin, draw, families, game, options, quibs, retirement
from .care import EVOLVED, EVOLVED_FORMS
from .models import Garden, Quib, QuibMove
from .test_coin import CID, FEE, SPARK
from .test_quibs import QuibTestCase


class FamilyTestCase(QuibTestCase):
    def setUp(self):
        super().setUp()
        self.ledger['anna', EVR] = to_sats(200)
        self.add('anna', SPARK, to_sats(10_000))
        self.add(self.garden.pot.address, SPARK, -to_sats(10_000))

    def grown(self, user=None):
        """A grown quib in a wallet."""
        user = user or self.anna
        quib = self.hatched(user)
        quibs.take_out(self.garden, user)
        self.confirm()
        quib.refresh_from_db()
        Quib.objects.filter(pk=quib.pk).update(pet={**quib.pet, 'stage': EVOLVED, 'form': EVOLVED_FORMS[0]})
        quib.refresh_from_db()
        return quib

    def family(self, first=None, second=None, word='little one'):
        first, second = first or self.mum, second or self.dad
        egg = families.have_egg(self.garden, self.anna, first.pk, second.pk, word)
        self.confirm()
        quibs.settle(self.garden)
        return egg

    def change_options(self, **values):
        Garden.objects.filter(pk=self.garden.pk).update(options={**self.garden.options, **values})
        self.garden = Garden.objects.get(pk=self.garden.pk)


class FamilyTests(FamilyTestCase):
    def setUp(self):
        super().setUp()
        self.mum, self.dad = self.grown(), self.grown()
        self.upkeep_vault = self.garden.upkeep_vault.address

    def test_two_grown_quibs_have_an_egg(self):
        evr, spark, pot = self.held('anna', EVR), self.held('anna'), self.held(self.garden.pot.address)
        said = families.cost(self.garden, self.anna, (self.mum, self.dad))
        self.assertEqual((said['step'], said['evr'], said['coin'], said['burned'], said['to_fund']), (1, 15, 1000, 500, 500))
        self.assertTrue(said['enough'])
        egg = self.family()
        self.assertEqual((self.status(egg), egg.parents), ('playing', (self.mum, self.dad)))
        self.assertEqual(self.pet()['stage'], 0)
        # 15 to the interest fund, 5 that Evrmore destroys, what is set aside for the egg, and the fee.
        self.assertEqual(evr - self.held('anna', EVR), 15 + 5 + quibs.BURN_RESERVE + FEE)
        self.assertLessEqual(evr - self.held('anna', EVR), said['total'])
        self.assertEqual(self.held(self.upkeep_vault, EVR), 15)
        self.assertEqual((spark - self.held('anna'), self.held('burn'), self.held(self.garden.pot.address) - pot), (1000, 500, 500))
        # The parents moved to their holder, with the record of the family.
        self.assertEqual((self.held('anna', self.mum.asset), self.held('anna', self.dad.asset)), (1, 1))
        self.assertEqual((self.status(self.mum), self.status(self.dad)), ('out', 'out'))
        self.assertEqual((egg.family_cid, egg.family['egg'], [p['asset'] for p in egg.family['parents']]),
                         (CID, egg.asset, [self.mum.asset, self.dad.asset]))
        self.assertEqual(QuibMove.objects.filter(kind=QuibMove.KIND_PARENT).count(), 2)
        # The burned half is a line of the money record.
        line = LedgerEntry.objects.get(kind=LedgerEntry.KIND_BURN, coin=SPARK)
        self.assertEqual((line.amount, line.place), (500, f'quibloom:{self.garden.pk}'))
        self.assertEqual(families.eggs_of(self.mum), [(egg.asset, ChainAction.objects.get(kind='quibloom_family').created_at)])

    def test_the_metadata_names_both_parents_and_the_chances_follow_from_them(self):
        Quib.objects.filter(pk=self.mum.pk).update(rarity=3)
        Quib.objects.filter(pk=self.dad.pk).update(rarity=2)
        self.mum.refresh_from_db()
        self.dad.refresh_from_db()
        egg = self.family()
        metadata = next(document for document in self.stored if document.get('quibloom', {}).get('family'))
        record = json.loads(json.dumps(metadata['quibloom']))
        self.assertEqual(record['family']['parents'], [self.mum.asset, self.dad.asset])
        self.assertEqual(record['chances'], draw.family_chances(draw.chances(self.garden.rules), [3, 2]))
        self.assertIn(f'It hatched from an egg of {self.mum.asset} and {self.dad.asset}.', metadata['description'])
        ok, findings = draw.check_draw(record, egg.asset)
        self.assertTrue(ok, findings)
        self.assertIn('Family', [label for label, _detail, _ok in findings])
        # Anyone who changes the parents' levels gets other chances than the egg was drawn with.
        record['family']['parent_levels'] = [4, 4]
        self.assertFalse(draw.check_draw(record, egg.asset)[0])

    def test_family_chances(self):
        base = [55, 25, 13, 6, 1]
        self.assertEqual(draw.family_chances(base, [0, 0]), base)
        self.assertEqual(draw.family_chances(base, [2, 0]), [46, 31, 16, 6, 1])
        self.assertEqual(draw.family_chances(base, [3, 3]), [34, 37, 19, 9, 1])
        self.assertEqual(draw.family_chances([0, 40, 30, 20, 10], [4, 4]), [0, 10, 45, 30, 15])

    def test_each_egg_doubles_the_price_and_parents_rest(self):
        self.family()
        quibs.take_out(self.garden, self.anna)
        self.confirm()
        self.refuses('rests for 30 more days', families.offer, self.garden, self.anna, self.mum.pk, self.dad.pk)
        self.wait(days=31)
        with patch('Quibloom.families.timezone.now', lambda: self.moment):
            said = families.cost(self.garden, self.anna, (self.mum, self.dad))
            self.assertEqual((said['step'], said['evr'], said['coin'], said['burned']), (2, 30, 2000, 1000))
            third = self.grown()
            # With a parent that had no egg yet, only the other one's egg counts.
            self.assertEqual(families.price(self.garden, (self.mum, third))['step'], 2)

    def test_a_quib_has_only_so_many_eggs(self):
        self.change_options(family_eggs_most=1)
        self.family()
        quibs.take_out(self.garden, self.anna)
        self.confirm()
        self.refuses('the most that a quib can have here', families.offer, self.garden, self.anna, self.mum.pk, self.dad.pk)

    def test_who_cannot_be_a_parent(self):
        self.refuses('two different quibs', families.offer, self.garden, self.anna, self.mum.pk, self.mum.pk)
        self.refuses('in your wallet', families.offer, self.garden, self.ben, self.mum.pk, self.dad.pk)
        Quib.objects.filter(pk=self.dad.pk).update(pet={**self.dad.pet, 'stage': 1})
        self.refuses('Only fully grown quibs', families.offer, self.garden, self.anna, self.mum.pk, self.dad.pk)
        Quib.objects.filter(pk=self.dad.pk).update(pet={**self.dad.pet, 'stage': EVOLVED, 'form': EVOLVED_FORMS[0]})
        vault = Vault.objects.create(network_mode='testnet', user=self.anna)
        Clerk.objects.create(vault=vault, quib=self.dad, desk='teller')
        self.refuses('desk in the Quibery', families.offer, self.garden, self.anna, self.mum.pk, self.dad.pk)
        Clerk.objects.all().delete()
        # Someone who still looks after a quib in this game has no room for an egg.
        quibs.bring_in(self.garden, self.anna, self.dad.asset)
        self.confirm()
        self.refuses('', families.offer, self.garden, self.anna, self.mum.pk, self.dad.pk)

    def test_it_has_to_cost_something(self):
        self.ledger['anna', SPARK] = to_sats(999)
        self.refuses('You have', families.have_egg, self.garden, self.anna, self.mum.pk, self.dad.pk, 'x')
        self.assertIsNone(quibs.offer(self.garden, self.anna).asset)
        self.assertEqual(self.held('anna'), 999)

    def test_the_draw_is_fixed_with_its_parents(self):
        third = self.grown()
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', families.have_egg, self.garden, self.anna, self.mum.pk, self.dad.pk, 'x')
        egg = quibs.offer(self.garden, self.anna)
        self.assertEqual((egg.status, egg.parents), ('offered', (self.mum, self.dad)))
        self.refuses('already fixed for other parents', families.offer, self.garden, self.anna, self.mum.pk, third.pk)
        # Nor can it be had for the price of a plain quib.
        self.refuses('already drawn as the egg of', quibs.adopt, self.garden, self.anna, 'x')
        self.assertEqual(self.family(word='another').traits, egg.traits)

    def test_a_plain_quib_that_was_drawn_is_no_egg_of_two(self):
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', quibs.adopt, self.garden, self.anna, 'plain')
        self.refuses('without parents', families.offer, self.garden, self.anna, self.mum.pk, self.dad.pk)

    def test_one_that_never_happened_is_taken_back(self):
        egg = families.have_egg(self.garden, self.anna, self.mum.pk, self.dad.pk, 'lost one')
        fail_action(ChainAction.objects.get(kind='quibloom_family'), 'lost')
        self.assertEqual((self.status(egg), egg.parents), ('offered', (self.mum, self.dad)))
        self.assertEqual(families.eggs_of(self.mum), [])
        self.assertEqual(list(self.mum.children()), [])

    def test_games_from_before_have_no_families_or_retirement(self):
        old = options.from_json({})
        self.assertEqual((old['families'], old['retire_days'], old['retire_reward'], old['family_burn_percent']), (False, 0, 0, 0))
        Garden.objects.filter(pk=self.garden.pk).update(options={
            key: value for key, value in self.garden.options.items() if not key.startswith(('famil', 'retire'))
        })
        self.garden = Garden.objects.get(pk=self.garden.pk)
        self.refuses('cannot have eggs in this game', families.offer, self.garden, self.anna, self.mum.pk, self.dad.pk)

    def test_an_admin_cannot_make_eggs_free_of_the_coin(self):
        values = {key: str(value) for key, value in options.to_json(options.defaults()).items()}
        with self.assertRaisesMessage(options.OptionError, 'new quibs flood the game'):
            options.read({**values, 'families': 'on', 'family_coin': '0'}, 0)
        self.assertEqual(options.read({**values, 'family_coin': '0'}, 0)['families'], False)


class RetirementTests(FamilyTestCase):
    def setUp(self):
        super().setUp()
        self.old = self.grown()
        self.wait(days=366)
        self.moment_patch = patch('Quibloom.retirement.timezone.now', lambda: self.moment)
        self.moment_patch.start()
        self.addCleanup(self.moment_patch.stop)

    def test_a_keepsake_stays_in_the_wallet_and_does_nothing_more(self):
        self.assertEqual(retirement.quote(self.garden, self.anna, self.old)['problem'], '')
        retirement.retire(self.anna, self.old, retirement.KEEPSAKE)
        self.confirm()
        quibs.settle(self.garden)
        self.assertEqual((self.status(self.old), self.held('anna', self.old.asset)), ('retired', 1))
        self.assertEqual((self.old.retired_cid, self.old.retired['how'], self.old.retired['asset']), (CID, 'keepsake', self.old.asset))
        self.assertEqual(self.old.moves.last().kind, QuibMove.KIND_RETIRE)
        # It can't come into a game, have an egg or retire again.
        self.assertNotIn(self.old, quibs.movable(self.garden, self.anna))
        self.refuses('not a quib that can come into this game', quibs.bring_in, self.garden, self.anna, self.old.asset)
        self.assertEqual(families.why_not_parent(self.garden, self.old), 'Only a quib in a wallet can have an egg.')
        self.refuses('retired already', retirement.retire, self.anna, self.old, retirement.BURN)

    def test_burned_for_a_small_reward_from_the_fund(self):
        pot, spark = self.held(self.garden.pot.address), self.held('anna')
        self.assertGreater(pot, 200)
        self.assertEqual(retirement.quote(self.garden, self.anna, self.old)['reward'], 200)
        retirement.retire(self.anna, self.old, retirement.BURN)
        self.assertEqual((self.status(self.old), self.old.left_reason), ('left', 'retired'))
        self.assertEqual((self.held('burn', self.old.asset), self.held('anna') - spark, pot - self.held(self.garden.pot.address)), (1, 200, 200))
        self.assertEqual(self.old.retired['reward']['amount'], '200')
        self.assertTrue(LedgerEntry.objects.filter(kind=LedgerEntry.KIND_BURN, coin=self.old.asset, amount=1).exists())
        # Nobody else burns it again, and once the network has it, it is gone for good.
        self.assertEqual(quibs.burn_departed(self.garden), 0)
        self.confirm()
        quibs.settle(self.garden)
        self.assertEqual(self.status(self.old), 'burned')

    def test_the_reward_is_never_what_players_are_owed(self):
        held = self.held(self.garden.pot.address)
        self.earn(self.ben, held - 50)
        self.assertEqual(retirement.quote(self.garden, self.anna, self.old)['reward'], 50)
        Garden.objects.filter(pk=self.garden.pk).update(pace=5_000)
        self.old = Quib.objects.get(pk=self.old.pk)
        self.assertEqual(retirement.reward_for(self.old), 50)
        self.earn(self.ben, 100)
        self.assertEqual(retirement.reward_for(self.old), 0)
        retirement.retire(self.anna, self.old, retirement.BURN)
        self.assertEqual((self.held('burn', self.old.asset), self.old.retired['reward']['amount']), (1, '0'))

    def test_the_reward_slows_with_the_rewards(self):
        Garden.objects.filter(pk=self.garden.pk).update(pace=2_500)
        self.old = Quib.objects.get(pk=self.old.pk)
        self.assertEqual(retirement.reward_for(self.old), 50)

    def test_only_after_a_long_life(self):
        young = self.grown()
        self.assertIn('can retire from', retirement.why_not(young, self.moment))
        self.refuses('can retire from', retirement.retire, self.anna, young, retirement.KEEPSAKE)
        self.refuses('not in your wallet', retirement.retire, self.ben, self.old, retirement.KEEPSAKE)
        Quib.objects.filter(pk=self.old.pk).update(pet={**self.old.pet, 'stage': 1})
        self.old.refresh_from_db()
        self.refuses('fully grown', retirement.retire, self.anna, self.old, retirement.KEEPSAKE)

    def test_a_game_can_keep_its_quibs_from_retiring(self):
        self.change_options(retire_days=0)
        self.old = Quib.objects.get(pk=self.old.pk)
        self.assertEqual(retirement.why_not(self.old), 'Quibs of Meadow do not retire.')

    def test_one_that_never_happened_is_taken_back(self):
        retirement.retire(self.anna, self.old, retirement.BURN)
        fail_action(ChainAction.objects.get(kind='quibloom_retire_burn'), 'lost')
        self.assertEqual((self.status(self.old), self.old.left_reason, self.old.retired), ('out', '', {}))
        # The small ledger keeps what was sent, so the asset comes back by hand.
        self.add('burn', self.old.asset, -to_sats(1))
        self.add('anna', self.old.asset, to_sats(1))
        retirement.retire(self.anna, self.old, retirement.KEEPSAKE)
        fail_action(ChainAction.objects.get(kind='quibloom_retire'), 'lost')
        self.assertEqual(self.status(self.old), 'out')

    def test_the_record_keeps_its_family(self):
        mum, dad = self.old, self.grown()
        with patch('Quibloom.families.timezone.now', lambda: self.moment):
            egg = self.family(mum, dad)
        record = retirement.record_of(mum, retirement.KEEPSAKE, Decimal(0), 'anna')
        self.assertEqual((record['children'], record['parents'], record['reward']), ([egg.asset], [], None))
        self.assertEqual(record['made'][:10], str((self.moment - timedelta(days=366)).date()))


class CoinMetadataTests(FamilyTestCase):
    def test_the_coin_says_what_families_and_retirement_cost(self):
        terms = coin._family_terms(self.garden.rules)
        self.assertIn('15 EVR to the interest fund and 1000 of this coin', terms['families'])
        self.assertIn('365 days after it was made', terms['retirement'])
        self.assertEqual(coin._family_terms(options.from_json({})), {})
        self.assertIsInstance(game, object)


class PageTests(FamilyTestCase):
    def setUp(self):
        super().setUp()
        self.mum, self.dad = self.grown(), self.grown()
        self.client.force_login(self.anna)
        confirm_password_recently(self.client)
        self.url = reverse('quibloom_family', args=[self.garden.pk])

    def test_the_wizard_goes_step_by_step(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'Choose the parents')
        self.assertContains(page, f'value="{self.mum.pk}"')
        chosen = {'first': self.mum.pk, 'second': self.dad.pk}
        page = self.client.get(self.url, {**chosen, 'step': 'price'})
        self.assertContains(page, 'What can be in the egg')
        self.assertContains(page, 'to the reward fund')
        self.assertContains(page, 'Next: your word')
        page = self.client.get(self.url, {**chosen, 'step': 'word'})
        self.assertContains(page, 'Your word')
        # Without the box ticked nothing is paid.
        page = self.client.post(self.url, {**chosen, 'step': 'word', 'word': 'hi'})
        self.assertContains(page, 'Tick this box first')
        self.assertFalse(ChainAction.objects.filter(kind='quibloom_family').exists())
        page = self.client.post(self.url, {**chosen, 'step': 'word', 'word': 'hi', 'agree': 'yes'})
        self.assertRedirects(page, reverse('quibloom', args=[self.garden.pk]), fetch_redirect_response=False)
        egg = Quib.objects.get(parent_a=self.mum)
        self.confirm()
        quibs.settle(self.garden)
        page = self.client.get(reverse('quibloom_quib', args=[self.mum.pk]))
        self.assertContains(page, 'Its family')
        self.assertContains(page, reverse('quibloom_quib', args=[egg.pk]))
        self.assertContains(page, 'Had an egg')
        # The passport tells the same, with links to each other's passports.
        page = self.client.get(reverse('quibloom_passport', args=[egg.pk]))
        self.assertContains(page, 'Hatched from an egg of two quibs')
        self.assertContains(page, reverse('quibloom_passport', args=[self.mum.pk]))
        self.assertContains(self.client.get(reverse('quibloom_passport', args=[self.mum.pk])), 'Had an egg')

    def test_the_new_quib_page_offers_an_egg_of_two(self):
        self.assertContains(self.client.get(reverse('quibloom_new', args=[self.garden.pk])), 'Choose two parents')

    def test_retiring_from_its_page(self):
        self.wait(days=366)
        # The clock of the tests is the site's clock, so the session from a year ago is over.
        self.client.force_login(self.anna)
        confirm_password_recently(self.client)
        url = reverse('quibloom_retire', args=[self.mum.pk])
        with patch('Quibloom.retirement.timezone.now', lambda: self.moment):
            self.assertContains(self.client.get(reverse('quibloom_quib', args=[self.mum.pk])), 'Retire it')
            page = self.client.get(url)
            self.assertContains(page, 'Burn it for 200')
            page = self.client.post(url, {'how': 'keepsake', 'agree': 'yes'})
        self.assertRedirects(page, reverse('quibloom_quib', args=[self.mum.pk]), fetch_redirect_response=False)
        self.assertEqual(self.status(self.mum), 'retired')
        page = self.client.get(reverse('quibloom_quib', args=[self.mum.pk]))
        self.assertContains(page, 'kept as a keepsake')
        self.assertContains(page, 'The whole record')
        self.assertContains(self.client.get(reverse('quibloom_passport', args=[self.mum.pk])), 'Retired as a keepsake')

    def test_a_young_quib_cannot_retire_yet(self):
        self.assertContains(self.client.get(reverse('quibloom_retire', args=[self.mum.pk])), 'can retire from')
