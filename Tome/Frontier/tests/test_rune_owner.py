"""An artisan that gets another owner works for others only at the price that the new one sets (rune_owner_price)."""
from decimal import Decimal

from Frontier import deeds, options, residents, runes, wharf
from Frontier.clock import HOUR
from Frontier.models import Artisan, Loan, Resident, Rune
from Frontier.testing import SATS, _quib
from Frontier.turn import TownError, take_turn

from .test_runes import RuneCase


class RuneOwnerTests(RuneCase):
    """With runes that nobody made. Each is put in place in a turn of the test, which the record keeps as the town that it left."""

    def rune(self, kind, level=0, settler=None, left=None, on=None, second='', maker=None, full=None):
        lasts = runes.LEVELS[level].lasts
        full = lasts if full is None else full
        with take_turn(self.land):
            return Rune.objects.create(
                land=self.land, settler=settler or self.ann, kind=kind, second=second, level=level, left=full if left is None else left, full=full,
                maker=(maker or self.artisan).quib, made_at=self.time, on=on)

    def worn(self):
        """A rune of ann that an artisan can repair."""
        return self.rune('harvest', 0, left=runes.LEVELS[0].lasts // 2)

    def sold(self):
        """Ann lets her artisan work for others at 7, borrows on it, doesn't pay back, and ben buys it at the lodge."""
        self.do(self.ann, 'rune_price', resident=self.artisan.pk, price='7')
        self.do(self.ben, 'save', amount='1000')
        self.do(self.ann, 'borrow', resident=self.artisan.pk, amount='40')
        self.wait(31 * 24 * HOUR)
        self.do(self.ben, 'buy_quib', loan=Loan.objects.get().pk, most='1000')
        self.artisan.refresh_from_db()
        self.assertEqual(self.artisan.settler, self.ben)

    def test_the_option(self):
        self.assertIs(options.defaults()['rune_owner_price'], True)
        # Towns from before it keep the price of the last owner.
        self.assertIs(options.from_json({})['rune_owner_price'], False)
        self.assertIs(self.land.rules['rune_owner_price'], True)

    def test_a_quib_that_is_sold_at_the_lodge(self):
        self.sold()
        self.assertIsNone(Artisan.objects.get(quib=self.artisan.quib).repair_price)
        rune = self.worn()
        with self.assertRaisesMessage(TownError, 'does not work for others'):
            self.do(self.ann, 'rune_repair', rune=rune.pk, resident=self.artisan.pk, most='7')
        self.assertEqual(len(self.do(self.ann, 'rune_look', rune=rune.pk)['result']['artisans']), 0)
        # Until the new owner sets a price of their own. What it learned stays with it.
        self.do(self.ben, 'rune_price', resident=self.artisan.pk, price='9')
        with self.assertRaisesMessage(TownError, 'asks for 9'):
            self.do(self.ann, 'rune_repair', rune=rune.pk, resident=self.artisan.pk, most='8')

    def test_a_quib_that_leaves_town_and_comes_back(self):
        self.do(self.ann, 'rune_price', resident=self.artisan.pk, price='7')
        wharf._move_quib(self.artisan, Resident.HERE, Resident.LEAVING, self.ann)
        self.assertIsNone(Artisan.objects.get(quib=self.artisan.quib).repair_price)
        wharf._move_quib(self.artisan, Resident.LEAVING, Resident.GONE)
        # Somebody else had it in their wallet meanwhile, and brings it back.
        quib = self.artisan.quib
        data = {'quib': deeds.quib_facts(quib), 'power': 10_000, 'talent': residents.talent_of(quib)}
        with take_turn(self.land, self.ben, deed=('test_quib', data)) as turn:
            back = _quib(turn, data)
        self.assertIsNone(Artisan.objects.get(quib=quib).repair_price)
        with self.assertRaisesMessage(TownError, 'does not work for others'):
            self.do(self.ann, 'rune_repair', rune=self.worn().pk, resident=back.pk, most='7')

    def test_an_old_town_keeps_the_price(self):
        self.land = self.open_land(rune_owner_price=False)
        self.ann = self.player(coin=5000, evr=100, berry=5000, timber=5000, crystal=5000)
        self.ben = self.player(coin=5000, evr=100, berry=5000, timber=5000, crystal=5000)
        self.artisan = self.quib(self.ann)
        self.sold()
        self.assertEqual(Artisan.objects.get(quib=self.artisan.quib).repair_price, 7 * SATS)
        with self.assertRaisesMessage(TownError, 'asks for 7'):
            self.do(self.ann, 'rune_repair', rune=self.worn().pk, resident=self.artisan.pk, most='6')

    def test_the_price_pays_the_loans_of_the_owner_first(self):
        other, pledge = self.quib(self.ben), self.quib(self.ben)
        self.do(self.ann, 'save', amount='1000')
        self.do(self.ben, 'borrow', resident=pledge.pk, amount='40')
        self.do(self.ben, 'rune_price', resident=other.pk, price='7')
        owed, ben, ann = Decimal(self.see(self.ben)['lodge']['loans'][0]['owed']), self.has(self.ben), self.has(self.ann)
        self.do(self.ann, 'rune_repair', rune=self.worn().pk, resident=other.pk, most='7')
        self.assertEqual((ann - self.has(self.ann), self.has(self.ben) - ben), (7 * SATS, 0))
        self.assertEqual(owed - Decimal(self.see(self.ben)['lodge']['loans'][0]['owed']), 7)
