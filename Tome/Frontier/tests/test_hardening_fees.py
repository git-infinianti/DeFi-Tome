"""Hardening the town's fee paths: rent for the helper may not come back to the one who pays it."""
from Frontier import hire, wharf
from Frontier.clock import HOUR
from Frontier.models import EVR
from Frontier.testing import TownCase
from Frontier.turn import take_turn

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
