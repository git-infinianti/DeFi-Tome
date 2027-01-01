"""Starting with a grown quib, and the town helper rented for EVR (hire.py)."""
from decimal import Decimal

from Frontier import hire, play, wharf
from Frontier.clock import DAY, HOUR
from Frontier.models import EVR, Resident, Settler, Shipment
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, take_turn
from Practice.chain import EVR as EVR_ASSET, to_sats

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
        self.assertEqual(self.see(ann)['hire'], {'start_grown': True, 'started': False, 'rent': '0.5', 'days': 7, 'helper': None})
        quib = self.quib(ann)
        self.assertTrue(Settler.objects.get(pk=ann.pk).started)
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=1)
        self.assertTrue(self.see(ann)['hire']['started'])

    def test_the_helper_is_rented(self):
        ann = self.player()
        self.assertIn('Bring a grown one first', hire.why_not_rent(self.land, ann))
        self.quib(ann)
        self.assertEqual(hire.why_not_rent(self.land, Settler.objects.get(pk=ann.pk)), '')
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
        self.assertIn('no helper for rent', hire.why_not_rent(self.land, Settler.objects.get(pk=ann.pk)))
        self.assertIsNone(self.see(ann)['hire']['rent'])


class OlderTownTests(TownCase):
    """Towns from before keep their free helper, and nobody rents one there."""

    def test_as_it_was(self):
        ann = self.player(helper=True)
        [helper] = ann.residents.all()
        self.assertEqual((helper.until, hire.price(self.land.rules)), (None, 0))
        self.do(ann, 'gather', resident=helper.pk, good='berry', hours=1)
        self.assertIn('no helper for rent', hire.why_not_rent(self.land, ann))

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
        from Practice.chain import PracticeError
        with self.assertRaisesMessage(PracticeError, text):
            do(*args)

    def test_rent_is_a_payment_to_the_pot(self):
        self.assertTrue(self.land.rules['start_grown'])
        self.ledger['anna', EVR_ASSET] = self.ledger.get(('anna', EVR_ASSET), 0) + to_sats(5)
        self.refuses('Bring a grown one first', wharf.hire_helper, self.land, self.anna)
        quib = self.grown()
        wharf.settle_quib(self.land, self.anna, quib.asset)
        self.confirm()
        settler = Settler.objects.get(land=self.land, user=self.anna)
        self.assertTrue(settler.started)
        pot_before, wallet_before = self.held(self.land.pot.address, EVR_ASSET), self.held('anna', EVR_ASSET)
        self.payers.clear()
        shipment = wharf.hire_helper(self.land, self.anna)
        self.assertEqual((shipment.kind, shipment.unit, shipment.sats, self.payers), (Shipment.HIRE, EVR, RENT, ['anna']))
        self.assertEqual(self.held(self.land.pot.address, EVR_ASSET), pot_before + Decimal('0.5'))
        self.assertLess(self.held('anna', EVR_ASSET), wallet_before - Decimal('0.5'))
        self.refuses('still on its way', wharf.hire_helper, self.land, self.anna)
        self.assertIsNone(hire.rented_helper(settler))
        self.confirm()
        helper = hire.rented_helper(settler)
        self.assertEqual((helper.power, self.in_town(self.land, 'chest', EVR)), (2500, Decimal('0.5')))
        self.check_books(self.land)
        # A second rent adds its days.
        wharf.hire_helper(self.land, self.anna)
        self.confirm()
        helper.refresh_from_db()
        self.assertEqual(self.in_town(self.land, 'chest', EVR), Decimal(1))
        self.assertEqual(Resident.objects.filter(settler=settler, quib__isnull=True).count(), 1)
        self.check_books(self.land)

    def test_the_page(self):
        self.client.force_login(self.anna)
        page = self.client.get(f'/arcade/frontier/{self.land.pk}/wharf/')
        self.assertContains(page, 'Town helper')
        self.assertContains(page, 'Bring a grown one first')
        self.assertContains(page, 'You start in this town with a quib of your own')


assert SATS and play
