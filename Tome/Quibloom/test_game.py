import json
import threading
import time
from datetime import datetime, timedelta
from datetime import timezone as datetime_timezone
from decimal import Decimal
from itertools import count
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import OperationalError, connection, transaction
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from Chain.models import ChainAction
from Wallet.models import UserWallet, WalletAddress

from . import art, draw, game, options, proof, rules
from .care import EGG, EVOLVED, GONE, HOUR
from .models import Garden, Keeper, ProofEntry, Quib, QuibMove
from .test_round import play
from .test_draw import TEST_BLOCK

NOON = datetime(2026, 12, 28, 12, tzinfo=datetime_timezone.utc)
_numbers = count(1)


# How a game was opened before upkeep was in EVR.
UPKEEP_IN_COIN = {
    'upkeep_in': 'coin', 'upkeep_day': Decimal(10), 'upkeep_week': Decimal(60), 'upkeep_month': Decimal(220),
    'upkeep_year': Decimal(2400), 'care_hours': 0, 'fund_days': 0,
}


# Every reward pays in full: no quib earns more than another, and nothing is damped.
FLAT = {
    **{f'power_{side}_{level}': 100 for side in ('low', 'high') for level in options.POWERS}, 'damp_percent': 0,
}


def open_garden(*, units=0, coin='PRACTICE/SPARK', **values):
    """An open game, without a network. values: options that are not the default, or not FLAT."""
    number = next(_numbers)
    admin = get_user_model().objects.create_user(f'admin{number}')
    pot = WalletAddress.objects.create(
        wallet=UserWallet.objects.create(user=admin, entropy='x'), address=f'pot{number}', wif='x', account=0, index=0,
    )
    chosen = options.to_json({**options.defaults(), **FLAT, **values})
    return Garden.objects.create(
        title=f'Garden {number}', coin=coin, coin_name=coin.split('/')[-1], units=units, options=chosen,
        rules_hash=proof.rules_hash(chosen, coin), pot=pot, status=Garden.STATUS_OPEN, created_by=admin,
        open_action=ChainAction.objects.create(user=admin, kind='test', summary='test', txid=f'garden{number}'),
    )


def give_quib(garden, user):
    """A quib as it is once its asset was paid for. Its egg is in the game."""
    secret = draw.new_secret()
    block = {**TEST_BLOCK, 'network': garden.network_mode}
    commitment = draw.commitment(secret, block=block)
    asset = f'PRACTICE#QUIB-{commitment[:8].upper()}'
    rarity, traits = draw.draw(secret, 'word', asset, draw.chances(garden.rules), block=block)
    with transaction.atomic():
        keeper = game.locked_keeper(garden, user)
        quib = Quib.objects.create(
            garden=garden, keeper=keeper, status=Quib.STATUS_MAKING, secret=secret, commitment=commitment, draw_block=block,
            word='word', rarity=rarity, traits=traits, looks_key=draw.looks_key(traits), asset=asset,
        )
        game.start_quib(keeper, quib)
    return quib


class PlayerMixin:
    """A player in one game, with a clock that only the test moves."""

    options = {}

    def setUp(self):
        self.user = get_user_model().objects.create_user('lena', password='pass12345')
        self.garden = open_garden(**self.options)
        self.moment = NOON
        clock = patch('Quibloom.game.timezone.now', side_effect=lambda: self.moment)
        clock.start()
        self.addCleanup(clock.stop)

    def wait(self, **duration):
        self.moment += timedelta(**duration)

    def visit(self):
        return game.visit(self.garden, self.user)

    def state(self):
        return self.visit()[1]

    def act(self, action, **data):
        return game.act(self.garden, self.user, action, data)

    def refused(self, action, **data):
        with self.assertRaises(game.GameError) as caught:
            self.act(action, **data)
        return str(caught.exception)

    def hatch(self, utc_offset=0):
        """Hatch a quib. A player who has none gets one first."""
        if game.needs_quib(game.keeper_for(self.garden, self.user)):
            give_quib(self.garden, self.user)
        return self.act('hatch', utc_offset=utc_offset)

    def play_round(self, **how):
        """Play a whole round in real time. Returns (the round, what round_end gave)."""
        drawn = self.act('round_start', width=328, height=500)[1]['round']
        played = play(drawn['seed'], net=drawn['net'], **how)
        self.wait(seconds=played.clock / 60)
        return played, self.act('round_end', taps=played.taps, end=played.clock)

    def keeper(self):
        return Keeper.objects.get(garden=self.garden, user=self.user)

    def change_keeper(self, **values):
        Keeper.objects.filter(garden=self.garden, user=self.user).update(**values)

    def change_pet(self, **values):
        """Change the pet, in a new stretch of care."""
        keeper = self.keeper()
        keeper.pet.update(values)
        keeper.care_from = keeper.pet if keeper.pet['stage'] in (1, 2) else {}
        keeper.care_log = []
        keeper.save()

    def quib(self):
        return Quib.objects.filter(garden=self.garden, keeper__user=self.user).last()

    def take_out(self):
        """What taking a quib out means in the game, without a network."""
        with transaction.atomic():
            keeper = game.locked_keeper(self.garden, self.user)
            quib = game.current_quib(keeper)
            quib.pet, quib.status = game.stop_quib(keeper), Quib.STATUS_OUT
            quib.save()
        return quib

    def bring_in(self, quib, user=None):
        with transaction.atomic():
            keeper = game.locked_keeper(self.garden, user or self.user)
            number = next(_numbers)
            QuibMove.objects.create(quib=quib, keeper=keeper, kind=QuibMove.KIND_BRING_IN, action=ChainAction.objects.create(
                user=keeper.user, kind='test', summary='test', txid=f'bring{number}', status='sent',
            ))
            game.resume_quib(keeper, quib)

    def let_go(self):
        """The pet leaves for good, after days alone."""
        self.wait(days=10)
        return self.visit()

    def give(self, **items):
        with transaction.atomic():
            game.add_items(game.locked_keeper(self.garden, self.user), items)


class CareTests(PlayerMixin, TestCase):
    def test_a_new_player_needs_a_quib_and_gets_a_starter_bag(self):
        state = self.state()
        self.assertEqual((state['needs_quib'], state['quib'], state['next_baby']), (True, None, ''))
        self.assertEqual(state['pet']['stage'], EGG)
        self.assertIn('24 hours', state['burn_rule'])
        self.assertEqual({item: n for item, n in state['bag'].items() if n}, rules.STARTER)
        self.assertEqual(state['now'], NOON.timestamp())
        self.assertEqual((state['earned'], state['catches_left_today']), ('0', 200))
        self.assertEqual((state['coin'], state['prices']['skip_hour'], state['per_catch']), ('SPARK', '250', '1'))
        self.assertEqual((state['round'], state['paused'], state['speed_percent']), (None, False, 100))

    def test_feeding_and_wiping_use_up_items_unless_refused(self):
        self.hatch()
        self.refused('feed', kind='sun')
        self.refused('wipe')
        self.assertEqual(self.keeper().bag, rules.STARTER)
        self.wait(hours=4)
        events, state = self.act('feed', kind='sun')
        self.assertEqual(events, ['fed_sun'])
        food_gain = state['pet'].get('trait_stats', {}).get('food_gain', 0)
        self.assertAlmostEqual(state['pet']['food'], 100 - 4 * 14 + 25 * (1 + food_gain / 100))
        self.act('use', item='moon_drop')
        events, state = self.act('use', item='cloth')
        self.assertEqual(events, ['wiped'])
        self.assertEqual([state['bag'][item] for item in rules.STARTER], [3, 3, 2])

    def test_an_empty_bag_is_refused(self):
        self.hatch()
        self.wait(hours=4)
        self.change_keeper(bag={})
        self.assertIn('sun drop', self.refused('feed', kind='sun'))
        self.refused('wipe')
        for item in rules.ITEMS:
            self.refused('use', item=item)

    def test_light(self):
        self.hatch()
        self.assertEqual(self.act('light', on=False)[0], ['light'])
        events, state = self.act('light', on=False)
        self.assertEqual((events, state['pet']['light_on']), ([], False))

    def test_every_other_item(self):
        self.hatch()
        self.wait(hours=6)
        self.give(**{item: 2 for item in rules.PRICES if item not in rules.STARTER})
        pet = self.act('use', item='big_sun')[1]['pet']
        food_gain = pet.get('trait_stats', {}).get('food_gain', 0)
        fed = 16 + 50 * (1 + food_gain / 100)
        self.assertAlmostEqual(pet['food'], fed)
        self.assertEqual(self.act('use', item='soft_brush')[1]['pet']['clean'], 100)
        self.refused('use', item='soft_brush')
        self.assertEqual(self.act('use', item='night_timer')[1]['pet']['night_timer'], 3)
        self.refused('use', item='night_timer')
        self.assertTrue(self.act('use', item='spark_net')[1]['net_armed'])
        self.refused('use', item='spark_net')
        events, state = self.act('use', item='skip_hour')
        self.assertEqual(events, ['used_skip_hour'])
        self.assertAlmostEqual(state['pet']['food'], fed - 14)
        self.assertEqual({state['bag'][item] for item in ('big_sun', 'soft_brush', 'night_timer', 'spark_net', 'skip_hour')}, {1})

    def test_nothing_works_without_a_living_pet(self):
        self.give(skip_day=5)
        for stage in (EGG, GONE):
            self.change_pet(stage=stage)
            for action, data in (('feed', {'kind': 'sun'}), ('wipe', {}), ('light', {'on': True}),
                                 ('round_start', {'width': 328, 'height': 500}), ('use', {'item': 'skip_day'})):
                self.refused(action, **data)


class HelpTests(PlayerMixin, TestCase):
    def test_one_gift_a_day_from_seven_in_the_morning(self):
        self.hatch()
        self.wait(hours=18, minutes=59)
        self.assertFalse(self.state()['gift'])
        self.wait(minutes=1)
        state = self.state()
        self.assertTrue(state['gift'])
        self.assertEqual([state['bag'][item] for item in rules.STARTER], [5, 5, 4])
        self.assertFalse(self.state()['gift'])

    def test_the_gift_does_not_overfill_the_bag(self):
        self.hatch()
        self.give(sun_drop=99, moon_drop=99, cloth=99)
        self.wait(hours=20)
        state = self.state()
        self.assertFalse(state['gift'])
        self.assertEqual(state['bag']['cloth'], rules.BASIC_MAX)

    def test_changing_time_zones_gives_no_extra_gifts(self):
        self.hatch(-14 * HOUR)
        gifts = 0
        for offset in (14, -14, 14, -14, 14):
            self.take_out()
            self.hatch(offset * HOUR)
            gifts += self.state()['gift']
        self.assertLessEqual(gifts, 2)
        self.assertLessEqual(self.keeper().bag['sun_drop'], 6)

    def test_rescue_only_when_the_bag_has_nothing(self):
        self.hatch()
        empty = {'food': 0.0, 'joy': 0.0, 'clean': 0.0}
        self.change_pet(**empty)
        self.assertFalse(self.state()['rescue'])
        # Even a player who could collect may have no EVR for the network fee.
        self.change_keeper(bag={}, earned_sats=1000 * proof.SATS)
        events, state = self.visit()
        self.assertEqual((events, state['rescue']), (['rescue'], True))
        self.assertEqual([state['bag'][item] for item in rules.STARTER], [1, 1, 1])
        self.assertFalse(self.state()['rescue'])


class CareCoinsTests(PlayerMixin, TestCase):
    options = {'units': 8, 'daily_gift': False}

    def worth(self):
        keeper = self.keeper()
        return keeper.earned_sats + keeper.care_sats

    def test_care_earns_the_same_however_often_the_game_asks(self):
        self.hatch()
        for _ in range(360):
            self.wait(seconds=10)
            self.state()
        # One hour in which the average falls from 100 to 89, at 2 an hour.
        self.assertEqual(self.worth(), 189_000_000)
        self.assertEqual(self.state()['earned'], '1.89')
        self.assertEqual(self.keeper().care_log, [])
        self.assertFalse(ProofEntry.objects.exists())

    def test_sealing_does_not_change_what_was_earned(self):
        self.hatch()
        self.wait(hours=2)
        self.act('feed', kind='sun')
        self.wait(hours=1)
        self.state()
        before = self.keeper().care_sats
        with transaction.atomic():
            proof.seal_care(game.locked_keeper(self.garden, self.user))
        keeper = self.keeper()
        self.assertEqual((keeper.earned_sats, keeper.care_sats, keeper.care_log), (before, 0, []))
        self.assertEqual(proof.open_entries(keeper).get().amount_sats, before)
        with transaction.atomic():
            proof.seal_care(game.locked_keeper(self.garden, self.user))
        self.assertEqual(proof.open_entries(keeper).count(), 1)

    def test_a_long_log_is_sealed(self):
        self.hatch()
        for number in range(game.LONG_LOG + 5):
            self.wait(seconds=10)
            self.act('light', on=bool(number % 2))
        self.assertEqual((len(self.keeper().care_log), ProofEntry.objects.count()), (5, 1))

    def test_the_switch_rests_after_twenty_times_a_minute(self):
        self.hatch()
        for number in range(20):
            self.act('light', on=bool(number % 2))
        self.refused('light', on=False)
        self.wait(minutes=2)
        self.act('light', on=False)

    def test_a_skip_earns_nothing(self):
        self.hatch()
        self.give(skip_day=1)
        self.act('use', item='skip_day')
        self.assertEqual(self.worth(), 0)

    def test_an_abandoned_pet_stops_earning(self):
        self.hatch()
        self.wait(days=300)
        started = time.perf_counter()
        self.assertIn('left', self.visit()[0])
        self.assertLess(time.perf_counter() - started, 0.5)
        self.assertLess(self.worth(), 24 * proof.SATS)
        self.assertEqual(self.keeper().care_from, {})
        self.wait(days=300)
        self.assertEqual(self.visit()[0], [])
        self.assertEqual(ProofEntry.objects.count(), 1)

    def test_events_are_told_once(self):
        self.hatch()
        self.wait(hours=11)
        self.assertEqual(self.visit()[0], ['slept'])
        self.act('light', on=False)
        self.wait(hours=1)
        self.assertEqual(self.visit()[0], [])

    def almost_grown(self, care):
        self.hatch()
        age = 71.5 * HOUR
        self.change_pet(age_seconds=age, care_sum=care * age)

    def bonuses(self):
        return ProofEntry.objects.filter(kind='grown').count()

    def test_growing_up_after_good_care_pays_once(self):
        self.almost_grown(care=60)
        self.wait(hours=1)
        self.assertEqual(self.visit()[0], ['evolved'])
        for _ in range(3):
            self.wait(minutes=1)
            self.assertEqual(self.visit()[0], [])
        self.assertEqual(self.bonuses(), 1)
        self.assertGreaterEqual(Decimal(self.state()['earned']), 100)

    def test_growing_up_during_a_skip_pays_once(self):
        self.almost_grown(care=60)
        self.give(skip_hour=2)
        events, state = self.act('use', item='skip_hour')
        self.assertEqual(events, ['used_skip_hour', 'evolved'])
        self.assertEqual((state['earned'], state['pet']['stage']), ('100', EVOLVED))
        self.act('use', item='skip_hour')
        self.assertEqual(self.bonuses(), 1)

    def test_growing_up_after_thin_care_pays_nothing(self):
        self.almost_grown(care=30)
        self.wait(hours=1)
        self.assertEqual(self.visit()[0], ['evolved'])
        self.assertEqual(self.bonuses(), 0)


class RoundTests(PlayerMixin, TestCase):
    options = {'per_catch': Decimal('0.5'), 'units': 1, 'care_per_hour': Decimal(0)}

    def setUp(self):
        super().setUp()
        self.hatch()
        self.wait(hours=3)

    def test_a_round(self):
        self.change_keeper(net_armed=True)
        joy = self.state()['pet']['joy']
        played, (events, state) = self.play_round(every=40)
        self.assertEqual(events, ['played'])
        joy_gain = state['pet'].get('trait_stats', {}).get('joy_gain', 0)
        self.assertAlmostEqual(state['pet']['joy'], joy + 20 * (1 + joy_gain / 100), delta=0.2)
        self.assertEqual(state['round_result'], {
            'score': played.score, 'counted': played.score, 'earned': proof.plain(played.score * Decimal('0.5')),
            'why': '',
        })
        self.assertEqual((state['net_armed'], state['round']), (False, None))
        self.assertEqual(state['catches_left_today'], 200 - played.score)
        self.assertEqual(state['earned'], state['round_result']['earned'])
        self.assertTrue(ProofEntry.objects.get().data['net'])

    def test_a_round_counts_once(self):
        played, _answer = self.play_round(every=40)
        earned = self.keeper().earned_sats
        self.refused('round_end', taps=played.taps, end=played.clock)
        self.assertEqual(self.keeper().earned_sats, earned)

    def test_impossible_rounds_count_nothing_and_are_over(self):
        for change in ('fast', 'long', 'short', 'field', 'junk'):
            drawn = self.act('round_start', width=328, height=500)[1]['round']
            played = play(drawn['seed'], every=40)
            self.wait(seconds=10 if change == 'fast' else 1900)
            taps, end = {
                'fast': (played.taps, played.clock), 'long': ([], 80_000), 'short': (played.taps, 600),
                'field': ([[5, 400, 10]], 1200), 'junk': ('x', 1200),
            }[change]
            self.refused('round_end', taps=taps, end=end)
            self.assertIn('no round', self.refused('round_end', taps=played.taps, end=played.clock))
        self.assertEqual((self.keeper().earned_sats, self.keeper().play_today), (0, 0))
        self.assertAlmostEqual(self.keeper().care_sats, 0)

    def test_another_seed_does_not_fit_the_taps(self):
        self.act('round_start', width=328, height=500)
        self.wait(minutes=2)
        played = play('ab' * 32, every=6)
        self.refused('round_end', taps=played.taps, end=played.clock)

    def test_the_daily_limit_starts_again_at_midnight_utc(self):
        self.moment = NOON - timedelta(minutes=5)
        self.take_out()
        self.hatch(utc_offset=12 * HOUR - 6 * HOUR)
        self.moment = NOON
        self.change_pet(joy=50.0)
        self.change_keeper(play_day=NOON.date(), play_today=195)
        result = self.play_round(every=40)[1][1]
        self.assertEqual((result['round_result']['counted'], result['catches_left_today']), (5, 0))
        self.change_keeper(play_day=NOON.date() - timedelta(days=1))
        self.assertEqual(self.state()['catches_left_today'], 200)

    def test_a_pet_that_fell_asleep_misses_the_fun_but_the_catch_counts(self):
        self.moment = NOON + timedelta(hours=9, minutes=59, seconds=50)
        self.state()
        self.change_pet(food=80.0, clean=80.0, joy=50.0)
        played, (events, state) = self.play_round(every=40)
        self.assertEqual(events, ['slept'])
        self.assertEqual(state['round_result']['counted'], played.score)
        self.assertIn('asleep', self.refused('round_start', width=328, height=500))

    def test_a_happy_pet_does_not_want_to_play(self):
        self.state()
        self.change_pet(joy=95.0)
        self.refused('round_start', width=328, height=500)

    def test_the_field_has_a_sensible_size(self):
        for width, height in ((10, 500), (328, 9999), (328.5, 500), (True, 500), (None, None), ('328', 500)):
            self.refused('round_start', width=width, height=height)


class PauseTests(PlayerMixin, TestCase):
    def test_time_stands_still(self):
        self.hatch()
        self.wait(hours=2)
        game.pause(self.garden)
        self.assertEqual(self.garden.status, 'paused')
        before = self.state()
        self.assertTrue(before['paused'])
        self.wait(days=30)
        state = self.state()
        self.assertEqual((state['pet'], state['earned']), (before['pet'], before['earned']))
        self.assertIn('paused', self.refused('feed', kind='sun'))
        game.reopen(self.garden)
        self.assertEqual(self.garden.status, 'open')
        state = self.state()
        self.assertEqual((state['pet']['food'], state['pet']['stage']), (before['pet']['food'], before['pet']['stage']))
        self.assertEqual((state['paused'], state['pet']['last_time']), (False, self.moment.timestamp()))
        self.wait(hours=1)
        self.assertAlmostEqual(self.state()['pet']['food'], before['pet']['food'] - 14)

    def test_care_from_before_the_pause_is_kept(self):
        self.hatch()
        self.wait(hours=2)
        game.pause(self.garden)
        worth = self.keeper().care_sats
        self.assertGreater(worth, 0)
        self.state()
        self.wait(days=1)
        game.reopen(self.garden)
        self.assertEqual((self.keeper().earned_sats, self.keeper().care_sats), (worth, 0))


class QuibTests(PlayerMixin, TestCase):
    def test_an_egg_keeps_its_secret_until_it_hatches(self):
        quib = give_quib(self.garden, self.user)
        state = self.state()
        self.assertFalse(state['needs_quib'])
        self.assertEqual(state['next_baby'], quib.traits['kind'])
        shown = state['quib']
        self.assertEqual((shown['asset'], shown['name'], shown['rarity'], shown['rarity_name']), (quib.asset, None, None, None))
        self.assertEqual(list(shown['looks']), ['egg'])
        events, state = self.act('hatch', utc_offset=99 * HOUR)
        self.assertEqual(events, ['hatched'])
        self.assertEqual((state['pet']['form'], state['next_baby']), (quib.traits['kind'], ''))
        self.assertEqual(state['pet']['utc_offset'], 14 * HOUR)
        shown = state['quib']
        self.assertEqual((shown['rarity'], shown['rarity_name']), (quib.rarity, rules.RARITIES[quib.rarity]))
        self.assertEqual((shown['name'], len(shown['looks'])), (art.title(quib.traits), 5))
        self.refused('hatch', utc_offset=0)

    def test_nothing_hatches_before_it_is_paid_for(self):
        self.assertIn('need a quib', self.refused('hatch', utc_offset=0))
        keeper = game.keeper_for(self.garden, self.user)
        quib = Quib.objects.create(garden=self.garden, keeper=keeper, secret='s', commitment='c')
        state = self.state()
        self.assertEqual((state['needs_quib'], state['quib']), (True, None))
        self.refused('hatch', utc_offset=0)
        quib.status = Quib.STATUS_MAKING
        quib.save()
        state = self.state()
        self.assertEqual((state['needs_quib'], state['quib']['status'], state['quib']['looks']), (False, 'making', {}))
        self.assertIn('being made', self.refused('hatch', utc_offset=0))

    def test_there_are_no_free_eggs(self):
        self.hatch()
        self.assertIn('new quib', self.refused('new_egg'))

    def test_a_quib_that_leaves_is_written_down_once(self):
        self.hatch()
        events, state = self.let_go()
        self.assertIn('left', events)
        quib = self.quib()
        self.assertEqual(quib.status, Quib.STATUS_LEFT)
        # Empty after 9 and 11 hours or so, and then a day of neglect. Not when somebody looked.
        self.assertLess(quib.left_at, NOON + timedelta(hours=40))
        self.assertEqual(quib.left_entry.data['quib'], quib.asset)
        self.assertEqual((state['needs_quib'], state['quib']['status'], state['quib']['asset']), (True, 'left', quib.asset))
        self.assertGreater(self.keeper().earned_sats, 0)
        self.wait(days=1)
        self.state()
        self.assertEqual(self.quib().left_entry, quib.left_entry)
        self.assertIn('new one', self.refused('feed', kind='sun'))

    def test_a_new_quib_follows_and_the_collection_stays(self):
        self.hatch()
        self.wait(hours=1)
        self.act('round_start', width=328, height=500)
        self.let_go()
        bag = self.keeper().bag
        baby = self.keeper().pet['babies']
        second = give_quib(self.garden, self.user)
        state = self.state()
        self.assertEqual((state['pet']['stage'], state['quib']['asset'], state['round']), (EGG, second.asset, None))
        self.assertEqual((state['pet']['babies'], self.keeper().bag), (baby, bag))

    def test_a_pet_without_a_quib_lives_on(self):
        self.hatch()
        self.quib().delete()
        self.wait(hours=4)
        state = self.act('feed', kind='sun')[1]
        self.assertEqual((state['needs_quib'], state['quib']), (False, None))
        self.assertTrue(self.let_go()[1]['needs_quib'])
        self.assertNotIn('quib', ProofEntry.objects.last().data)

    def test_time_stands_still_outside_of_the_game(self):
        self.hatch()
        self.wait(hours=4)
        quib = self.take_out()
        self.assertAlmostEqual(quib.pet['food'], 44)
        state = self.state()
        self.assertEqual((state['needs_quib'], state['pet']['stage'], state['pet']['babies']), (True, EGG, quib.pet['babies']))
        earned = self.keeper().earned_sats
        self.assertGreater(earned, 0)
        self.wait(days=30)
        self.assertEqual(self.state()['earned'], proof.plain(earned // proof.SATS))
        self.bring_in(quib)
        state = self.state()
        self.assertAlmostEqual(state['pet']['food'], 44)
        self.assertEqual((state['quib']['asset'], state['needs_quib']), (quib.asset, False))
        self.assertEqual(self.keeper().earned_sats, earned)
        self.wait(hours=1)
        self.assertAlmostEqual(self.state()['pet']['food'], 30)

    def test_somebody_else_can_bring_it_in(self):
        self.hatch()
        self.wait(hours=1)
        quib = self.take_out()
        other = get_user_model().objects.create_user('omar')
        self.bring_in(quib, other)
        state = game.state(self.garden, other)
        self.assertEqual((state['quib']['asset'], state['pet']['babies']), (quib.asset, [quib.traits['kind']]))
        self.assertTrue(self.state()['needs_quib'])

    def test_an_egg_can_go_out_and_in(self):
        quib = give_quib(self.garden, self.user)
        self.take_out()
        self.assertEqual(self.state()['next_baby'], '')
        self.bring_in(self.quib())
        self.assertEqual(self.hatch()[1]['pet']['form'], quib.traits['kind'])

    def test_a_quib_cannot_replace_a_pet_or_go_out_twice(self):
        self.hatch()
        quib = self.take_out()
        with self.assertRaises(game.GameError):
            self.take_out_again()
        give_quib(self.garden, self.user)
        self.act('hatch', utc_offset=0)
        with self.assertRaises(game.GameError):
            self.bring_in(quib)

    def take_out_again(self):
        with transaction.atomic():
            game.stop_quib(game.locked_keeper(self.garden, self.user))

    def test_a_quib_that_left_cannot_be_taken_out(self):
        self.hatch()
        self.wait(days=10)
        with self.assertRaises(game.GameError):
            self.take_out()
        self.state()
        self.assertEqual(self.quib().status, Quib.STATUS_LEFT)


class TwoGamesTests(PlayerMixin, TestCase):
    def test_each_game_has_its_own_pet_bag_and_rules(self):
        self.hatch()
        self.wait(hours=2)
        other = open_garden(needs_speed=400, daily_gift=False)
        self.assertEqual(game.state(other, self.user)['pet']['stage'], EGG)
        give_quib(other, self.user)
        game.act(other, self.user, 'hatch', {'utc_offset': 0})
        self.wait(hours=1)
        self.assertAlmostEqual(game.state(other, self.user)['pet']['food'], 44)
        self.assertAlmostEqual(self.state()['pet']['food'], 58)
        self.wait(hours=19)
        self.assertFalse(game.state(other, self.user)['gift'])
        self.assertTrue(self.state()['gift'])


class BagTests(PlayerMixin, TestCase):
    def test_room_and_limits(self):
        with transaction.atomic():
            keeper = game.locked_keeper(self.garden, self.user)
            self.assertEqual([game.bag_room(keeper, item) for item in ('cloth', 'big_sun', 'gold')], [17, 5, 0])
            game.add_items(keeper, {'cloth': 50, 'big_sun': 2, 'skip_day': 6})
            game.remove_items(keeper, {'big_sun': 9, 'cloth': 1})
        bag = self.keeper().bag
        self.assertEqual((bag['cloth'], bag['big_sun'], bag['skip_day']), (19, 0, 5))


class ApiTests(PlayerMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def post(self, body, client=None):
        return (client or self.client).post(reverse('quibloom_act', args=[self.garden.pk]), body, content_type='application/json')

    def test_state(self):
        response = self.client.get(reverse('quibloom_state', args=[self.garden.pk]))
        self.assertEqual(response.json()['ok'], True)
        self.assertEqual(response.json()['events'], [])
        self.assertIn('no-store', response['Cache-Control'])

    def test_a_refused_action_still_gives_the_state_and_what_happened(self):
        give_quib(self.garden, self.user)
        self.post('{"action": "hatch", "utc_offset": 0}')
        self.wait(hours=11)
        self.change_keeper(bag={'sun_drop': 1})
        answer = self.post('{"action": "wipe"}').json()
        self.assertFalse(answer['ok'])
        self.assertIn('cleaning cloth', answer['problem'])
        self.assertEqual(answer['events'], ['slept'])
        self.assertEqual(answer['state']['now'], self.moment.timestamp())

    def test_who_and_how(self):
        self.assertEqual(self.client.post(reverse('quibloom_state', args=[self.garden.pk])).status_code, 405)
        self.assertEqual(self.client.get(reverse('quibloom_act', args=[self.garden.pk])).status_code, 405)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(self.post('{"action": "new_egg"}', strict).status_code, 403)
        for name in ('quibloom_state', 'quibloom_act'):
            answer = Client().generic('GET' if name == 'quibloom_state' else 'POST', reverse(name, args=[self.garden.pk]))
            self.assertEqual((answer.status_code, answer.json()['ok']), (401, False))

    def test_bodies_that_are_not_an_object(self):
        for body in ('', '[]', '1', 'null', '"act"', '{', '[' * 1900, b'\xff\xfe\x00', '{"action": "%s"}' % ('x' * 300_000)):
            self.assertEqual(self.post(body).status_code, 400, body[:20])

    def test_hostile_values_change_nothing(self):
        give_quib(self.garden, self.user)
        self.post('{"action": "hatch", "utc_offset": 0}')
        self.wait(hours=3)
        self.post('{"action": "round_start", "width": 328, "height": 500}')
        before = self.keeper()
        values = ('null', 'true', '-1', '1.5', '"1"', 'NaN', 'Infinity', '-Infinity', '1e999', '9' * 500, '[]', '{}', '["sun"]')
        for field, actions in {
            'action': (None,), 'kind': ('feed',), 'item': ('use',), 'on': ('light',),
            'width': ('round_start',), 'utc_offset': ('hatch',),
        }.items():
            for action in actions:
                for value in values:
                    if (field, value) == ('on', 'true'):
                        continue
                    first = f'"action": "{action}", ' if action else ''
                    response = self.post('{%s"%s": %s}' % (first, field, value))
                    self.assertEqual((response.status_code, response.json()['ok']), (200, False), (action, value))
        after = self.keeper()
        self.assertEqual((after.bag, after.earned_sats, after.pet), (before.bag, before.earned_sats, before.pet))
        self.assertEqual(after.round_seed, before.round_seed)

    def test_hostile_rounds_are_refused(self):
        give_quib(self.garden, self.user)
        self.post('{"action": "hatch", "utc_offset": 0}')
        self.wait(hours=3)
        for taps, end in (('null', '1200'), ('[1]', '1200'), ('[[1,2]]', '1200'), ('[[1,2,true]]', '1200'), ('[[1,NaN,2]]', '1200'),
                          ('[]', 'null'), ('[]', '1e999'), ('[]', '-1'), ('[]', '9' * 500), ('[]', 'true'), ('[[1200.5,1,1]]', '1200')):
            self.post('{"action": "round_start", "width": 328, "height": 500}')
            self.wait(seconds=30)
            answer = self.post('{"action": "round_end", "taps": %s, "end": %s}' % (taps, end)).json()
            self.assertEqual((answer['ok'], answer['state']['round']), (False, None), (taps, end))
        self.assertFalse(ProofEntry.objects.exists())

    def test_the_answer_to_a_round_has_its_result(self):
        give_quib(self.garden, self.user)
        self.post('{"action": "hatch", "utc_offset": 0}')
        self.wait(hours=3)
        self.post('{"action": "round_start", "width": 328, "height": 500}')
        self.wait(seconds=20)
        answer = self.post('{"action": "round_end", "taps": [], "end": 1200}').json()
        self.assertEqual(answer['round_result'], {'score': 0, 'counted': 0, 'earned': '0', 'why': ''})
        self.assertNotIn('round_result', answer['state'])

    def test_no_such_game(self):
        self.assertEqual(self.client.get(reverse('quibloom_state', args=[0])).status_code, 404)

    def test_hostile_utc_offset_does_not_hatch(self):
        give_quib(self.garden, self.user)
        for value in ('null', 'true', '"1"', 'NaN', '1e999', '9' * 500):
            self.assertFalse(self.post('{"action": "hatch", "utc_offset": %s}' % value).json()['ok'])
        self.assertEqual(self.keeper().pet['stage'], EGG)


class TwoAtOnceTests(PlayerMixin, TransactionTestCase):
    def together(self, count, call):
        """Run call in several threads at the same moment, each with its own database connection."""
        gate, results = threading.Barrier(count), []

        def run():
            try:
                gate.wait(timeout=5)
                results.append(self.patiently(call))
            except game.GameError as error:
                results.append(error)
            finally:
                connection.close()

        threads = [threading.Thread(target=run) for _ in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(len(results), count)
        return results

    def patiently(self, call):
        # The in-memory test database refuses at once where a database file waits.
        for _ in range(500):
            try:
                return call()
            except OperationalError:
                time.sleep(0.01)
        self.fail('The database stayed locked.')

    def test_new_player(self):
        results = self.together(6, self.state)
        self.assertEqual(len({json.dumps(result) for result in results}), 1, results)
        self.assertEqual(Keeper.objects.count(), 1)

    def test_a_round_counts_once(self):
        self.hatch()
        self.wait(hours=3)
        drawn = self.act('round_start', width=328, height=500)[1]['round']
        played = play(drawn['seed'], every=40)
        self.wait(seconds=20)
        results = self.together(6, lambda: self.act('round_end', taps=played.taps, end=played.clock))
        self.assertEqual(sum(isinstance(result, tuple) for result in results), 1, results)
        entry = ProofEntry.objects.get()
        self.assertEqual((self.keeper().earned_sats, self.keeper().play_today), (entry.amount_sats, played.score))

    def test_growing_up_pays_once(self):
        self.hatch()
        self.change_pet(age_seconds=71.5 * HOUR, care_sum=60 * 71.5 * HOUR)
        self.wait(hours=1)
        self.together(6, self.visit)
        self.assertEqual(ProofEntry.objects.filter(kind='grown').count(), 1)
        self.assertEqual(self.keeper().earned_sats, sum(entry.amount_sats for entry in ProofEntry.objects.all()))

    def test_care_is_sealed_once(self):
        self.hatch()
        self.wait(hours=1)
        self.state()

        def seal():
            with transaction.atomic():
                proof.seal_care(game.locked_keeper(self.garden, self.user))
        self.together(6, seal)
        self.assertEqual(ProofEntry.objects.get().amount_sats, self.keeper().earned_sats)

    def test_one_drop_feeds_once(self):
        self.hatch()
        self.wait(hours=6)
        self.change_keeper(bag={'sun_drop': 1})
        results = self.together(6, lambda: self.act('feed', kind='sun'))
        self.assertEqual(sum(isinstance(result, tuple) for result in results), 1, results)
        self.assertEqual((self.keeper().bag['sun_drop'], self.keeper().pet['sun_fed']), (0, 1))
