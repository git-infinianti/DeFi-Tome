"""What a reward pays: only for care in the game, by the power of the quib, less two kinds of damping."""
import copy
from decimal import Decimal
from fractions import Fraction
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from Chain.chain import to_sats
from Wallet.models import UserWallet, WalletAddress

from . import draw, fund, game, options, proof, rewards, upkeep
from .care import DAY, HOUR
from .models import Keeper, ProofEntry
from .test_game import FLAT, PlayerMixin, give_quib, open_garden
from .test_draw import TEST_BLOCK

VALUES = options.defaults()
SPARK = rewards.SATS
# The options of a game as an admin gets it, instead of FLAT.
FULL_RULES = {key: VALUES[key] for key in FLAT}


class PowerTests(SimpleTestCase):
    def test_the_best_earns_ten_times_a_basic_common(self):
        self.assertEqual(rewards.power(VALUES, 0, 0), 5_000)
        self.assertEqual(rewards.power(VALUES, 4, rewards.LUCKIEST), 50_000)
        self.assertEqual(rewards.best_quib(VALUES), 500)

    def test_the_average_quib_earns_the_full_reward(self):
        self.assertAlmostEqual(float(rewards.average_quib(VALUES)), 100, delta=0.2)
        self.assertEqual([round(rewards.average(VALUES, level)) for level in range(5)], [60, 93, 175, 270, 458])

    def test_luck_is_fixed_and_leans_to_the_top(self):
        for level in range(5):
            found = [rewards.luck(f'{n}', 'word', 'A#QUIB-1', level) for n in range(2000)]
            self.assertEqual(found[0], rewards.luck('0', 'word', 'A#QUIB-1', level))
            self.assertAlmostEqual(sum(found) / 2000 / rewards.LUCKIEST, (level + 1) / (level + 2), delta=0.03)
        self.assertNotEqual(rewards.luck('0', 'word', 'A#QUIB-1', 0), rewards.luck('0', 'word', 'A#QUIB-2', 0))

    def test_reward_proof_repeats_rarity_from_the_same_confirmed_block(self):
        secret, word = 'd' * 64, 'water'
        chances = [55, 25, 13, 6, 1]
        fingerprint = draw.commitment(secret, block=TEST_BLOCK)
        asset = f'PRACTICE#QUIB-{fingerprint[:8].upper()}'
        rarity, _traits = draw.draw(secret, word, asset, chances, 2, block=TEST_BLOCK)
        record = {'secret': secret, 'word': word, 'commitment': fingerprint, 'turn': 2,
                  'chances': chances, 'catalogue_version': 2, 'block': TEST_BLOCK}
        self.assertEqual(rewards.check_record(record, asset), (rarity, rewards.luck(secret, word, asset, rarity)))
        for block in (None, {**TEST_BLOCK, 'network': 'mainnet'}, {**TEST_BLOCK, 'hash': 'b' * 64}):
            with self.assertRaises(ValueError):
                rewards.check_record({**record, 'block': block}, asset)

    def test_older_games_have_none(self):
        old = options.from_json({})
        self.assertFalse(rewards.has_power(old))
        self.assertEqual((old['care_hours'], old['damp_percent'], old['fund_days']), (0, 0, 0))

    def test_the_least_cannot_be_above_the_most(self):
        with self.assertRaisesMessage(options.OptionError, 'less than the least'):
            options.read({**options.to_json(VALUES), 'power_low_rare': '201'}, 0)


class DampingTests(SimpleTestCase):
    def test_each_step_pays_less(self):
        def pays(used, amount):
            return rewards.damped(VALUES, used * SPARK, amount * SPARK) / SPARK
        self.assertEqual([pays(0, 50), pays(50, 50), pays(100, 50)], [50, 40, 32])
        self.assertEqual((pays(0, 150), pays(40, 20)), (122, 18))
        self.assertEqual(rewards.full_day(VALUES) / SPARK, 167.2608)
        self.assertEqual(rewards.rate(VALUES, 10_000 * SPARK), Fraction(80, 100) ** rewards.MOST_STEPS)

    def test_many_small_rewards_pay_as_much_as_a_large_one(self):
        parts = sum(rewards.damped(VALUES, n * 7 * SPARK, 7 * SPARK) for n in range(30))
        self.assertEqual(parts, rewards.damped(VALUES, 0, 210 * SPARK))


class CareRuleTests(PlayerMixin, TestCase):
    """Coins only for a quib that is in the game, paid for, well, and looked after."""

    def needs(self, **changes):
        self.change_pet(**{**dict.fromkeys(('food', 'joy', 'clean', 'rest'), 100.0), **changes})

    def earned(self):
        return Decimal(self.state()['earned'])

    def test_care_earns_for_some_hours_after_the_last_time(self):
        self.garden = open_garden(units=8)
        self.hatch()
        self.wait(hours=4)
        most = self.earned()
        self.assertGreater(most, 0)
        self.assertEqual(self.state()['why_not_earning'][:31], 'Your quib earns no SPARK for ca')
        self.wait(hours=2)
        self.assertEqual(self.earned(), most)
        self.act('feed', kind='sun')
        # The two hours alone stay without a reward.
        self.assertEqual(self.earned(), most)
        self.wait(hours=1)
        self.assertGreater(self.earned(), most)

    def test_overdue_time_is_not_paid_afterwards(self):
        self.garden = open_garden(units=8, upkeep_first_days=1, leave_hours=240, needs_speed=25)
        self.hatch()
        self.wait(hours=23)
        self.state()
        self.change_pet(care_left=4 * HOUR, food=90.0, joy=90.0, clean=90.0, rest=90.0)
        self.wait(hours=1)
        before = self.earned()
        self.assertGreater(before, 0)
        self.wait(hours=1)
        self.assertIn('upkeep is not paid', self.state()['why_not_earning'])
        self.assertEqual(self.earned(), before)
        quib, now = self.quib(), self.keeper().pet['last_time']
        upkeep.add_time(quib, [now, 'paid', DAY, 'day', 1, '0.1', 'tx'])
        self.assertEqual((self.earned(), self.state()['why_not_earning']), (before, ''))
        self.wait(hours=1)
        self.assertGreater(self.earned(), before)
        keeper = self.keeper()
        self.assertIn('paid', [line[1] for line in keeper.care_log])

    def test_nothing_on_the_leave_timer_or_in_poor_care(self):
        self.hatch()
        for needs, why in (({'food': 0.0, 'clean': 0.0, 'joy': 80.0}, 'two or more'), (dict.fromkeys(('food', 'joy', 'clean', 'rest'), 30.0), 'too low')):
            self.needs(**needs)
            before = self.earned()
            self.assertIn(why, self.state()['why_not_earning'])
            _round, (_events, state) = self.play_round(every=40)
            self.assertEqual((state['round_result']['counted'], state['round_result']['earned']), (0, '0'))
            self.assertIn(why, state['round_result']['why'])
            self.assertEqual(self.earned(), before)
            self.state()

    def test_a_quib_in_a_wallet_earns_nothing(self):
        self.hatch()
        self.wait(hours=1)
        before = self.earned()
        quib = self.take_out()
        self.wait(days=2)
        self.assertEqual(self.earned(), before)
        self.bring_in(quib)
        self.assertEqual(self.earned(), before)

    def test_an_older_game_keeps_its_rules(self):
        self.garden = open_garden(care_hours=0, needs_speed=25, fund_days=0)
        self.hatch()
        self.wait(hours=10)
        self.assertEqual(self.state()['why_not_earning'], '')
        self.assertNotIn('care_left', self.keeper().pet)
        first = self.earned()
        self.wait(hours=1)
        self.assertGreater(self.earned(), first)


class RewardTests(PlayerMixin, TestCase):
    """A game with everything that an admin gets without changing anything."""

    options = FULL_RULES

    def rewarded(self):
        """A quib that has earned with rounds and care over two days."""
        self.hatch()
        self.wait(hours=2)
        for _round in range(3):
            self.play_round(every=40)
            self.wait(hours=1)
        self.wait(hours=17)
        self.state()
        self.change_pet(food=100.0, joy=60.0, clean=100.0, rest=100.0)
        self.play_round(every=40)
        self.wait(hours=1)
        self.state()

    def document(self):
        keeper = self.keeper()
        proof.seal_care(keeper)
        return proof.build_proof(keeper, game.earned(keeper), 'someone')

    def test_rewards_follow_power_and_damping_and_can_be_checked(self):
        self.rewarded()
        power = rewards.power_of(self.quib())
        document = self.document()
        ok, findings = proof.check_proof(document)
        # change_pet breaks the chain of care on purpose, which is all that is wrong.
        self.assertEqual([label for label, _detail, right in findings if not right], ['Care'], findings)
        rounds = [entry for entry in document['entries'] if entry['kind'] == 'round']
        first = rounds[0]
        self.assertEqual(first['data']['before'][1] + first['data']['counted'] * SPARK, first['data']['after'][1])
        self.assertEqual(Decimal(first['amount']) * SPARK, rewards.worth(
            self.garden.rules, first['data']['before'][1], first['data']['counted'] * SPARK, power, rewards.FULL))
        days = [entry['data']['before'][0] for entry in document['entries'] if entry['kind'] == 'round']
        self.assertGreater(days[-1], days[0])
        self.assertLess(rounds[-1]['data']['before'][1], rounds[-2]['data']['before'][1])

    def test_a_proof_with_more_power_or_less_damping_is_refused(self):
        self.hatch()
        self.wait(hours=2)
        self.play_round(every=40)
        self.wait(hours=1)
        self.play_round(every=40)
        self.state()
        right = self.document()
        ok, findings = proof.check_proof(right)
        self.assertTrue(ok, findings)
        asset = self.quib().asset

        def forged(change):
            document = copy.deepcopy(right)
            change(document)
            return [label for label, _detail, fine in proof.check_proof(document)[1] if not fine]
        rounds = [n for n, entry in enumerate(right['entries']) if entry['kind'] == 'round']

        def no_damping(document):
            document['entries'][rounds[1]]['data']['before'][1] = 0
        self.assertIn('Damping', forged(no_damping))
        # Another word can give the same luck only by a rare chance, and then all of it has to fit.
        self.assertIn('Rounds', forged(lambda d: d['quibs'][asset].update(word='luckier')))
        self.assertIn('Earning power', forged(lambda d: d['quibs'][asset].update(secret='00' * 32)))
        self.assertIn('Rounds', forged(lambda d: d['entries'][rounds[0]].update(amount='5000')))
        self.assertIn('Rounds', forged(lambda d: d['entries'][rounds[0]]['data'].update(pace=20_000)))
        self.assertTrue(forged(lambda d: d.pop('quibs')))

    def test_a_round_lowers_what_the_next_one_pays(self):
        self.hatch()
        self.change_keeper(earned_day=int(self.moment.timestamp() // DAY), earned_today=100 * SPARK)
        rates = self.state()['rates']
        self.assertEqual((rates['damping'], rates['is_damped']), ('64%', True))
        self.wait(days=1)
        self.assertEqual(self.state()['rates']['damping'], '100%')

    def test_accounts_with_one_wallet_are_one_player(self):
        friend = get_user_model().objects.create_user('friend')
        for user, address in ((self.user, 'same'), (friend, 'same'), (friend, 'other')):
            wallet, _made = UserWallet.objects.get_or_create(user=user, defaults={'entropy': 'x'})
            WalletAddress.objects.create(
                wallet=wallet, address=address, wif='x', account=0, index=wallet.addresses.count(),
                network_mode=self.garden.network_mode,
            )
        self.hatch()
        game.visit(self.garden, friend)
        Keeper.objects.filter(user=friend).update(
            earned_day=int(self.moment.timestamp() // DAY), earned_today=50 * SPARK)
        self.assertEqual(self.state()['rates']['damping'], '80%')

    def test_swapping_does_not_start_the_day_again(self):
        self.hatch()
        self.wait(hours=2)
        self.play_round(every=40)
        used = self.keeper().earned_today
        self.assertGreater(used, 0)
        self.take_out()
        self.hatch()
        self.assertGreaterEqual(self.keeper().earned_today, used)

    def test_growing_up_pays_by_power(self):
        self.garden = open_garden(**{**FULL_RULES, 'grow_hours': 1})
        self.hatch()
        self.wait(hours=2)
        self.state()
        [entry] = ProofEntry.objects.filter(kind='grown')
        self.assertEqual(entry.amount_sats, 100 * SPARK * rewards.power_of(self.quib()) // rewards.FULL)
        ok, findings = proof.check_proof(self.document())
        self.assertTrue(ok, findings)


class FundTests(PlayerMixin, TestCase):
    options = {**FULL_RULES, 'chance_uncommon': 0, 'chance_rare': 0, 'chance_epic': 0, 'chance_ultra': 100}

    def look(self, held):
        with patch('Quibloom.fund.balance', return_value=Decimal(held)):
            return fund.look(self.garden)

    def test_a_full_fund_pays_in_full(self):
        self.assertEqual(self.look(0), 0)
        self.assertEqual(self.look(1), rewards.FULL)  # nobody plays
        self.hatch()
        self.assertEqual(self.look(1_000_000), rewards.FULL)
        self.assertFalse(self.state()['rates']['is_slow'])

    def test_a_low_fund_slows_everything(self):
        self.hatch()
        most = fund.most_in_a_day(self.garden) / SPARK
        self.assertAlmostEqual(self.look(round(most * 3.5, 6)) / rewards.FULL, 0.5, delta=0.001)
        self.garden.refresh_from_db()
        state = self.state()
        self.assertTrue(state['rates']['is_slow'])
        self.wait(hours=2)
        _round, (_events, after) = self.play_round(every=40)
        full = Decimal(after['round_result']['counted'])
        self.assertLess(Decimal(after['round_result']['earned']), full * 5)
        entry = ProofEntry.objects.filter(kind='round').get()
        self.assertEqual(entry.data['pace'], self.garden.pace)
        keeper = self.keeper()
        proof.seal_care(keeper)
        ok, findings = proof.check_proof(proof.build_proof(keeper, game.earned(keeper), 'x'))
        self.assertTrue(ok, findings)

    def test_an_empty_fund_pays_nothing_and_says_so(self):
        self.hatch()
        self.look(0)
        self.wait(hours=1)
        state = self.state()
        self.assertEqual(state['earned'], '0')
        self.assertIn('fund is empty', state['why_not_earning'])

    def test_nothing_more_is_promised_when_the_fund_was_not_seen_for_long(self):
        self.hatch()
        self.look(1_000_000)
        now = self.moment.timestamp()
        self.garden.refresh_from_db()
        self.assertEqual(fund.pace_now(self.garden, now + 6 * DAY), rewards.FULL)
        self.assertEqual(fund.pace_now(self.garden, now + 7 * DAY), 0)

    def test_a_game_full_of_top_quibs_never_owes_more_than_it_holds(self):
        """Twelve ultra rare quibs, all played as well as possible, on a fund for about two days of that."""
        users = [get_user_model().objects.create_user(f'top{n}') for n in range(12)]
        for user in users:
            give_quib(self.garden, user)
            game.act(self.garden, user, 'hatch', {'utc_offset': 0})
        held = 2 * fund.most_in_a_day(self.garden) / SPARK
        paces = []
        for day in range(10):
            paces.append(self.look(round(held, 6)))
            self.garden.refresh_from_db()
            for user in users:
                keeper = Keeper.objects.get(user=user)
                # A whole day of all there is, at once, which is worse than any real one.
                values, power = self.garden.rules, rewards.power_of(keeper.quibs.get())
                keeper.earned_sats += rewards.full_day(values) * power * self.garden.pace // rewards.FULL ** 2
                keeper.earned_sats += int(values['grown_bonus'] * SPARK) * power * self.garden.pace // rewards.FULL ** 2 if day == 2 else 0
                keeper.save()
            self.assertLess(fund.owed(self.garden), held * SPARK)
        self.assertEqual(paces, sorted(paces, reverse=True))
        self.assertLess(paces[0], rewards.FULL)
        self.assertGreater(paces[-1], 0)
        self.assertGreater(self.look(held * 50), paces[0])
