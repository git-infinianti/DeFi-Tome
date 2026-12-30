"""Where the casino and Quibloom meet.

A player's quib sits with them at every game. If it is well looked after it brings them a few chips a day, and a big win
can bring it a treat for its bag. It never changes a result: rounds are played and paid before anything here is asked.

Lock the casino first and the keeper after it. Quibloom never takes the lock of a casino, so the two can't wait for each other.
Nothing here asks the network anything.
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone as datetime_timezone
from fractions import Fraction

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from Casino.age import adults_only
from Casino.limits import SpendingLimitReached, check_break, check_player
from Practice.chain import EVR
from Quibloom import art, game, rules, upkeep, uptime
from Quibloom.care import EGG
from Quibloom.models import Garden, Quib
from User.templatetags.site_tags import amount

from . import play, refill
from .models import Entry, House, QuibGift
from .proof import coins

logger = logging.getLogger(__name__)

# The chips are worth at most this part of what the quib costs a day, so that nobody keeps quibs for the chips.
PART_OF_UPKEEP = 2
# All quibs together get at most a thousandth of the bank a day.
PART_OF_BANK = 1000
# A win of so many times the bet brings a treat.
BIG_WIN = 20
# Small things from the shop, each as likely as the others. None of them skips time.
TREATS = ('big_sun', 'big_moon', 'soft_brush', 'spark_net', 'night_timer')
FEELS = {'food': 'hungry', 'joy': 'bored', 'clean': 'in need of a wash', 'rest': 'tired'}


def _today():
    """Days since 1970, UTC."""
    return _day_of(timezone.now())


def _day_of(moment):
    return int(moment.timestamp() // 86400)


# ---------- The quib of a player ----------

def quib_of(house, user):
    """The quib that sits with a player, or None. Without a linked game, it is any that they look after on the same network.

    Its .seen is the pet as it is now.
    """
    if user is None or not user.is_authenticated:
        return None
    found = Quib.objects.filter(
        keeper__user=user, status__in=(Quib.STATUS_MAKING, Quib.STATUS_PLAYING),
        garden__status=Garden.STATUS_OPEN, garden__network_mode=house.network_mode,
    ).select_related('garden', 'keeper__garden')
    if house.garden_id:
        found = found.filter(garden=house.garden_id)
    quib = found.order_by('status', 'id').last()
    if quib is None:
        return None
    quib.seen = game.look(quib.keeper)
    # One that left since the last visit doesn't sit here any more, although nobody wrote it down yet.
    return quib if _is_egg(quib) or quib.seen.is_alive() else None


def _is_egg(quib):
    return quib.status == Quib.STATUS_MAKING or quib.seen.stage == EGG


def _shown(quib):
    """A quib for a page. What is in an egg stays a surprise."""
    is_egg = _is_egg(quib)
    return {
        'name': 'Your egg' if is_egg else art.title(quib.traits),
        'picture': f'{reverse("quibloom_picture", args=[quib.pk])}?form={"egg" if is_egg else quib.seen.form}',
        'mood_text': 'It waits to be hatched.' if is_egg else mood(quib.seen),
        'url': reverse('quibloom', args=[quib.garden_id]),
    }


def mood(pet):
    """How a pet is, in a few words."""
    if pet.seconds_to_leaving() >= 0.0:
        return 'It needs you now. Two or more of its needs are empty.'
    if pet.is_asleep():
        return 'Fast asleep.'
    low = [FEELS[need] for need in pet.low_needs()]
    if low:
        return f'A little {", ".join(low[:-1])}{" and " if len(low) > 1 else ""}{low[-1]}.'
    return 'Feeling good.' if pet.average() >= 70 else 'Doing fine.'


# ---------- At the games ----------

def extras(house, seat):
    """What the games show of the player's quib: added to every answer of the API. JSON, and quick to get."""
    quib = quib_of(house, seat.user) if seat.user_id else None
    return {'quib': _shown(quib), 'notes': _notes(house, seat, quib)} if quib else {}


def after_round(house, seat, round):
    """Called inside the transaction of every finished round, with the locked house and seat."""
    try:
        # A savepoint, so that whatever goes wrong here leaves the round as it is.
        with transaction.atomic():
            _give_treat(house, seat, round)
    except Exception:
        logger.exception('The quib of seat %s got no treat for round %s.', seat.pk, round.pk)


def is_big_win(round):
    return Fraction(round.paid_sats) / Fraction(round.rate) >= BIG_WIN * round.bet_sats


def _give_treat(house, seat, round):
    if not (is_big_win(round) and house.rules['quib_treats'] and house.garden_id and seat.user_id):
        return
    quib = quib_of(house, seat.user)
    if quib is None or _is_egg(quib):
        return
    keeper = game.locked_keeper(quib.garden, seat.user)
    fitting = [item for item in TREATS if game.bag_room(keeper, item)]
    if game.current_quib(keeper) != quib or not fitting:
        return
    item = secrets.choice(fitting)
    _gift, is_first = QuibGift.objects.get_or_create(
        quib=quib, kind=QuibGift.KIND_TREAT, day=_today(), defaults={'house': house, 'item': item},
    )
    if is_first:
        # Only the bag changes, not the pet or its care, so the proof of game stays as it is.
        game.add_items(keeper, {item: 1})


def _notes(house, seat, quib):
    """What the last round brought the quib. Only the first big win of a day can have brought something."""
    last = seat.rounds.order_by('-id').first() if house.garden_id else None
    if last is None or not last.is_done or not is_big_win(last):
        return []
    day = _day_of(last.updated_at)
    treat = QuibGift.objects.filter(house=house, quib=quib, kind=QuibGift.KIND_TREAT, day=day).first()
    began = datetime.fromtimestamp(day * 86400, datetime_timezone.utc)
    same_day = seat.rounds.filter(is_done=True, paid_sats__gt=0, updated_at__gte=began, updated_at__lt=began + timedelta(days=1))
    if treat is None or any(is_big_win(one) for one in same_day.exclude(pk=last.pk)):
        return []
    return [f'Your quib got a treat for its bag: {rules.ITEMS[treat.item][0].lower()}.']


# ---------- Chips for a well-kept quib ----------

def daily_sats(house, garden):
    """The chips that a well-kept quib brings a day: what the casino gives, but no more than half of what the quib costs to keep."""
    chips = house.rules['quib_chips']
    costs = [one['per_day'] for one in upkeep.offered(garden.rules)]
    paid_in = upkeep.coin_of(garden)
    if costs and paid_in == house.coin:
        chips = min(chips, min(costs) / PART_OF_UPKEEP)
    elif costs and paid_in == EVR and house.sells_chips:
        chips = min(chips, min(costs) / PART_OF_UPKEEP / house.rules['chip_price'])
    step = 10 ** (8 - house.units)
    return int(chips * play.SATS) // step * step


def _why_not(house, quib):
    """Why a quib brings no chips now, or ''."""
    if quib.status == Quib.STATUS_MAKING:
        return 'Your quib is still being made. Its egg arrives in about a minute.'
    pet = quib.seen
    if pet.stage == EGG:
        return 'Hatch your egg first. A well-kept quib brings you chips every day.'
    if upkeep.is_overdue(quib, pet.last_time):
        return 'The upkeep of your quib isn\'t paid. Once it is, it brings you chips again.'
    if pet.average() < rules.GOOD_CARE or pet.seconds_to_leaving() >= 0.0:
        return 'Your quib needs some care first. Once it feels better, it brings you chips.'
    if QuibGift.objects.filter(quib=quib, kind=QuibGift.KIND_CHIPS, day=_today()).exists():
        return 'Your quib brought its chips for today. It has new ones tomorrow.'
    if not _bank_has(house, daily_sats(house, quib.garden)):
        return 'The bank has no more chips for quibs today. Your quib can try again tomorrow.'
    return ''


def _bank_has(house, sats):
    given = QuibGift.objects.filter(house=house, kind=QuibGift.KIND_CHIPS, day=_today()).aggregate(sum=Sum('amount_sats'))['sum'] or 0
    return given + sats <= house.bank_sats // PART_OF_BANK and sats <= house.bank_sats - play.at_risk(house)


def claim_chips(house, user):
    """Take the chips that the player's quib has for them today. Returns the Entry."""
    try:
        check_player(user)
    except SpendingLimitReached as exc:
        raise play.LuckyError(str(exc)) from exc
    # So that nobody's quib looks neglected because the site was away.
    uptime.ensure()
    seat = play.seat_of(house, user)
    with transaction.atomic():
        house, seat = play.lock(house), play.fresh(seat)
        if house.status != House.STATUS_OPEN:
            raise play.LuckyError('This casino isn\'t open right now.')
        if quib_of(house, user) is None or not house.garden_id:
            raise play.LuckyError('You have no quib that brings you chips here.')
        # The same quib could be asked by two casinos at once.
        game.locked_keeper(house.garden, user)
        quib = quib_of(house, user)
        sats = daily_sats(house, house.garden)
        problem = _why_not(house, quib) if quib and sats else 'Quibs bring no chips here.'
        if problem:
            raise play.LuckyError(problem)
        QuibGift.objects.create(house=house, quib=quib, kind=QuibGift.KIND_CHIPS, day=_today(), amount_sats=sats)
        play.close_empty(seat)
        entry = play.add_entry(seat, Entry.KIND_GIFT, sats, quib=quib.asset)
        house.bank_sats -= sats
        play.save(house, 'bank_sats')
        return entry


def chips_today(house, user):
    """The quib of a player and its chips, for a panel: {quib, chips, can_collect, note, new_quib}. note: why there are none now."""
    quib, garden = quib_of(house, user), house.garden
    shown = {'quib': quib and _shown(quib), 'chips': 0, 'can_collect': False, 'note': '', 'garden': garden}
    if garden is None or garden.status != Garden.STATUS_OPEN or house.status != House.STATUS_OPEN or is_on_break(user):
        return shown
    shown['chips'] = coins(daily_sats(house, garden))
    if quib and shown['chips']:
        shown['note'] = _why_not(house, quib)
        shown['can_collect'] = not shown['note']
    return shown


def is_on_break(user):
    """Somebody who takes a break from betting isn't invited to it."""
    try:
        check_break(user)
    except SpendingLimitReached:
        return True
    return False


@login_required
@require_POST
@adults_only
def quib_chips(request, house_id):
    house = get_object_or_404(House.objects.here().exclude(status=House.STATUS_FAILED), pk=house_id)
    try:
        entry = claim_chips(house, request.user)
        messages.success(request, f'Your quib brought you {amount(coins(entry.amount_sats))} {house.coin_name}.')
    except play.LuckyError as exc:
        messages.error(request, str(exc))
    return redirect('lucky', house.pk)


# ---------- From Quibloom to the casino ----------

def casino_for(garden):
    """The casino to go to from a Quibloom game: the one that links it, else one with its coin, else any that is open."""
    houses = House.objects.filter(network_mode=garden.network_mode, status=House.STATUS_OPEN).select_related('garden')
    return min(houses, key=lambda one: (one.garden_id != garden.pk, one.coin != garden.coin, one.pk), default=None)


def way_between(house, garden):
    """The pool in which the coins of a Quibloom game are swapped for chips at the price of the moment, or None. There is no fixed rate."""
    return None if house.coin == garden.coin else refill.pool_of(house, garden.coin)
