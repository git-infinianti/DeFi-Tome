"""The night district: a casino of apples that an admin joins to a town of apples.

A player brings apples into town, moves them straight to their seat at the casino, plays, and moves what is left back into town,
each time in one payment from one pot to the other. The casino pays the town its rent, and a quib works a night shift for tips.
After every block the books of the town and of the casino are compared with what lies at their addresses, and every payment
is taken apart to see who paid its fee.
"""
from decimal import Decimal
from unittest.mock import patch

from e2e_regtest import MODE, check

from .casino import Casinos, values as casino_values
from .frontier import APPLES, SATS, Towns, existing, form_of, from_before, grow, values
from .quibloom import Play


class Both:
    """The town and the casino, brought up to date together."""

    def __init__(self, world):
        self.towns, self.casinos, self.world, self.node = Towns(world), Casinos(world), world, world.node

    def block(self):
        from django.core.management import call_command
        from io import StringIO
        from Lucky import bank
        from Chain.actions import refresh_actions
        self.towns.block()
        refresh_actions(limit=1000)
        for _twice in range(2):
            bank.settle()
        from Lucky.models import House
        for house in House.objects.here().filter(status='setting_up'):
            bank.refresh_house(house)
        call_command('refresh_frontier', stdout=StringIO())
        for house in self.casinos.houses():
            bank.refresh_house(house)
            self.casinos.check_money(house)
        self.towns.books()

    def evr(self, account):
        return self.node.evr(account.address)


def open_both(both):
    from Frontier.models import Land
    from Lucky import bank
    world, admin = both.world, both.world.operator
    fields = from_before(form_of(world, 'Lantern Port', **existing('coin', APPLES, '2000')))
    world.post(admin, 'frontier_create', {**fields, 'step': 'confirm'}, expect='is being set up')
    house = bank.create_house(admin.user, title='Night Garden', source='existing', coin=APPLES, deposit='3000', options=casino_values(
        min_bet='0.01', max_bet='10', risk_percent='5', machine_share='0'))
    both.block()
    land = Land.objects.get(title='Lantern Port')
    house.refresh_from_db()
    # A casino waits, paused, until it is joined to a town (Lucky/bank.refresh_house).
    check((land.status, house.status) == ('open', 'paused'), f'the town is {land.status} and the casino {house.status}')
    return land, house


def joining(both, land, house):
    from Frontier import night
    from Lucky import district
    world, admin = both.world, both.world.operator
    page = world.page(admin, 'lucky_manage_district', (house.pk,))
    check('Lantern Port' in page and 'Make it the night district' in page, 'the town is not offered')
    world.post(admin, 'lucky_district_join', {'land': land.pk, 'rent': '1'}, (house.pk,), expect='is now the night district of Lantern Port')
    house.refresh_from_db()
    check(night.is_open(land) and district.of_house(house).land == land and house.status == 'open', 'the district did not open')


def straight_there_and_back(both, land, house, ann):
    """Apples go into town from the wallet, then to the seat, are played, and come back into town. Ann pays every fee, and her apples in the wallet never move."""
    from Frontier.models import Shipment
    from Lucky.models import Transfer
    towns, casinos, world = both.towns, both.casinos, both.world
    world.post(ann, 'frontier_bring', {'unit': 'coin', 'amount': '300'}, (land.pk,), expect='is on its way into town')
    both.block()
    check(towns.purse(ann, land) == 300, f'ann has {towns.purse(ann, land)} in town')
    wallet, evr = both.node.asset(ann.address, APPLES), both.evr(ann)
    town_pot, casino_pot = both.node.asset(land.pot.address, APPLES), both.node.asset(house.pot.address, APPLES)

    world.post(ann, 'lucky_district_to_seat', {'amount': '200'}, (house.pk,), expect='is on its way to your seat')
    check(casinos.chips(house, ann) == 0 and towns.purse(ann, land) == 100, 'the seat counted before the block, or the town did not take it off')
    both.block()
    there = towns.last('frontier_take')
    fee = towns.fee(there)
    check(casinos.chips(house, ann) == 200, f'ann has {casinos.chips(house, ann)} chips')
    check(Transfer.objects.get(action=there).kind == Transfer.KIND_BRING, 'the chips did not come as brought')
    check(both.node.asset(land.pot.address, APPLES) == town_pot - 200 and both.node.asset(house.pot.address, APPLES) == casino_pot + 200,
          'the apples did not go from one pot to the other')
    check((both.node.asset(ann.address, APPLES), both.evr(ann)) == (wallet, evr - fee), 'the wallet paid more than the fee')
    statement = Shipment.objects.get(action=there).statement
    check(statement['sent']['to'] == house.pot.address, 'the statement names another address')

    rounds = 0
    for _round in range(25):
        casinos.play(house, ann, 'wheel', Decimal('1'), choice='calm')
        rounds += 1
    left = casinos.chips(house, ann)
    evr = both.evr(ann)
    world.post(ann, 'lucky_district_to_town', {'amount': str(left), 'coin': APPLES}, (house.pk,), expect='is on its way into town')
    both.block()
    back = towns.last('lucky_cash_out')
    back_fee = towns.fee(back)
    check(casinos.chips(house, ann) == 0 and towns.purse(ann, land) == 100 + left, f'ann has {towns.purse(ann, land)} in town')
    check((both.node.asset(ann.address, APPLES), both.evr(ann)) == (wallet, evr - back_fee), 'the wallet paid more than the fee')
    transfer = Transfer.objects.get(action=back)
    check(transfer.proof['end'] is not None and casinos.proof_on_the_node(transfer), 'the payment into town carries no proof')
    return fee, back_fee, rounds, left


def rent(both, land, house):
    from Frontier import night
    from Frontier.models import Account
    from Lucky import district
    from Lucky.models import House

    def owner(name):
        return Decimal(Account.objects.filter(land=land, owner=name, unit='coin').values_list('sats', flat=True).first() or 0) / SATS
    joined = district.of_house(house)
    due, _upto = district.rent_due(joined)
    check(due == 25 * SATS // 100, f'{due} satoshis of rent are due for 25 bets of 1')
    admin_evr, chest, bank_before = both.evr(both.world.operator), owner('chest'), House.objects.get(pk=house.pk).bank_sats
    action = district.pay_rent(house)
    check(action is not None and district.pay_rent(house) is None, 'rent was not paid once')
    both.block()
    fee = both.towns.fee(both.towns.last('lucky_rent'))
    check(both.evr(both.world.operator) == admin_evr - fee, 'the admin paid more than the fee')
    check(House.objects.get(pk=house.pk).bank_sats == bank_before - due, 'the bank did not pay it')
    check((owner('dues:night'), owner(night.JAR), owner('chest') - chest) == (Decimal('0.075'), Decimal('0.125'), Decimal('0.05')),
          f'the rent was shared as {owner("dues:night")}, {owner(night.JAR)} and {owner("chest") - chest}')
    return fee


def night_shift(both, land, ann):
    """A grown quib moves into town, works four hours, and is paid its part of the jar."""
    from Frontier import wharf
    from Frontier.models import Resident
    from Quibloom import coin
    world, towns = both.world, both.towns
    garden = coin.create_garden(world.operator.user, title='Night Nursery', coin_choice='existing', coin=APPLES, deposit='1', options=values())
    world.confirm('quibloom_open')
    quib = grow(Play(world, garden), ann)
    wharf.settle_quib(land, ann.user, quib.asset)
    both.block()
    resident = Resident.objects.get(land=land, quib=quib)
    check(resident.status == 'here', f'the quib is {resident.status}')
    had = towns.purse(ann, land)
    towns.ask(ann, land, 'night_shift', resident=resident.pk, hours=4)
    check(Resident.objects.get(pk=resident.pk).job == 'shift', 'the quib is not on shift')
    towns.pass_time(hours=4)
    both.block()
    got = towns.purse(ann, land) - had
    check(Resident.objects.get(pk=resident.pk).job == '' and got > 0, f'the shift ended with {got}')
    return got


def run(world):
    from Frontier import clock
    world.set_up_house()
    both = Both(world)
    usual = clock.now
    with patch('Frontier.clock.now', lambda land: usual(land) + both.towns.ahead), patch('Frontier.manage.storage_is_ready', lambda: True), \
            patch('Quibloom.fund.look'):
        from Tome.rpc_client import using_network_mode
        with using_network_mode(MODE):
            land, house = open_both(both)
            joining(both, land, house)
            ann = both.towns.person('ann-of-night', evr=30, apples=400)
            there, back, rounds, left = straight_there_and_back(both, land, house, ann)
            rent_fee = rent(both, land, house)
            tips = night_shift(both, land, ann)
    return (
        f'fees in EVR: town to seat {there}, seat to town {back}, rent {rent_fee}; {rounds} rounds, {left.normalize():f} APPLES came back into town; '
        f'a four-hour night shift earned {tips.normalize():f} APPLES; the books of both were right after every block'
    )
