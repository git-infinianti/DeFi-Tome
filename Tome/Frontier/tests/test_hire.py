"""Starting with a grown quib, and what is left of the town helper, which nobody can rent any more (hire.py)."""
from decimal import Decimal

from Frontier import hire, play, wharf
from Frontier.clock import DAY, HOUR
from Frontier.models import EVR, Resident, Settler, Shipment
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, take_turn
from Chain.chain import EVR as EVR_ASSET, to_sats

from .network import NetworkCase
from .test_open import MIXED

RENT = 50_000_000  # 0.5 EVR, the default


class StartTests(TownCase):
    CHOSEN = {'start_grown': True}

    def pay_rent(self, settler):
        """What wharf.py does once the rent is in a block."""
        data = {'shipment': 0, 'unit': EVR, 'sats': hire.price(self.land.rules), 'txid': 'tx'}
        with take_turn(self.land, settler, deed=('helper_hired', data)) as turn:
            wharf._helper_hired(turn, data)

    def helpers(self, settler):
        return list(settler.residents.filter(quib__isnull=True, status=Resident.HERE))

    def test_nobody_starts_for_free(self):
        ann = self.player(helper=True)
        self.assertEqual(self.helpers(ann), [])
        with self.assertRaisesMessage(TownError, 'Raise one to maturity in Quibloom'):
            self.do(ann, 'build', what='cart', level=1)
        self.assertEqual(self.see(ann)['hire'], {'start_grown': True, 'started': False, 'rent': None, 'days': 7, 'helper': None})
        quib = self.quib(ann)
        self.assertTrue(Settler.objects.get(pk=ann.pk).started)
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=1)
        self.assertTrue(self.see(ann)['hire']['started'])

    def test_a_rent_paid_before_still_counts(self):
        """Nobody can rent the helper any more, but a rent that was on its way when that changed still counts once it is in a block."""
        ann = self.player()
        self.quib(ann)
        self.assertIn('no town helper for rent', hire.why_not_rent(self.land, Settler.objects.get(pk=ann.pk)))
        self.pay_rent(ann)
        [helper] = self.helpers(ann)
        self.assertEqual((helper.power, helper.until, self.has('chest', EVR)), (2500, self.time + 7 * DAY, RENT))
        self.assertEqual(self.see(ann)['hire']['helper'], {'id': helper.pk, 'left': 7 * DAY})
        shown = next(one for one in self.see(ann)['me']['residents'] if one['id'] == helper.pk)
        self.assertEqual((shown['is_helper'], shown['rent_left']), (True, 7 * DAY))
        # It only gathers, and never for longer than its rent.
        with self.assertRaisesMessage(TownError, 'can only gather'):
            self.do(ann, 'guard', resident=helper.pk)
        self.wait(7 * DAY - 2 * HOUR)
        with self.assertRaisesMessage(TownError, 'rented for only 2 hours more'):
            self.do(ann, 'gather', resident=helper.pk, good='berry', hours=4)
        self.do(ann, 'gather', resident=helper.pk, good='berry', hours=1)
        self.wait(2 * HOUR)
        helper.refresh_from_db()
        self.assertEqual(helper.status, Resident.GONE)
        self.assertEqual(self.land.events.filter(kind='helper_left').count(), 1)
        self.assertGreater(self.has(ann, 'berry'), 0)  # the haul of its last trip came home first

    def test_paying_again_adds_days(self):
        ann = self.player()
        self.quib(ann)
        self.pay_rent(ann)
        self.wait(2 * DAY)
        self.pay_rent(ann)
        [helper] = self.helpers(ann)
        self.assertEqual((helper.until - self.time, self.has('chest', EVR)), (12 * DAY, 2 * RENT))
        self.wait(13 * DAY)
        self.assertEqual(self.helpers(ann), [])
        self.pay_rent(ann)
        self.assertEqual(len(self.helpers(ann)), 1)

    def test_the_rent_goes_to_those_who_gather(self):
        ann, ben, cat = self.player(), self.player(), self.player()
        self.quib(ann)
        big, small = self.quib(ben, power=30_000), self.quib(cat, power=10_000)
        self.do(ben, 'gather', resident=big.pk, good='berry', hours=4)
        self.do(cat, 'gather', resident=small.pk, good='timber', hours=1)
        self.pay_rent(ann)
        self.assertEqual((self.has(ben, EVR), self.has(cat, EVR), self.has('chest', EVR)), (RENT * 3 // 4, RENT // 4, 0))
        # With nobody out, the guards share it.
        self.wait(5 * HOUR)
        self.do(ben, 'collect', resident=big.pk)
        self.do(cat, 'collect', resident=small.pk)
        self.do(cat, 'guard', resident=small.pk)
        self.pay_rent(ann)
        self.assertEqual((self.has(ben, EVR), self.has(cat, EVR)), (RENT * 3 // 4, RENT // 4 + RENT))
        note = self.land.events.filter(kind='helper_hired').last()
        self.assertEqual(note.data['shared'], {str(cat.pk): RENT})

    def test_a_player_who_started_stays_started(self):
        ann = self.player(coin=100, timber=1000, crystal=1000)
        quib = self.quib(ann)
        Resident.objects.filter(pk=quib.pk).update(status=Resident.GONE)  # as if it left for the wallet
        self.do(ann, 'build', what='cart', level=1)

    def test_no_rent_where_the_helper_gathers_nothing(self):
        self.land = self.open_land(helper_power=0)
        ann = self.player()
        self.quib(ann)
        self.assertEqual(hire.price(self.land.rules), 0)
        self.assertIn('no town helper for rent', hire.why_not_rent(self.land, Settler.objects.get(pk=ann.pk)))
        self.assertIsNone(self.see(ann)['hire']['rent'])


class OlderTownTests(TownCase):
    """Towns from before keep the free helpers that players got there, and nobody rents one there. Nobody new gets one."""

    def test_as_it_was(self):
        ann = self.player(helper=True)  # joined before
        [helper] = ann.residents.all()
        self.assertEqual((helper.until, hire.price(self.land.rules)), (None, 0))
        self.do(ann, 'gather', resident=helper.pk, good='berry', hours=1)
        self.assertIn('no town helper for rent', hire.why_not_rent(self.land, ann))
        ben = play.settler_of(self.land, self.player().user)  # joins now
        self.assertFalse(ben.residents.exists())

    def test_missing_options_are_the_old_ones(self):
        from Frontier import options
        rules = options.from_json({})
        self.assertEqual((rules['start_grown'], rules['helper_rent_evr'], rules['helper_rent_days']), (False, Decimal(0), 7))
        self.assertEqual(options.defaults()['start_grown'], True)


class RentOnTheNetworkTests(NetworkCase):
    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED, start_grown=True)

    def refuses(self, text, do, *args):
        from Chain.chain import ChainError
        with self.assertRaisesMessage(ChainError, text):
            do(*args)

    def test_nobody_can_pay_rent(self):
        from django.urls import NoReverseMatch, reverse
        self.assertFalse(hasattr(wharf, 'hire_helper'))
        with self.assertRaises(NoReverseMatch):
            reverse('frontier_hire', args=[self.land.pk])

    def test_the_page(self):
        self.client.force_login(self.anna)
        page = self.client.get(f'/arcade/frontier/{self.land.pk}/wharf/')
        self.assertNotContains(page, 'Rent the helper')
        self.assertContains(page, 'You start in this town with a quib of your own')


assert SATS and play
