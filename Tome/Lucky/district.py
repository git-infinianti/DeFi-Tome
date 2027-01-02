"""A casino as the night district of a town of Quib Frontier.

An admin joins a casino to an open town that uses the same coin on the same network. From then on:

- Chips are coins of the town. A player moves them straight between their purse in town and their seat here, in one payment
  from one pot to the other, without their wallet in between. They pay the network fee, as with every other payment.
- What comes from the town is brought, never bought (Transfer.KIND_BRING and Entry.KIND_BRING), so it can't win the jackpot.
- Whoever has a loan running in the town can't bet here, or bring coins, until it is paid. Otherwise the lodge would lend
  what is lost at the tables.
- Once a day the bank pays the town a rent: a part of all chips that were bet on games that pay chips. The town shares it out
  between the guild that holds the Night Market, the quibs on a night shift and its chest (Frontier/night.py).
- Prizes in the goods of the town, which slot machines can pay, move into the town the same way as chips.

A casino is only open as the night district of a town. It has no door of its own in the arcade any more. A new casino waits,
paused, until an admin joins it to a town, and one whose district is taken away is paused again. Paused, nobody can bet, buy
chips or open a table, but every round and table that is open finishes and pays, and everybody can take out what they have, at
the cashier or, from another site, as a guest. Nothing that anybody has changes. See is_open_here() and the migration
0007_casinos_in_towns.
"""
import logging
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Min, Q, Sum
from django.utils import timezone

from Frontier import night, wharf
from Frontier.models import COIN, GOODS, Land, Loan, Settler, Shipment
from Frontier.open import require_open as require_town_open
from Chain.actions import perform, undo_for
from Chain.chain import AtomicTransaction, ChainError, to_amount, to_sats
from Chain.models import ChainAction
from Media.asset_metadata import StorageUnavailable, store_asset_metadata

from . import bank, guests, play
from .models import District, House, Round, Transfer
from .network import on_its_network
from .proof import plain

logger = logging.getLogger(__name__)

# The bank pays rent at most once in this time. An admin can ask for at most MOST_RENT percent of the bets.
RENT_EVERY = timedelta(days=1)
MOST_RENT = Decimal(5)


class DistrictError(ChainError):
    """It did not happen. The message is for the player or the admin."""


# ---------- Which casino is where ----------

def of_house(house):
    """The open district of a casino, or None."""
    return District.objects.filter(house=house, is_open=True).select_related('land__pot').first()


def of_land(land):
    """The open district of a town, or None."""
    return District.objects.filter(land=land, is_open=True).select_related('house__pot').first()


def is_open_here(house):
    """Whether players may begin something new at this casino: it is open and the night district of a town."""
    return house.status == House.STATUS_OPEN and District.objects.filter(house=house, is_open=True).exists()


CLOSED_TEXT = ('This casino only opens as the night district of a town in Quib Frontier, and right now it is in none. '
               'Your chips are safe: finish what you started, and take them out at the cashier.')


def closed_text(house):
    """Why a paused casino takes no new bets, for players."""
    if of_house(house) is None:
        return CLOSED_TEXT
    return ''


def town_coin(land):
    ware = land.wares.get(COIN)
    return ware.asset if ware else ''


def why_not(house, land):
    """Why this casino can't become the night district of this town, or ''."""
    if house.network_mode != land.network_mode:
        return 'The casino and the town are on different networks.'
    if house.coin != town_coin(land):
        return f'The casino pays in {house.coin}, and the town in {town_coin(land) or "a coin that is not made yet"}. A night district uses the coin of its town.'
    if land.status != Land.STATUS_OPEN:
        return 'The town is not open.'
    if house.status not in (House.STATUS_OPEN, House.STATUS_PAUSED):
        return 'The casino is not open yet.'
    if District.objects.filter(land=land, is_open=True).exclude(house=house).exists():
        return 'This town already has a night district.'
    if District.objects.filter(house=house, is_open=True).exclude(land=land).exists():
        return 'This casino is already the night district of another town.'
    return ''


def candidates(house):
    """Towns that this casino could join."""
    if of_house(house):
        return []
    found = Land.objects.filter(network_mode=house.network_mode, status=Land.STATUS_OPEN, ware__unit=COIN, ware__asset=house.coin)
    return [land for land in found.distinct() if not why_not(house, land)]


def read_rent(value):
    try:
        percent = Decimal(str(value).strip() or '0')
    except (InvalidOperation, ValueError) as exc:
        raise DistrictError('The rent must be a number of percent.') from exc
    if not percent.is_finite() or not 0 <= percent <= MOST_RENT or percent != percent.quantize(Decimal('0.01')):
        raise DistrictError(f'The rent is between 0 and {MOST_RENT} percent of the bets, with at most two decimal places.')
    return percent


# ---------- For admins ----------

def join(user, house, land, rent_percent):
    """Make a casino the night district of a town. Returns the District."""
    rent = read_rent(rent_percent)
    with transaction.atomic():
        house, land = play.lock(house), Land.objects.select_for_update().get(pk=land.pk)
        problem = why_not(house, land)
        if problem:
            raise DistrictError(problem)
        last_round = Round.objects.filter(seat__house=house).order_by('-pk').values_list('pk', flat=True).first() or 0
        district, is_new = District.objects.get_or_create(
            house=house, defaults={'land': land, 'rent_percent': rent, 'rent_round': last_round, 'created_by': user},
        )
        if not is_new:
            if district.land_id != land.pk:
                raise DistrictError('This casino was the night district of another town. It can only go back there.')
            # Bets while it was away pay no rent.
            district.is_open, district.rent_percent, district.rent_round = True, rent, max(district.rent_round, last_round)
            district.save(update_fields=['is_open', 'rent_percent', 'rent_round', 'updated_at'])
        # Joining a town is what opens a casino.
        House.objects.filter(pk=house.pk, status=House.STATUS_PAUSED).update(status=House.STATUS_OPEN)
        night.set_open(land, True, house.title)
    house.refresh_from_db(fields=['status'])
    return district


def set_rent(district, rent_percent):
    """Returns the District."""
    district.rent_percent = read_rent(rent_percent)
    district.save(update_fields=['rent_percent', 'updated_at'])
    return district


def leave(district):
    """Take the district away. Quibs on shift come home with their tips. What is on its way still arrives. Returns the District.

    Without a town the casino has no door, so it is paused: nobody begins anything new, and everybody can finish and cash out."""
    with transaction.atomic():
        District.objects.filter(pk=district.pk).update(is_open=False, updated_at=timezone.now())
        House.objects.filter(pk=district.house_id, status=House.STATUS_OPEN).update(status=House.STATUS_PAUSED)
        night.set_open(district.land, False)
    district.is_open = False
    return district


# ---------- Loans ----------

def loan_problem(house, user):
    """Why this player can't bet here now, or ''."""
    district = of_house(house)
    if district is None or user is None or not user.is_authenticated:
        return ''
    if Loan.objects.filter(land=district.land, settler__user=user, status__in=Loan.RUNNING).exists():
        return f'You have a loan running in {district.land.title}. Pay it back at the lodge first, then you can play here again.'
    return ''


# ---------- Between the purse in town and the seat ----------

def _open_of(house):
    district = of_house(house)
    if district is None:
        raise DistrictError('This casino is not the night district of a town.')
    return district


def _no_guest(user):
    if guests.guest_of(user):
        raise DistrictError('Players from another site move coins through their own wallet.')


def unit_of(land, coin):
    """The unit of the town that is this coin, or None."""
    return next((unit for unit in (COIN, *GOODS) if unit in land.wares and land.wares[unit].asset == coin), None)


@on_its_network
def to_seat(house, user, amount=None):
    """Move coins from the player's purse in town to their seat here. Returns the Shipment that leaves the town."""
    district = _open_of(house)
    _no_guest(user)
    bank._require_open(house)
    problem = loan_problem(house, user)
    if problem:
        raise DistrictError(problem)
    bank._check_may_bet(user)
    seat = play.seat_of(house, user)

    def then(action, sats):
        Transfer.objects.create(house=house, seat=seat, kind=Transfer.KIND_BRING, coin=house.coin, amount=to_amount(sats), action=action)
    return wharf.take(district.land, user, COIN, amount, elsewhere=(house.pot.address, then))


@on_its_network
def to_town(house, user, amount=None, coin=None):
    """Move chips, or goods of the town that were won here, from the seat to the player's purse in town. Returns the Transfer."""
    district = _open_of(house)
    _no_guest(user)
    land, coin = district.land, coin or house.coin
    unit = unit_of(land, coin)
    if unit is None:
        raise DistrictError('Only chips and the goods of the town can move into town.')
    require_town_open(land)
    from Frontier import play as town
    settler = town.settler_of(land, user)

    def then(action, sent):
        wharf.same_pot(land)
        Shipment.objects.create(land=land, settler=settler, kind=Shipment.IN, unit=unit, sats=to_sats(sent), action=action)
    return bank._twice(lambda: bank._pay_out(house, user, coin, amount, elsewhere=(land.pot.address, then)))


def most_to_seat(land, user):
    """What the player has in town that can move here, in satoshis."""
    settler = Settler.objects.filter(land=land, user=user).first()
    if settler is None:
        return 0
    held = land.accounts.filter(owner=settler.owner, unit=COIN).values_list('sats', flat=True).first() or 0
    return wharf.most_out(held, land.wares[COIN].units)


# ---------- Slot machines that pay goods of the town ----------

def town_price(house, coin):
    """How much of a good of the town one chip buys at its market, on average over the last hour, as a Decimal. None where that is no
    good of the town of a district, or its stall has no price. refill.py goes by it where no pool of this site trades the good."""
    joined = of_house(house)
    unit = unit_of(joined.land, coin) if joined else None
    if unit not in GOODS:
        return None
    from Frontier import market
    price = market.average(joined.land, unit)
    return Decimal(price.denominator) / Decimal(price.numerator) if price else None


# ---------- Rent ----------

def _rounds_for_rent(district):
    """(the rounds whose bets pay rent now, the last round id that they reach). Up to the first round that is still open."""
    rounds = Round.objects.filter(seat__house=district.house, pk__gt=district.rent_round)
    open_first = rounds.filter(is_done=False).aggregate(first=Min('pk'))['first']
    if open_first is not None:
        rounds = rounds.filter(pk__lt=open_first)
    upto = rounds.order_by('-pk').values_list('pk', flat=True).first() or district.rent_round
    # Bets at a machine that pays another coin are traded for that coin, so they are not in the bank.
    return rounds.filter(Q(machine__isnull=True) | Q(machine__coin=district.house.coin), is_done=True), upto


def _new_rent(district):
    """(the rent in satoshis for bets since the last payment, the last round id that it covers). Without what is still owed."""
    rounds, upto = _rounds_for_rent(district)
    bets = rounds.aggregate(sum=Sum('bet_sats'))['sum'] or 0
    house = district.house
    step = 10 ** (8 - house.units)
    sats = int(Decimal(bets) * district.rent_percent / 100) // step * step
    return sats, upto


def rent_due(district):
    """(the rent in satoshis that is due now, the last round id that it covers). Rent still owed from before comes with it."""
    sats, upto = _new_rent(district)
    return sats + district.rent_owed_sats, upto


# 2: rent the bank could not spare is owed, and carried in owed_before and owed_after.
RENT_STATEMENT = 2


def rent_statement(district, due, sats, was, upto):
    """What a payment of rent carries in its metadata: which rounds it is for, and how it follows from their bets.

    Each round is [its number, the chips bet]. The proof that comes with every cash-out of a seat has the same rounds with their
    secrets, so anybody can check that these rounds were played, and that the rent is the part of their bets that the town asked for.
    """
    house, land = district.house, district.land
    rounds, _upto = _rounds_for_rent(district)
    listed = [[number, plain(Decimal(bet) / 10 ** 8)] for number, bet in rounds.filter(pk__lte=upto).order_by('pk').values_list('pk', 'bet_sats')]
    return {
        'night_rent': RENT_STATEMENT, 'casino': house.title, 'coin': house.coin, 'network': house.network_mode, 'rules_hash': house.rules_hash,
        'town': land.title, 'to': land.pot.address, 'rent_percent': plain(district.rent_percent),
        # Rounds after the one number up to and with the other.
        'after_round': was, 'up_to_round': upto, 'rounds': listed,
        'bets': plain(sum((Decimal(bet) for _number, bet in listed), Decimal(0))),
        # due is the part of the bets plus owed_before. Less than due is paid only when the bank could not spare more; the rest
        # stays owed (owed_after) and comes first in the next payment. Nothing is ever forgiven.
        'owed_before': plain(Decimal(district.rent_owed_sats) / 10 ** 8),
        'due': plain(Decimal(due) / 10 ** 8), 'paid': plain(Decimal(sats) / 10 ** 8),
        'owed_after': plain(Decimal(due - sats) / 10 ** 8),
    }


def _last_rent(house):
    return house.transfers.filter(kind=Transfer.KIND_RENT).exclude(action__status=ChainAction.STATUS_FAILED).order_by('-id').first()


@on_its_network
def pay_rent(house):
    """Pay the town what is due, at most once a day. For the regular job. Returns the ChainAction, or None."""
    district = of_house(house)
    if district is None or house.status != House.STATUS_OPEN or district.land.status != Land.STATUS_OPEN or not district.rent_percent:
        return None
    last = _last_rent(house)
    if last and (last.action.status in ChainAction.OPEN_STATUSES or last.created_at > timezone.now() - RENT_EVERY):
        return None
    due, upto = rent_due(district)
    free = house.bank_sats - play.at_risk(house)
    sats = min(due, max(free, 0)) // 10 ** (8 - house.units) * 10 ** (8 - house.units)
    if sats <= 0:
        return None
    land, amount, was, owed = district.land, to_amount(sats), district.rent_round, district.rent_owed_sats
    # Proof of game: the payment itself names the rounds that it is for. Without file storage nothing is paid, and the next run tries again.
    try:
        cid = store_asset_metadata(rent_statement(district, due, sats, was, upto))
    except StorageUnavailable:
        logger.warning('%s could not pay rent to %s: file storage (IPFS) is off.', house, land)
        return None
    payer = bank._payer(district.created_by)
    build = AtomicTransaction(payer)
    build.move(bank._pot(house), land.pot.address, house.coin, amount, message=cid)

    def record(action):
        locked = play.lock(house)
        now = District.objects.select_for_update().get(pk=district.pk)
        if not now.is_open or now.rent_round != was or now.rent_owed_sats != owed:
            raise DistrictError('The district changed in the meantime.')
        if locked.bank_sats - play.at_risk(locked) < sats:
            raise DistrictError('The bank changed in the meantime.')
        locked.bank_sats -= sats
        play.save(locked, 'bank_sats')
        now.rent_round, now.rent_owed_sats = upto, due - sats
        now.save(update_fields=['rent_round', 'rent_owed_sats', 'updated_at'])
        wharf.same_pot(land)
        Transfer.objects.create(house=house, kind=Transfer.KIND_RENT, coin=house.coin, amount=amount, action=action,
                                proof={'rounds': [was, upto], 'land': land.pk, 'statement': cid, 'owed': [owed, due - sats]})
        Shipment.objects.create(land=land, kind=Shipment.RENT, unit=COIN, sats=sats, action=action, statement_cid=cid)
    return perform(
        district.created_by, 'lucky_rent', f'{house.title} paid {plain(amount)} {house.coin_name} rent to {land.title}', build, record=record,
    )


@undo_for('lucky_rent')
def _undo_rent(action):
    """The rent never went: it is back in the bank, and the same bets pay it the next time."""
    transfer = Transfer.objects.select_related('house').get(action=action)
    house = play.lock(transfer.house)
    house.bank_sats += to_sats(transfer.amount)
    play.save(house, 'bank_sats')
    was, upto = transfer.proof['rounds']
    # Payments from before arrears were kept owed nothing.
    before, after = transfer.proof.get('owed', [0, 0])
    District.objects.filter(house=house, rent_round=upto, rent_owed_sats=after).update(rent_round=was, rent_owed_sats=before)


def rent_text(district):
    """For people: what the rent is, in words."""
    return f'{district.rent_percent.normalize():f} percent of all chips that are bet, once a day'

