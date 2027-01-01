"""Keeper's marks. The network is stood in for here; scripts/chain_scenarios has the real one."""
import copy
from types import SimpleNamespace
from unittest.mock import patch

from django.db import transaction
from django.test import TestCase
from django.urls import reverse

from Chain.chain import ChainError

from . import game, marks, proof
from .care import DAY, HOUR
from .test_game import PlayerMixin


class GoodDayTests(PlayerMixin, TestCase):
    options = {'units': 2, 'grow_hours': 5}

    def sealed(self):
        with transaction.atomic():
            proof.seal_care(game.locked_keeper(self.garden, self.user))
        return marks.evidence(self.user)

    def test_care_is_played_again_day_by_day_without_losing_any(self):
        self.hatch()
        for _ in range(6):
            self.wait(hours=5)
            self.act('light', on=False)
            self.act('light', on=True)
        self.state()
        entries = self.sealed()
        self.assertTrue(entries, 'sealed care of a quib is evidence')
        counted = 0.0
        for entry in entries:
            data, values = entry['data'], marks.options.from_json(entry['rules'])
            whole = proof.play_care(data['pet'], data['log'], data['until'], values).care_points
            by_day = marks._points_by_day(data['pet'], data['log'], data['until'], values)
            self.assertAlmostEqual(sum(by_day.values()), whole, delta=max(whole * 0.01, 1))
            self.assertTrue(all(int(data['pet']['last_time'] // DAY) <= day <= int(data['until'] // DAY) for day in by_day))
            counted += whole
        self.assertGreater(counted, HOUR, 'the quib was cared for')

    def test_forged_rules_are_refused(self):
        self.hatch()
        self.wait(hours=3)
        self.state()
        entries = self.sealed()
        forged = copy.deepcopy(entries)
        forged[0]['rules'] = {**forged[0]['rules'], 'care_per_hour': '999'}
        with self.assertRaises(ValueError):
            marks.good_days(forged)

    def test_only_care_of_a_quib_counts(self):
        self.hatch()
        self.wait(hours=3)
        self.state()
        entries = self.sealed()
        for entry in entries:
            entry['data'].pop('quib', None)
        self.assertEqual(marks.good_days(entries), [])


class CountingTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def entries(self, *days):
        return [{'game': 'G', 'coin': 'EVR', 'rules': {}, 'rules_hash': 'h', 'data': {'quib': 'Q#1', 'pet': {}, 'log': [], 'until': 0, 'day': day}} for day in days]

    def count(self, entries, points):
        with patch('Quibloom.marks.proof.rules_hash', return_value='h'), \
                patch('Quibloom.marks._points_by_day', side_effect=lambda pet, log, until, values: points.pop(0)):
            return marks.good_days(entries)

    def test_a_good_day_needs_twelve_hours_of_care_from_all_quibs_together(self):
        # Two quibs on day 5 with 7 hours each make a good day; 11 hours on day 6 don't.
        days = self.count(self.entries(1, 2, 3), [{5: 7 * HOUR}, {5: 7 * HOUR, 6: 11 * HOUR}, {7: 12 * HOUR}])
        self.assertEqual(days, [5, 7])

    def test_the_levels_follow_the_steps_of_interest(self):
        self.assertEqual([days for _code, days, _title in marks.LEVELS], [90, 180, 365])
        self.assertIsNone(marks.level_for(89))
        self.assertEqual(marks.level_for(90)[0], 'STEADY')
        self.assertEqual(marks.level_for(364)[0], 'DEVOTED')
        self.assertEqual(marks.level_for(400)[0], 'ELDER')

    def test_a_proof_is_played_again(self):
        entries = self.entries(1)
        doc = {'entries': entries, 'good_days': [5], 'days_needed': 1, 'title': 'T'}
        with patch('Quibloom.marks.good_days', return_value=[5]):
            self.assertTrue(marks.check(doc)[0])
            self.assertFalse(marks.check({**doc, 'good_days': [5, 6]})[0])
            self.assertFalse(marks.check({**doc, 'days_needed': 2})[0])
        self.assertFalse(marks.check({'entries': 'junk', 'good_days': []})[0])

    def test_names_fit_evrmore(self):
        issuer = SimpleNamespace(root_name='ABCDEFGHIJKLMNOP')
        for name, _days, _title in marks.pieces(issuer):
            self.assertLessEqual(len(name), 31, name)
        self.assertEqual(marks.level_badge(issuer, 'ELDER'), '#ABCDEFGHIJKLMNOP_KEEP/#ELDER')


class ClaimTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        self.user = get_user_model().objects.create_user('kit', password='pass12345')
        self.issuer = SimpleNamespace(root_name='ROOT', treasury=SimpleNamespace(address='treasury'))
        self.tags, self.made = {}, {'#ROOT_KEEP', '#ROOT_KEEP/#STEADY', '#ROOT_KEEP/#DEVOTED'}
        self.days = list(range(200))
        for target, stand_in in {
            'Quibloom.marks.require_issuer': lambda: self.issuer,
            'Quibloom.marks.call': lambda method, name: {'name': name} if name in self.made else None,
            'Quibloom.marks.evidence': lambda user: ['entry'],
            'Quibloom.marks.good_days': lambda entries: self.days,
            'Quibloom.marks.clubs.badge_addresses': lambda user: ['at-kit'],
            'Quibloom.marks.clubs.badges_on': lambda addresses: sorted(self.tags.get(addresses[0], ())),
            'Quibloom.marks.store_asset_metadata': lambda doc: 'QmProof',
            'Quibloom.marks.user_party': lambda user: f'party-{user.username}',
            'Quibloom.marks.treasury_party': lambda issuer: 'treasury-party',
        }.items():
            self.enterContext(patch(target, stand_in))
        self.build = self.enterContext(patch('Quibloom.marks.AtomicTransaction'))
        self.perform = self.enterContext(patch('Quibloom.marks.perform', return_value=SimpleNamespace(status='sent')))

    def test_the_highest_level_earned_goes_on_with_its_proof_and_the_player_pays(self):
        marks.claim(self.user)
        self.build.assert_called_once_with('party-kit')
        self.build.return_value.tag.assert_called_once_with('treasury-party', '#ROOT_KEEP/#DEVOTED', ['at-kit'], message='QmProof')
        args, kwargs = self.perform.call_args
        self.assertEqual(args[:2], (self.user, marks.CLAIM))
        self.assertEqual(kwargs['details'], {'badge': '#ROOT_KEEP/#DEVOTED', 'proof_cid': 'QmProof', 'days': 200})

    def test_too_few_good_days(self):
        self.days = list(range(89))
        with self.assertRaisesMessage(ChainError, 'The first mark needs 90'):
            marks.claim(self.user)
        self.perform.assert_not_called()

    def test_a_level_that_is_not_made_yet(self):
        self.days = list(range(365))
        with self.assertRaisesMessage(ChainError, 'not made on this network yet'):
            marks.claim(self.user)

    def test_nobody_gets_the_same_or_a_lower_level_twice(self):
        self.tags['at-kit'] = {'#ROOT_KEEP/#DEVOTED'}
        with self.assertRaisesMessage(ChainError, 'have this mark already'):
            marks.claim(self.user)
        self.tags['at-kit'] = {'#ROOT_KEEP/#STEADY'}
        marks.claim(self.user)
        self.build.return_value.tag.assert_called_once()

    def test_one_at_a_time(self):
        from Chain.models import ChainAction
        ChainAction.objects.create(user=self.user, kind=marks.CLAIM, summary='x', status=ChainAction.STATUS_SENT)
        with self.assertRaisesMessage(ChainError, 'still on its way'):
            marks.claim(self.user)


class SetUpTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        self.admin = get_user_model().objects.create_user('ada', password='pass12345', is_staff=True)
        self.issuer = SimpleNamespace(root_name='ROOT', treasury=SimpleNamespace(address='treasury'))
        self.made = set()
        for target, stand_in in {
            'Quibloom.marks.require_issuer': lambda: self.issuer,
            'Quibloom.marks.call': lambda method, name: {'name': name} if name in self.made else None,
            'Quibloom.marks.publish_metadata': lambda asset, **kw: self.published.append((asset, kw)) or 'QmDetails',
            'Quibloom.marks.user_party': lambda user: 'admin-party',
            'Quibloom.marks.treasury_party': lambda issuer: 'treasury-party',
        }.items():
            self.enterContext(patch(target, stand_in))
        self.published = []
        self.build = self.enterContext(patch('Quibloom.marks.AtomicTransaction'))
        self.perform = self.enterContext(patch('Quibloom.marks.perform', return_value=SimpleNamespace(status='sent')))

    def test_the_badge_comes_first_then_each_level_under_it(self):
        marks.set_up_next(self.admin)
        self.build.return_value.issue_asset.assert_called_once_with('qualifier', '#ROOT_KEEP', 'treasury', metadata_cid='QmDetails')
        self.assertEqual(self.published[-1][1]['kind'], 'qualifier')
        self.made.add('#ROOT_KEEP')
        self.build.reset_mock()
        marks.set_up_next(self.admin)
        self.build.return_value.issue_asset.assert_called_once_with(
            'sub_qualifier', '#ROOT_KEEP/#STEADY', 'treasury', metadata_cid='QmDetails', owner='treasury-party')
        self.assertEqual(self.published[-1][1]['terms']['good_days_needed'], '90')

    def test_all_made(self):
        self.made = {name for name, _days, _title in marks.pieces(self.issuer)}
        with self.assertRaisesMessage(ChainError, 'all made'):
            marks.set_up_next(self.admin)



class PageTests(TestCase):
    def test_anyone_reads_every_kind(self):
        with patch('Quibloom.showcase.marks.setup_state', return_value=None):
            page = self.client.get(reverse('quib_assets'))
        for text in ('Restricted asset', 'Sub-qualifier', 'Toll (Evrmore 2.0)', 'Message channel', 'Keeper&#x27;s marks', 'Sign in'):
            self.assertContains(page, text)

    def test_a_player_sees_their_assets_and_marks(self):
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.create_user('pip', password='pass12345')
        self.client.force_login(user)
        look = {'days': 120, 'address': 'at-pip', 'cost': 0.1, 'good_day_hours': 12, 'waiting': False, 'levels': [
            {'badge': '#ROOT_KEEP/#STEADY', 'days': 90, 'title': 'Steady keeper', 'is_earned': True, 'has_it': False, 'is_ready': True}]}
        with patch('Quibloom.showcase.marks.look', return_value=look), \
                patch('Quibloom.showcase.clubs.purse', return_value={'ROOT#QUIB-1': 1, 'ROOT/SPARK': 5}), \
                patch('Quibloom.showcase.clubs.badge_addresses', return_value=['at-pip']), \
                patch('Quibloom.showcase.clubs.badges_on', return_value=['#OWLS']):
            page = self.client.get(reverse('quib_assets'))
        for text in ('ROOT#QUIB-1', 'ROOT/SPARK', '#OWLS', '120', 'You have earned it', 'value="claim"'):
            self.assertContains(page, text)
        self.assertNotContains(page, 'value="set_up"')

    def test_kinds_by_name(self):
        from .showcase import kind_of
        self.assertEqual(
            [kind_of(name) for name in ('ROOT', 'ROOT/A', 'ROOT#1', 'ROOT~NEWS', '#B', '#B/#C', '$M', 'ROOT!')],
            ['main', 'sub', 'unique', 'channel', 'qualifier', 'sub_qualifier', 'restricted', 'owner'],
        )

    def test_claiming_needs_a_password(self):
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.create_user('pip', password='pass12345')
        self.client.force_login(user)
        with patch('Quibloom.showcase.marks.claim') as claim:
            self.client.post(reverse('quib_assets_act'), {'do': 'claim'})
        claim.assert_not_called()


class WizardTests(TestCase):
    """Making the keeper's marks step by step."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from django.core.cache import cache
        cache.clear()
        self.admin = get_user_model().objects.create_user('ada', password='pass12345', is_staff=True)
        self.issuer = SimpleNamespace(root_name='ROOT', treasury=SimpleNamespace(address='treasury'))
        self.made = set()
        for target, stand_in in {
            'Quibloom.marks.get_issuer': lambda: self.issuer,
            'Quibloom.marks.require_issuer': lambda: self.issuer,
            'Quibloom.marks.call': lambda method, name: {'name': name} if name in self.made else None,
            'Quibloom.marks.publish_metadata': lambda asset, **kw: 'QmDetails',
            'Quibloom.marks.user_party': lambda user: 'admin-party',
            'Quibloom.marks.treasury_party': lambda issuer: 'treasury-party',
        }.items():
            self.enterContext(patch(target, stand_in))
        self.build = self.enterContext(patch('Quibloom.marks.AtomicTransaction'))
        self.perform = self.enterContext(patch('Quibloom.marks.perform', return_value=SimpleNamespace(status='sent', summary='x')))

    def states(self):
        return [(step['name'].rpartition('/')[2] or step['name'], step['is_made'], step['is_waiting'], step['is_next']) for step in marks.setup_state()]

    def test_one_step_is_next_at_a_time(self):
        from Chain.models import ChainAction
        self.assertEqual([one[1:] for one in self.states()], [(False, False, True)] + [(False, False, False)] * 3)
        ChainAction.objects.create(user=self.admin, kind=marks.SET_UP, summary='x', status=ChainAction.STATUS_SENT, details={'name': '#ROOT_KEEP'})
        self.assertEqual([one[1:] for one in self.states()], [(False, True, False)] + [(False, False, False)] * 3)
        ChainAction.objects.update(status=ChainAction.STATUS_CONFIRMED)
        self.made.add('#ROOT_KEEP')
        self.assertEqual([one[1:] for one in self.states()], [(True, False, False), (False, False, True), (False, False, False), (False, False, False)])

    def test_a_step_that_was_not_shown_is_not_made(self):
        self.made.add('#ROOT_KEEP')
        with self.assertRaisesMessage(ChainError, 'Nothing was made'):
            marks.set_up_next(self.admin, '#ROOT_KEEP')
        self.perform.assert_not_called()
        marks.set_up_next(self.admin, '#ROOT_KEEP/#STEADY')
        self.perform.assert_called_once()

    def test_the_page_shows_the_current_step_and_its_metadata(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse('quib_assets_marks'))
        for text in ('Step 1 of 4', '#ROOT_KEEP', '1,000', 'value="set_up"', 'name="step" value="#ROOT_KEEP"', '1,300'):
            self.assertContains(page, text)
        self.made = {name for name, _days, _title in marks.pieces(self.issuer)}
        self.assertContains(self.client.get(reverse('quib_assets_marks')), 'All 4 steps are done')

    def test_only_admins_and_only_with_a_password(self):
        from django.contrib.auth import get_user_model
        from User.testing import confirm_password_recently
        player = get_user_model().objects.create_user('pip', password='pass12345')
        self.client.force_login(player)
        self.assertEqual(self.client.get(reverse('quib_assets_marks')).status_code, 404)
        self.client.force_login(self.admin)
        self.client.post(reverse('quib_assets_marks'), {'do': 'set_up', 'step': '#ROOT_KEEP', 'number': '1'})
        self.perform.assert_not_called()
        confirm_password_recently(self.client)
        self.client.post(reverse('quib_assets_marks'), {'do': 'set_up', 'step': '#ROOT_KEEP', 'number': '1'})
        self.perform.assert_called_once()
