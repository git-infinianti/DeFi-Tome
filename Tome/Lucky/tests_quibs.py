"""What quibs bring to the casino, and the casino to quibs."""
from datetime import datetime, timedelta, timezone as datetime_timezone
from decimal import Decimal
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse

from Casino.limits import take_break
from Casino.models import PlayerSettings
from Practice.chain import to_sats
from Practice.models import ChainAction, TokenPool
from Quibloom import art, coin as quibloom, game, options as garden_options, proof as game_proof, rules, upkeep
from Quibloom.models import Garden, Keeper, Quib, QuibMove
from Quibloom.test_game import give_quib

from . import bank, options, play, proof, quib_link
from .games import BY_SLUG
from .games.base import Result
from .models import Entry, House, QuibGift, Round, Trophy
from .tests_bank import CHIP, BankTestCase

NOON = datetime(2026, 12, 28, 12, tzinfo=datetime_timezone.utc)


class QuibTestCase(BankTestCase):
    """A casino that links a Quibloom game, a player with a hatched quib, and a clock that only the test moves."""

    def setUp(self):
        self.moment = NOON
        clock = patch('django.utils.timezone.now', side_effect=lambda: self.moment)
        clock.start()
        self.addCleanup(clock.stop)
        super().setUp()
        self.garden = self.create()
        self.house = self.open_house(garden=self.garden)
        self.quib = self.hatch(self.anna)

    def hatch(self, user, garden=None):
        garden = garden or self.garden
        quib = give_quib(garden, user)
        game.act(garden, user, 'hatch', {'utc_offset': 0})
        return quib

    def wait(self, **duration):
        self.moment += timedelta(**duration)

    def care(self, user=None, garden=None):
        """Whatever a pet needs."""
        for item in ('sun_drop', 'sun_drop', 'moon_drop', 'cloth', 'cloth'):
            with transaction.atomic():
                game.add_items(game.locked_keeper(garden or self.garden, user or self.anna), {item: 1})
            try:
                game.act(garden or self.garden, user or self.anna, 'use', {'item': item})
            except game.GameError:
                pass

    def claim(self, user=None, house=None):
        entry = quib_link.claim_chips(house or self.house, user or self.anna)
        self.house.refresh_from_db()
        return entry

    def refused(self, text, user=None, house=None):
        with self.assertRaisesMessage(play.LuckyError, text):
            quib_link.claim_chips(house or self.house, user or self.anna)

    def move(self, quib, user):
        """The quib goes to somebody else."""
        with transaction.atomic():
            quib.refresh_from_db()
            quib.pet, quib.status = game.stop_quib(game.locked_keeper(quib.garden, quib.keeper.user)), Quib.STATUS_OUT
            quib.save()
            keeper = game.locked_keeper(quib.garden, user)
            QuibMove.objects.create(quib=quib, keeper=keeper, kind=QuibMove.KIND_BRING_IN, action=ChainAction.objects.create(
                user=user, kind='test', summary='test', txid=f'moved{QuibMove.objects.count()}', status='sent',
            ))
            game.resume_quib(keeper, quib)

    def win(self, times=20, **values):
        """A round that pays so many times the bet."""
        result = Result(is_done=True, staked=1, paid=times, can=[], view={}, trophy=None)
        with patch.object(type(BY_SLUG['wheel']), 'play', return_value=result):
            return self.spin(self.house, **values)[0]

    def keeper_of(self, user=None):
        return Keeper.objects.get(garden=self.garden, user=user or self.anna)


class ChipsTests(QuibTestCase):
    def test_a_well_kept_quib_brings_chips_once_a_day(self):
        before = self.house.bank_sats
        entry = self.claim()
        self.assertEqual((entry.kind, entry.amount_sats, entry.data), (Entry.KIND_GIFT, to_sats(3), {'quib': self.quib.asset}))
        self.assertEqual((before - self.house.bank_sats, self.seat(self.house).balance_sats), (to_sats(3), to_sats(3)))
        self.check_books(self.house)
        self.refused('tomorrow')
        self.wait(hours=11, minutes=59)
        self.care()
        self.refused('tomorrow')
        self.wait(minutes=1)
        self.claim()
        self.assertEqual(QuibGift.objects.count(), 2)
        self.check_books(self.house)

    def test_once_a_day_whoever_holds_it(self):
        self.claim()
        self.move(self.quib, self.ben)
        self.refused('tomorrow', self.ben)
        self.refused('no quib that brings', self.anna)
        with self.assertRaises(IntegrityError), transaction.atomic():
            QuibGift.objects.create(house=self.house, quib=self.quib, kind='chips', day=quib_link._today())

    def test_once_a_day_in_all_casinos(self):
        other = self.open_house(title='Day Garden', garden=self.garden, source=House.FROM_WALLET, coin='APPLES', deposit='900', min_bet='1')
        self.refused('no more chips for quibs today', house=other)
        self.claim()
        House.objects.filter(pk=other.pk).update(bank_sats=to_sats(100_000))
        self.refused('tomorrow', house=other)

    def test_not_for_an_egg(self):
        give_quib(self.garden, self.ben)
        self.refused('Hatch your egg first', self.ben)
        self.refused('no quib that brings', self.staff)

    def test_not_for_a_neglected_quib(self):
        self.wait(hours=20)
        self.refused('needs some care')
        self.assertEqual((QuibGift.objects.count(), Entry.objects.count()), (0, 0))
        self.wait(days=5)
        # It left, although nobody has visited since.
        self.refused('no quib that brings')

    def test_not_while_upkeep_is_unpaid(self):
        Quib.objects.update(paid_until=self.moment.timestamp() - 1)
        self.refused('upkeep')

    def test_the_bank_gives_a_thousandth_a_day(self):
        House.objects.filter(pk=self.house.pk).update(bank_sats=to_sats(5999))
        self.hatch(self.ben)
        self.claim()
        self.refused('no more chips for quibs today', self.ben)
        House.objects.filter(pk=self.house.pk).update(bank_sats=to_sats(6000))
        self.claim(self.ben)

    def test_a_low_bank_gives_nothing(self):
        House.objects.filter(pk=self.house.pk).update(bank_sats=to_sats(2999))
        self.refused('no more chips')
        self.assertEqual(self.seat(self.house).balance_sats, 0)

    def test_never_worth_what_a_quib_costs(self):
        """At the defaults, and also where an admin gives far more."""
        for values in ({}, {'quib_chips': '1000'}, {'quib_chips': '1000', 'chip_price': '0.002'}):
            house = House(coin=CHIP, units=0, options={**options.to_json(options.defaults()), **values})
            worth = proof.coins(quib_link.daily_sats(house, self.garden)) * house.rules['chip_price']
            cheapest = min(one['per_day'] for one in upkeep.offered(garden_options.from_json(garden_options.to_json(garden_options.defaults()))))
            self.assertTrue(0 < worth <= cheapest / 2, (values, worth, cheapest))
        self.assertEqual(options.defaults()['quib_chips'], proof.coins(quib_link.daily_sats(House(
            coin=CHIP, units=0, options=options.to_json(options.defaults())), self.garden)))

    def test_only_adults_who_take_no_break(self):
        take_break(self.anna, 'day')
        self.refused('taking a break')
        PlayerSettings.objects.all().delete()
        self.refused('18 or older')

    def test_off_paused_or_not_linked(self):
        House.objects.filter(pk=self.house.pk).update(status=House.STATUS_PAUSED)
        self.refused('open right now')
        House.objects.filter(pk=self.house.pk).update(status=House.STATUS_OPEN, garden=None)
        self.refused('no quib that brings')
        off = options.to_json({**options.defaults(), 'quib_chips': Decimal(0)})
        House.objects.filter(pk=self.house.pk).update(garden=self.garden, options=off)
        self.refused('Quibs bring no chips here')

    def test_the_proof_of_play_tells_of_it(self):
        self.claim()
        self.spin(self.house, 1)
        document = bank.cash_out(self.house, self.anna).proof
        self.assertEqual(document['other'], [{'kind': 'gift', 'amount': '3', 'quib': self.quib.asset}])
        right, findings = proof.check_proof(document)
        self.assertTrue(right, findings)


class TableTests(QuibTestCase):
    def extras(self, user=None):
        return quib_link.extras(self.house, self.seat(self.house, user))

    def test_the_quib_sits_at_the_table(self):
        quib = self.extras()['quib']
        self.assertEqual((quib['name'], quib['mood_text']), (art.title(self.quib.traits), 'Feeling good.'))
        self.assertEqual(self.client.get(quib['picture']).status_code, 200)
        self.wait(hours=5)
        self.assertEqual(self.extras()['quib']['mood_text'], 'A little hungry and bored.')
        self.wait(hours=6)
        self.assertEqual(self.extras()['quib']['mood_text'], 'It needs you now. Two or more of its needs are empty.')
        self.wait(days=3)
        self.assertEqual(self.extras(), {})

    def test_an_egg_stays_a_secret(self):
        quib = give_quib(self.garden, self.ben)
        shown = self.extras(self.ben)
        self.assertEqual(shown['quib']['name'], 'Your egg')
        self.assertNotIn(quib.traits['kind'], str(shown))
        self.assertTrue(shown['quib']['picture'].endswith('?form=egg'))

    def test_company_without_a_linked_game(self):
        House.objects.filter(pk=self.house.pk).update(garden=None)
        self.house = House.objects.get(pk=self.house.pk)
        self.assertEqual(self.extras()['quib']['name'], art.title(self.quib.traits))
        self.give(self.house, 100)
        self.win()
        self.assertEqual((self.extras()['notes'], QuibGift.objects.count()), ([], 0))
        Garden.objects.update(status=Garden.STATUS_PAUSED)
        self.assertEqual(self.extras(), {})

    def test_quick(self):
        seat = self.seat(self.house)
        house = House.objects.get(pk=self.house.pk)
        with self.assertNumQueries(3):
            quib_link.extras(house, seat)


class TreatTests(QuibTestCase):
    def setUp(self):
        super().setUp()
        self.give(self.house, 100)
        self.give(self.house, 100, self.ben)

    def treats(self, user=None):
        bag = self.keeper_of(user).bag
        return sum(bag.get(item, 0) for item in quib_link.TREATS)

    def notes(self, user=None):
        return quib_link.extras(self.house, self.seat(self.house, user))['notes']

    def test_a_big_win_brings_one_treat_a_day(self):
        self.win(19)
        self.assertEqual((self.treats(), self.notes()), (0, []))
        self.win(20)
        gift = QuibGift.objects.get()
        self.assertEqual((self.treats(), gift.kind, self.keeper_of().bag[gift.item]), (1, 'treat', 1))
        self.assertEqual(self.notes(), [f'Your quib got a treat for its bag: {rules.ITEMS[gift.item][0].lower()}.'])
        self.win(20)
        self.assertEqual((self.treats(), self.notes()), (1, []))
        self.move(self.quib, self.ben)
        self.win(50, user=self.ben)
        self.assertEqual(self.treats(self.ben), 0)
        self.wait(hours=12)
        self.win(20, user=self.ben)
        self.assertEqual((self.treats(self.ben), len(self.notes(self.ben))), (1, 1))
        self.check_books(self.house)

    def test_the_note_is_told_once(self):
        self.win(20)
        self.assertTrue(self.notes())
        # A round that is still open.
        self.spin(self.house, 1, 'thorns', choice='3')
        self.assertEqual(self.notes(), [])

    def test_a_win_in_another_coin_counts_by_its_rate(self):
        self.assertTrue(quib_link.is_big_win(Round(bet_sats=100, paid_sats=1000, rate='0.5')))
        self.assertFalse(quib_link.is_big_win(Round(bet_sats=100, paid_sats=1999, rate='1')))
        self.assertFalse(quib_link.is_big_win(Round(bet_sats=100, paid_sats=3999, rate='2')))

    def test_a_full_bag_gets_nothing(self):
        full = {item: rules.most(item) for item in quib_link.TREATS}
        Keeper.objects.filter(user=self.anna).update(bag={**full, 'spark_net': rules.most('spark_net') - 1})
        self.win()
        self.assertEqual(self.keeper_of().bag, full)
        self.wait(days=1)
        self.care()
        bag = self.keeper_of().bag
        self.win()
        self.assertEqual((self.keeper_of().bag, QuibGift.objects.count(), self.notes()), (bag, 1, []))

    def test_no_treat_when_it_is_turned_off_or_for_an_egg(self):
        give_quib(self.garden, self.ben)
        self.win(user=self.ben)
        House.objects.filter(pk=self.house.pk).update(options={**self.house.options, 'quib_treats': False})
        self.win()
        self.assertFalse(QuibGift.objects.exists())

    def test_a_treat_that_fails_leaves_the_round_and_the_bag(self):
        before = self.keeper_of().bag

        def fails(keeper, items):
            Keeper.objects.filter(pk=keeper.pk).update(bag={'sun_drop': 99})
            QuibGift.objects.create(quib=self.quib, house=self.house, kind='treat', day=quib_link._today())  # breaks the transaction
        with patch('Quibloom.game.add_items', fails), self.assertLogs('Lucky.quib_link', 'ERROR'):
            round = self.win()
        round.refresh_from_db()
        self.assertEqual((round.is_done, round.paid_sats), (True, to_sats(200)))
        self.assertEqual(self.seat(self.house).balance_sats, to_sats(290))
        self.assertEqual((self.keeper_of().bag, QuibGift.objects.count()), (before, 0))
        self.check_books(self.house)

    def test_the_proof_of_game_is_still_right(self):
        self.wait(hours=2)
        self.care()
        earned = game.earned(self.keeper_of())
        care = [self.keeper_of().care_from, self.keeper_of().care_log]
        self.win()
        self.claim()
        keeper = self.keeper_of()
        self.assertEqual((game.earned(keeper), [keeper.care_from, keeper.care_log]), (earned, care))
        self.wait(hours=3)
        item = QuibGift.objects.get(kind='treat').item
        if item != 'soft_brush':
            game.act(self.garden, self.anna, 'use', {'item': item})
        self.wait(hours=1)
        payout_amount = Decimal(int(game.earned(self.keeper_of())) or 1)
        with transaction.atomic():
            keeper = game.locked_keeper(self.garden, self.anna)
            game.bring_up_to_date(keeper)
            game_proof.seal_care(keeper)
            document = game_proof.build_proof(keeper, min(payout_amount, game.earned(keeper)), 'anna')
        right, findings = game_proof.check_proof(document)
        self.assertTrue(right, findings)

    def test_a_quib_changes_no_result(self):
        """The same secret and word, with a quib and without."""
        results = []
        for user in (self.anna, self.ben):
            seat = self.seat(self.house, user)
            book = play.open_book(seat)
            book.secret = 'ab' * 32
            book.save()
            results.append([
                (one.staked_sats, one.paid_sats, one.jackpot_sats)
                for one in (play.start(self.house, seat, 'wheel', to_sats(1), 'calm', 'the word')[0] for _ in range(30))
            ])
        self.assertEqual(*results)


class PageTests(QuibTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.anna)
        self.floor = reverse('lucky_pages', args=[self.house.pk])
        self.collect = reverse('lucky_quib_chips', args=[self.house.pk])
        self.garden_page = reverse('quibloom', args=[self.garden.pk])

    def test_collecting_on_the_floor(self):
        self.assertContains(self.client.get(self.floor), 'Collect 3 Chip')
        response = self.client.post(self.collect, follow=True)
        self.assertContains(response, 'Your quib brought you 3 Chip.')
        response = self.client.get(self.floor)
        self.assertContains(response, 'It has new ones tomorrow')
        self.assertNotContains(response, self.collect)
        self.assertContains(self.client.post(self.collect, follow=True), 'It has new ones tomorrow')
        self.assertEqual(QuibGift.objects.count(), 1)

    def test_collecting_in_the_app(self):
        floor, collect = (reverse(f'lucky_app_{name}', args=[self.house.pk]) for name in ('floor', 'quib'))
        quib = self.client.get(floor).json()['quib']
        self.assertEqual((quib['chips'], quib['can_collect'], quib['garden']['url']), ('3', True, self.garden_page))
        self.assertEqual(self.client.post(collect, '{}', content_type='application/json').json(), {'ok': True, 'problem': '', 'amount': '3'})
        self.assertIn('tomorrow', self.client.post(collect, '{}', content_type='application/json').json()['problem'])
        self.assertIn('tomorrow', self.client.get(floor).json()['quib']['note'])

    def test_only_by_a_form_of_this_site(self):
        self.assertEqual(self.client.get(self.collect).status_code, 405)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.anna)
        self.assertEqual(strict.post(self.collect).status_code, 403)
        self.client.logout()
        self.assertIn('login', self.client.post(self.collect)['Location'])
        PlayerSettings.objects.all().delete()
        self.client.force_login(self.anna)
        self.assertIn(reverse('arcade_age'), self.client.post(self.collect)['Location'])
        self.assertFalse(QuibGift.objects.exists())

    def test_an_invitation_without_a_quib(self):
        self.client.force_login(self.ben)
        response = self.client.get(self.floor)
        self.assertContains(response, 'Bring a quib')
        self.assertContains(response, self.garden_page)
        self.client.logout()
        self.assertNotContains(self.client.get(self.floor), 'Bring a quib')

    def test_from_quibloom_to_the_casino(self):
        response = self.client.get(self.garden_page)
        self.assertContains(response, 'Take it to the casino')
        self.assertContains(response, reverse('lucky', args=[self.house.pk]))
        self.assertContains(response, 'Collect 3 Chip')
        self.assertContains(response, 'There is no fixed rate between them')
        take_break(self.anna, 'day')
        self.assertNotContains(self.client.get(self.garden_page), 'casino')

    def test_coins_that_are_swapped_or_shared(self):
        pool = TokenPool.objects.create(
            coin_a=CHIP, coin_b=self.garden.coin, fee_percent=Decimal('0.3'), share_asset='PRACTICE/SHARE', vault=self.garden.pot,
            opened_by=self.staff, open_action=ChainAction.objects.create(user=self.staff, kind='test', summary='t', txid='pool', status='confirmed'),
        )
        self.assertEqual(quib_link.way_between(self.house, self.garden), pool)
        self.assertContains(self.client.get(self.garden_page), f'{reverse("swap")}?pool={pool.pk}')
        shared = self.open_house(House.FROM_GARDEN, title='Spark Hall', garden=self.garden, deposit='1000')
        self.assertIsNone(quib_link.way_between(shared, self.garden))
        House.objects.filter(pk=self.house.pk).update(garden=None)
        self.assertEqual(quib_link.casino_for(self.garden), shared)
        self.assertContains(self.client.get(self.garden_page), 'what you play with there too')
        self.assertContains(self.client.get(self.garden_page), reverse('lucky_cashier', args=[shared.pk]))

    def test_no_casino_no_panel(self):
        House.objects.update(status=House.STATUS_PAUSED)
        self.assertNotContains(self.client.get(self.garden_page), 'Take it to the casino')

    def test_trophies_stand_in_quibloom(self):
        self.give(self.house, 100)
        Trophy.objects.create(house=self.house, seat=self.seat(self.house), round=self.win(), level=1, title='A fine win')
        self.assertContains(self.client.get(self.garden_page), 'A fine win')

    def test_a_quib_in_a_wallet_can_be_sold(self):
        page = reverse('quibloom_quib', args=[self.quib.pk])
        self.assertNotContains(self.client.get(page), 'Sell or swap it')
        self.quib.refresh_from_db()
        Quib.objects.update(status=Quib.STATUS_OUT, pet=self.keeper_of().pet)
        self.assertContains(self.client.get(page), f'?asset={self.quib.asset.replace("#", "%23")}')
