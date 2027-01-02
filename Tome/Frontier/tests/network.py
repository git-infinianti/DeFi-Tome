"""A network without a node, for towns: the small ledger of Quibloom's tests. Not a test itself."""
from itertools import count
from unittest.mock import patch

from Frontier import open as opening, wharf
from Frontier.models import COIN, GOODS, UNITS, Account, Land
from Chain.chain import EVR, Party, balance, to_amount, to_sats
from Chain.models import ChainAction
from Quibloom.care import GROWS_INTO
from Quibloom.models import Keeper, Quib
from Quibloom.quibs import take_out
from Quibloom.test_coin import APPLES, CID
from Quibloom.test_quibs import QuibTestCase

GEMS = 'ROCKS/GEMS'


class NetworkCase(QuibTestCase):
    """staff can open a town, anna and ben play. Nothing happens on the ledger that no transaction did."""

    def setUp(self):
        super().setUp()
        self.addresses = count(1)
        self.units[GEMS] = 0
        self.reissuable.add(APPLES)
        self.ledger['staff', f'{APPLES}!'] = to_sats(1)
        self.metadata = []
        self.ledger['staff', EVR] = to_sats(1000)
        self.ledger['staff', GEMS] = to_sats(900_000)

        def wallet(user):
            return Party({user.username: 'key'}, user.username)

        def own(user):
            return [user.username]
        for target, stand_in in {
            'Exchange.companies.user_addresses': own,
            'Exchange.companies.call': lambda method, asset: {},
            'Frontier.open.user_party': wallet, 'Frontier.open.user_addresses': own,
            'Frontier.open.new_vault': lambda: self.address(f'town{next(self.addresses)}'),
            'Frontier.open.store_asset_metadata': self.publish,
            'Frontier.open.tolls_work': lambda: False,
            'Frontier.open.fetch_metadata_json': lambda cid: self.published[cid],
            'Frontier.wharf.user_party': wallet, 'Frontier.wharf.user_addresses': own, 'Frontier.wharf.call': self.call,
            'Frontier.wharf.store_asset_metadata': self.store,
            'Quibloom.forms.held_coins': self.coins_of,
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def publish(self, document):
        self.metadata.append(document)
        return f'meta{len(self.metadata)}'

    def coins_of(self, user):
        return sorted(
            ((name, to_amount(sats)) for (address, name), sats in self.ledger.items() if address == user.username and sats and not set('!#') & set(name)),
            key=lambda one: (one[0] != EVR, one[0]),
        )

    def open_town(self, title='Harbour Town', wares=None, **options):
        # Players start at once with the free helper, as in towns from before, unless a test asks for a grown quib first (test_hire.py).
        options.setdefault('start_grown', False)
        land = opening.create_land(self.staff, title, wares or {}, options)
        self.confirm()
        opening.refresh_land(land)
        self.payers.clear()
        return Land.objects.get(pk=land.pk)

    def confirm(self):
        ChainAction.objects.filter(status='sent').update(status='confirmed')
        wharf.settle()

    def give_wallet(self, user, land, unit, amount):
        """Out of nothing, as if somebody sent it."""
        self.add(user.username, land.wares[unit].asset, to_sats(amount))

    def arrive(self, user, land, unit, amount):
        self.give_wallet(user, land, unit, amount)
        wharf.bring(land, user, unit, amount)
        self.confirm()

    def in_town(self, land, owner, unit=COIN):
        owner = owner if isinstance(owner, str) else land.settlers.get(user=owner).owner
        return to_amount(Account.objects.filter(land=land, owner=owner, unit=unit).values_list('sats', flat=True).first() or 0)

    def grown(self, user=None, stage=2):
        """A quib that grew up in Quibloom and was taken out to a wallet."""
        user = user or self.anna
        self.ledger[user.username, EVR] = self.ledger.get((user.username, EVR), 0) + to_sats(6)
        quib = self.hatched(user)
        if stage == 2:
            keeper = Keeper.objects.get(garden=self.garden, user=user)
            keeper.pet = {**keeper.pet, 'stage': 2, 'form': GROWS_INTO[quib.traits['kind']][0]}
            # The care before that would grow it up in its own way.
            keeper.care_from, keeper.care_log = {}, []
            keeper.save()
        take_out(self.garden, user)
        self.confirm()
        return Quib.objects.get(pk=quib.pk)

    def check_books(self, land):
        """What the site counts is what lies in the pot, to the last satoshi."""
        for row in opening.check_money(land):
            self.assertEqual(row['should'], row['pot'], row)

    def pot(self, land, unit=COIN):
        return balance(land.pot.address, land.wares[unit].asset)


__all__ = ('CID', 'COIN', 'GEMS', 'GOODS', 'UNITS', 'NetworkCase')
