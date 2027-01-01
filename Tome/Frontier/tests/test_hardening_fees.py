"""Hardening the town's fee paths: rent for the helper may not come back to the one who pays it."""
from Frontier import hire, wharf
from Frontier.clock import HOUR
from Frontier.models import EVR
from Frontier.testing import TownCase
from Frontier.turn import take_turn
from Chain.chain import EVR as EVR_ASSET, ChainError, to_sats

from .network import NetworkCase
from .test_open import MIXED

RENT = 50_000_000  # 0.5 EVR, the default


class HelperRentSelfRebateTests(TownCase):
    CHOSEN = {'start_grown': True}

    def pay_rent(self, settler):
        data = {'shipment': 0, 'unit': EVR, 'sats': hire.price(self.land.rules), 'txid': 'tx'}
        with take_turn(self.land, settler, deed=('helper_hired', data)) as turn:
            wharf._helper_hired(turn, data)

    def test_a_lone_gatherer_does_not_rent_the_helper_for_free(self):
        ann = self.player()
        quib = self.quib(ann)
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=4)
        self.pay_rent(ann)
        # Nobody else gathers or guards, so the rent stays in the town chest instead of going back to Ann.
        self.assertEqual((self.has(ann, EVR), self.has('chest', EVR)), (0, RENT))

    def test_the_rent_goes_only_to_the_others(self):
        ann, ben = self.player(), self.player()
        mine, theirs = self.quib(ann, power=30_000), self.quib(ben, power=10_000)
        self.do(ann, 'gather', resident=mine.pk, good='berry', hours=4)
        self.do(ben, 'gather', resident=theirs.pk, good='timber', hours=4)
        self.pay_rent(ann)
        self.assertEqual((self.has(ann, EVR), self.has(ben, EVR), self.has('chest', EVR)), (0, RENT, 0))

    def test_guards_of_the_renter_get_nothing_either(self):
        ann, ben = self.player(), self.player()
        mine, theirs = self.quib(ann), self.quib(ben)
        self.do(ann, 'guard', resident=mine.pk)
        self.do(ben, 'guard', resident=theirs.pk)
        self.wait(HOUR)
        self.pay_rent(ann)
        self.assertEqual((self.has(ann, EVR), self.has(ben, EVR)), (0, RENT))


class OlderTownsShareAsBeforeTests(TownCase):
    """A town that opened before the option keeps sharing as it did, so that its records replay the same on every site."""

    CHOSEN = {'start_grown': True, 'helper_rent_to_others': False}

    def test_the_old_way(self):
        ann = self.player()
        quib = self.quib(ann)
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=4)
        data = {'shipment': 0, 'unit': EVR, 'sats': hire.price(self.land.rules), 'txid': 'tx'}
        with take_turn(self.land, ann, deed=('helper_hired', data)) as turn:
            wharf._helper_hired(turn, data)
        self.assertEqual(self.has(ann, EVR), RENT)

    def test_missing_means_the_old_way(self):
        from Frontier import options
        self.assertEqual((options.from_json({})['helper_rent_to_others'], options.defaults()['helper_rent_to_others']), (False, True))


class EvrTakeDustTests(NetworkCase):
    """EVR that leaves a town in pieces too small for the network is refused in words, and nothing is written down."""

    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED)
        self.ledger[self.anna.username, EVR_ASSET] = to_sats(100)
        wharf.bring(self.land, self.anna, EVR, '1')
        self.confirm()

    def test_too_little_evr_is_refused(self):
        with self.assertRaisesMessage(ChainError, 'does not pass on less than'):
            wharf.take(self.land, self.anna, EVR, '0.000005')
        self.assertEqual(self.in_town(self.land, self.anna, EVR), 1)
        self.assertEqual(wharf.take(self.land, self.anna, EVR, '0.5').sats, to_sats('0.5'))
