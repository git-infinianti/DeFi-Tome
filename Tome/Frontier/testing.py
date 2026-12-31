"""What the tests of every part start from: an open town without a network behind it, and players with grown quibs."""
from itertools import count
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from Practice.models import ChainAction
from Quibloom import draw
from Quibloom.care import baby_of
from Quibloom.models import Garden, Keeper, Quib
from Wallet.models import UserWallet, WalletAddress

from . import clock, options, play, residents, turn as turns
from .models import COIN, GOODS, Land, Line, Resident, Settler, Ware

SATS = turns.SATS
START = 2_000_000_000
SUPPLY = {COIN: 1_000_000, **dict.fromkeys(GOODS, 10_000_000)}
_numbers = count(1)


class TownCase(TestCase):
    """self.land is open, and time only passes with self.wait()."""

    CHOSEN = {}  # options that differ from the defaults

    def setUp(self):
        self.time = START
        for target, value in (('Frontier.clock.now', lambda land: self.time), ('Quibloom.uptime.ensure', lambda: None)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.land = self.open_land()

    def open_land(self, **chosen):
        number = next(_numbers)
        admin = get_user_model().objects.create_user(f'admin{number}', password='x')
        wallet = UserWallet.objects.create(user=admin, entropy='x')
        pot = WalletAddress.objects.create(wallet=wallet, network_mode='testnet', address=f'pot{number}', wif='x', account=0, index=0)
        land = Land.objects.create(
            network_mode='testnet', title=f'Town {number}', pot=pot, created_by=admin, status=Land.STATUS_OPEN,
            options=options.to_json(options.read({**self.CHOSEN, **chosen})),
        )
        for unit, name in ((COIN, 'Spark'), *((good, good.capitalize()) for good in GOODS)):
            Ware.objects.create(land=land, unit=unit, asset=f'ROOT/{name.upper()}{number}', name=name, amount_sats=SUPPLY[unit] * SATS)
        with turns.take_turn(land) as turn:
            turn.arrive('chest', COIN, SUPPLY[COIN] * SATS)
            for good in GOODS:
                turn.arrive('wild', good, SUPPLY[good] * SATS)
            turn.note('opened')
        play.begin(land)
        return Land.objects.get(pk=land.pk)

    def player(self, name=None, land=None, helper=False, **purse):
        """A Settler with what is in purse, such as coin=100. Without the free helper unless asked."""
        name = name or f'player{next(_numbers)}'
        user = get_user_model().objects.create_user(name, f'{name}@example.com', 'x')
        settler = play.settler_of(land or self.land, user) if helper else Settler.objects.create(land=land or self.land, user=user)
        if purse:
            self.give(settler, **purse)
        return settler

    def give(self, settler, **purse):
        with turns.take_turn(settler.land, settler) as turn:
            for unit, amount in purse.items():
                turn.arrive(settler.owner, unit, int(amount * SATS))
            turn.note('arrived')

    def quib(self, settler, rarity=0, form='solquib', power=10_000):
        """A grown quib that lives in the town, without a network behind it."""
        number = next(_numbers)
        garden = Garden.objects.first() or Garden.objects.create(
            network_mode='testnet', title='Garden', coin='SPARK', coin_name='Spark', units=0, options={}, rules_hash='',
            pot=settler.land.pot, created_by=settler.user, open_action=ChainAction.objects.create(
                user=settler.user, network_mode='testnet', kind='test', summary='', txid=f'tx{number}', signed_tx=''),
        )
        keeper = Keeper.objects.get_or_create(garden=garden, user=settler.user)[0]
        chances = [100 if level == rarity else 0 for level in range(5)]
        for salt in count():
            _level, traits = draw.draw(f'{number}-{salt}'.rjust(64, '0'), 'word', f'ROOT#QUIB-{number:08X}', chances, 0)
            if traits['kind'] == baby_of(form):
                break
        quib = Quib.objects.create(
            garden=garden, keeper=keeper, status=Quib.STATUS_OUT, secret=f'{number}-{salt}'.rjust(64, '0'), commitment=f'{number:064x}',
            word='word', rarity=rarity, traits=traits, looks_key=draw.looks_key(traits), asset=f'ROOT#QUIB-{number:08X}',
            vault=settler.land.pot, pet={'stage': 2, 'form': form},
        )
        return Resident.objects.create(
            land=settler.land, settler=settler, quib=quib, status=Resident.HERE, power=power, talent=residents.talent_of(quib),
        )

    def wait(self, seconds, land=None):
        """Let time pass, and what is due happen."""
        self.time += int(seconds)
        with turns.take_turn(land or self.land) as turn:
            play.tick(turn)

    def do(self, settler, what, /, **data):
        """What the browser would send. Returns the state after it, with result."""
        return play.act(settler.land, settler.user, what, data)

    def see(self, settler=None):
        return play.look(self.land, settler and settler.user)

    def has(self, owner, unit=COIN):
        """In satoshis. owner: a Settler or a name such as 'chest'."""
        owner = owner.owner if isinstance(owner, Settler) else owner
        with turns.take_turn(self.land) as turn:
            return turn.balance(owner, unit)

    def tearDown(self):
        """Whatever a test did, nothing appeared or vanished."""
        for land in Land.objects.all():
            expected = dict.fromkeys(SUPPLY, 0)
            for source, target, unit, sats in Line.objects.filter(land=land, unit__in=SUPPLY).values_list('source', 'target', 'unit', 'sats'):
                expected[unit] += sats * (not source) - sats * (not target)
            self.assertEqual(turns.totals(land), expected)


assert clock  # patched above
