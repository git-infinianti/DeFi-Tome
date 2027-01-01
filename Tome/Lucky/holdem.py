"""Hold'em with the chips of a casino. The game itself is in the app Poker. Here is only what moves chips.

A buy-in leaves the seat and lies on the table until the game is over. Then the whole pot goes to the winner. The bank takes
no part in it and no cut, and nothing here is sent over the network.

Poker locks its table first and the casino after it. Nothing locks them the other way round, so the two can't wait for each other.
"""
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from django.db.models import Count, F, Q, Sum

from Poker.models import PokerSeat, PokerTable

from . import play
from .models import Entry, House
from .proof import coins, plain

SEATS = (2, 3, 4, 5, 6)
# Tables whose chips are not with a player.
OPEN_STATUSES = (PokerTable.STATUS_WAITING, PokerTable.STATUS_PLAYING)
TABLES_SHOWN = 12


def on_tables(house):
    """The chips that lie on the tables of a casino, in satoshis. They belong to the players there."""
    seats = PokerSeat.objects.filter(table__house=house, table__status__in=OPEN_STATUSES, left_at=None)
    return seats.aggregate(sum=Sum('table__buy_in_sats'))['sum'] or 0


# ---------- Before a game ----------

def require_open(house):
    """Refuse to begin anything new at a casino that is paused or has no tables."""
    house = House.objects.get(pk=house.pk)
    if house.status == House.STATUS_PAUSED:
        from . import district
        if district.of_house(house) is None:
            raise play.LuckyError('This casino only opens as the night district of a town, and right now it is in none, so no new game can start. '
                                  'You can leave a table and take your chips with you.')
        raise play.LuckyError('This casino is paused, so no new game can start. You can leave a table and take your chips with you.')
    if house.status != House.STATUS_OPEN:
        raise play.LuckyError('This casino is being set up. Try again in about a minute.')
    if not house.rules['holdem']:
        raise play.LuckyError("There are no Hold'em tables at this casino.")


def read_buy_in(house, typed):
    """The buy-in that somebody typed, in satoshis. There is no highest one, because the bank has nothing to lose."""
    try:
        amount = Decimal(str(typed or '').strip().replace(',', ''))
    except InvalidOperation:
        amount = Decimal('NaN')
    least = house.rules['min_bet']
    if not amount.is_finite() or not least <= amount <= 21_000_000_000:
        raise play.LuckyError(f'Choose a buy-in of at least {plain(least)} {house.coin_name}.')
    sats = amount * play.SATS
    if sats % 10 ** (8 - house.units):
        raise play.LuckyError(
            f'{house.coin_name} only comes in whole numbers.' if house.units == 0
            else f'{house.coin_name} has at most {house.units} decimal places.'
        )
    return int(sats)


# ---------- Chips on and off the table ----------
# Call these inside the transaction that holds the lock of the table.

def buy_in(table, user):
    """Move a buy-in from a player's balance to the table."""
    house = play.lock(table.house)
    require_open(house)
    from .district import loan_problem
    problem = loan_problem(house, user)
    if problem:
        raise play.LuckyError(problem)
    _move(house, table, user, -table.buy_in_sats, 'Buy-in')


def give_back(table, user):
    """Return a buy-in, because the game never started or the player left before it did."""
    _move(play.lock(table.house), table, user, table.buy_in_sats, 'Buy-in returned')


def pay_winner(table, seats):
    """The whole pot goes to the winner."""
    seat = next(seat for seat in seats if seat.player_id == table.winner_id)
    _pay(table, seat, table.buy_in_sats * len(seats), 'Won the table')


def share_out(table, seats):
    """Share the pot of a game that everyone left, by the table chips that each had after the last hand."""
    pot, step = table.buy_in_sats * len(seats), 10 ** (8 - table.house.units)
    total = sum(seat.chips for seat in seats)
    shares = {seat.pk: pot * seat.chips // total // step * step for seat in seats}
    # What can't be divided goes to whoever is ahead.
    shares[max(seats, key=lambda seat: seat.chips).pk] += pot - sum(shares.values())
    for seat in seats:
        if shares[seat.pk]:
            _pay(table, seat, shares[seat.pk], 'Share of a game that everyone left')


def _pay(table, seat, sats, what):
    _move(play.lock(table.house), table, seat.player, sats, what)
    seat.paid_sats = sats
    seat.save(update_fields=['paid_sats'])


def _move(house, table, user, sats, what):
    play.add_entry(play.fresh(play.seat_of(house, user)), Entry.KIND_HOLDEM, sats, table=table.pk, what=what)


# ---------- What people see ----------

def buy_in_of(table):
    return coins(table.buy_in_sats)


def quibs_at(table, users):
    """The quib that sits with each player: {player id: {'name', 'picture'}}. An egg stays an egg."""
    # Quibloom's pages are built on the same parts as the tables, so this has to wait until both are there.
    from . import quib_link
    place = table.house or SimpleNamespace(network_mode=table.network_mode, garden_id=None)
    found = {}
    for user in users:
        quib = quib_link.quib_of(place, user)
        if quib:
            shown = quib_link._shown(quib)
            found[user.pk] = {'name': 'An egg' if quib_link._is_egg(quib) else shown['name'], 'picture': shown['picture']}
    return found


def tables_of(house, user):
    """What stands on the floor: the games of a visitor, and the tables with a free seat."""
    tables = PokerTable.objects.filter(house=house).select_related('host').annotate(
        taken=Count('seats', filter=Q(seats__left_at=None)),
    )
    mine = tables.none()
    if user.is_authenticated:
        # Whoever is out of a game has nothing to go back for.
        seats = PokerSeat.objects.filter(player=user, left_at=None, place=None)
        mine = tables.filter(pk__in=seats.values('table'), status__in=OPEN_STATUSES)
    free = tables.filter(status=PokerTable.STATUS_WAITING, taken__gt=0, taken__lt=F('seat_count')).exclude(pk__in=mine.values('pk'))
    return [_row(one) for one in mine], [_row(one) for one in free[:TABLES_SHOWN]]


def _row(table):
    return {'table': table, 'buy_in': buy_in_of(table), 'pot': buy_in_of(table) * table.seat_count}
