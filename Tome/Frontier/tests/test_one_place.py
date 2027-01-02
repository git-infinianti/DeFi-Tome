"""A quib is in one place at a time: Quibloom, a town, a town's daycare, rented out in a town, a desk of the Quibery, or a company.

Quibloom/places.py says where a quib is, and TownCase.tearDown checks after every Frontier test that no quib is in two places. These
tests put a quib in each place, and try every other way in.
"""
from django.utils import timezone

from Chain.chain import ChainError
from Exchange import work as exchange_work
from Exchange.models import Company, Job
from Frontier import wharf
from Frontier.models import Lease, Resident
from Frontier.testing import TownCase
from Quibery import clerks
from Quibery.models import Clerk, Vault
from Quibloom import places, quibs
from Quibloom.models import Quib


class OnePlaceTests(TownCase):
    def setUp(self):
        super().setUp()
        self.ann = self.player()

    # What makes a place. Some of these change tables behind the back of the town, so those tests don't replay its record.

    def in_wallet(self):
        """A grown quib in the wallet of its owner: in no game and no town."""
        resident = self.quib(self.ann)
        Resident.objects.filter(pk=resident.pk).update(status=Resident.GONE)
        return Quib.objects.get(pk=resident.quib_id)

    def at_desk(self, quib):
        vault = Vault.objects.get_or_create(network_mode='testnet', user=self.ann.user)[0]
        return Clerk.objects.create(vault=vault, quib=quib, desk='teller')

    def at_work(self, quib):
        company = Company.objects.create(
            network_mode='testnet', coin='APPLES', title='Orchard', founder=self.ann.user, manager=self.ann.user, vault=self.land.pot,
        )
        now = timezone.now()
        return Job.objects.create(company=company, user=self.ann.user, quib=quib, power=10_000, talent='berry', started_at=now, counted_at=now)

    # Where a quib is

    def test_each_place_is_told_apart(self):
        here = self.quib(self.ann)
        self.assertEqual(places.places_of(here.quib), [places.TOWN])
        young = self.quib(self.ann)
        Resident.objects.filter(pk=young.pk).update(young=True)
        self.assertEqual(places.places_of(young.quib), [places.DAYCARE])
        rented = self.quib(self.ann)
        Lease.objects.create(land=self.land, owner=self.ann, renter=self.player(), resident=rented, most_days=3, days=3, status=Lease.RUNNING)
        self.assertEqual(places.places_of(rented.quib), [places.RENTAL])
        desk, job, playing = self.in_wallet(), self.in_wallet(), self.in_wallet()
        self.assertEqual(places.places_of(desk), [])
        self.at_desk(desk)
        self.at_work(job)
        Quib.objects.filter(pk=playing.pk).update(status=Quib.STATUS_PLAYING)
        self.assertEqual(
            (places.places_of(desk), places.places_of(job), places.places_of(playing)), ([places.QUIBERY], [places.COMPANY], [places.QUIBLOOM]))
        self.assertEqual(places.in_two_places(), {})

    def test_the_check_finds_a_quib_in_two_places(self):
        here = self.quib(self.ann)
        job = self.at_work(here.quib)
        self.assertEqual(places.in_two_places(), {here.quib_id: [places.TOWN, places.COMPANY]})
        Quib.objects.filter(pk=here.quib_id).update(status=Quib.STATUS_PLAYING)
        self.assertEqual(places.in_two_places(), {here.quib_id: [places.QUIBLOOM, places.TOWN, places.COMPANY]})
        self.assertEqual(places.in_two_places([here.quib_id]), places.in_two_places())
        self.assertEqual(places.in_two_places([here.quib_id + 1]), {})
        # As it should be again, so that tearDown finds nothing.
        job.delete()
        Quib.objects.filter(pk=here.quib_id).update(status=Quib.STATUS_OUT)
        self.assertEqual(places.in_two_places(), {})

    # Every other way in is closed

    def test_a_quib_at_a_desk_goes_nowhere_else(self):
        quib = self.in_wallet()
        self.at_desk(quib)
        for why in (wharf._why_not_in(quib, self.land), places.why_kept(quib), next(ask(quib) for ask in exchange_work.KEPT_BY_OTHERS)):
            self.assertIn('Quibery', why)
        with self.assertRaisesMessage(ChainError, 'Let it leave its desk in the Quibery first.'):
            quibs._incoming(quib.garden, self.ann.user, quib.asset)

    def test_a_quib_at_work_goes_nowhere_else(self):
        quib = self.in_wallet()
        self.at_work(quib)
        for why in (wharf._why_not_in(quib, self.land), places.why_kept(quib), clerks._why_not_here(quib)):
            self.assertIn('Quib Exchange', why)
        with self.assertRaisesMessage(ChainError, 'works for Orchard on the Quib Exchange. Let it rest there first.'):
            quibs._incoming(quib.garden, self.ann.user, quib.asset)

    def test_a_quib_in_a_town_is_in_no_wallet(self):
        here = self.quib(self.ann)
        self.assertIn('already lives in a town', wharf._why_not_in(here.quib, self.open_land()))
        # The Quibery, the Exchange and Quibloom only take quibs from wallets, and a quib in a town is not in one.
        self.assertFalse(quibs.in_wallets().filter(pk=here.quib_id).exists())

    def test_a_quib_in_quibloom_is_in_no_wallet(self):
        quib = self.in_wallet()
        Quib.objects.filter(pk=quib.pk).update(status=Quib.STATUS_PLAYING)
        self.assertFalse(quibs.in_wallets().filter(pk=quib.pk).exists())
        with self.assertRaisesMessage(ChainError, 'That is not a quib that can come into this game.'):
            quibs._incoming(quib.garden, self.ann.user, quib.asset)

    def test_a_free_quib_can_go_anywhere(self):
        quib = self.in_wallet()
        self.assertEqual((wharf._why_not_in(quib, self.land), places.why_kept(quib), clerks._why_not_here(quib)), ('', '', ''))
