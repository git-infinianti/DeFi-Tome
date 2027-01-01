"""The daily wheel: one spin a day for every player, at no cost, with real prizes.

Chips come from the bank when they are won, up to a limit a day and never out of what others are playing for. Other coins
and one-of-a-kind assets come from a pool for each, which an admin filled from their own wallet. EVR and bitcoin are never
on it. While the wheel can't pay every prize that it shows, nobody can spin it, so its odds are always true.

The main prizes are quibs of the five levels of Quibloom, better ones more rarely. What is won is a claim to one (QuibClaim):
the level for certain, not the making of it, which its player pays as for any new quib. The claim turns into the quib on offer
to that player in that game, drawn with 100% for its level, so everything after that is up to Quibloom. A claim is used as soon
as its quib was paid for, and open again if that payment never happened, because that is read from the quib itself.

A spin uses the open book of a seat, with a draw of its own (proof.wheel_place). The places are kept with it as they were,
so that anyone can check it once the secret of the book is shown.

One person with many accounts is what costs money here. So an account has to be a day old, have had 100 EVR from outside
the site in its wallet (deposits.py) and have made a quib, and there is an end to the spins and the chips of a day. The site never looks at where players come from.
"""
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone as utc
from decimal import Decimal
from fractions import Fraction

from django.conf import settings
from django.db import transaction
from django.db.models import Q, Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode

from Casino.limits import SpendingLimitReached, check_break, format_time
from Practice.actions import perform, undo_for
from Practice.chain import EVR, AtomicTransaction, PracticeError, coin_data, parse_amount, to_sats
from Practice.models import ChainAction
from Quibloom import draw, game, quibs
from Quibloom.coin import coin_title
from Quibloom.models import Garden, Quib, QuibMove
from Quibloom.rules import RARITIES
from Wallet.asset_names import normalize_asset_name

from . import bank, deposits, guests, play
from .games.fair import commitment
from .models import DailyPool, DailySpin, DailyWheel, Entry, House, QuibClaim, Transfer
from .network import on_its_network
from .proof import coins, plain, wheel_place

DAY = 24 * 60 * 60
NEW_FOR = timedelta(days=1)
LEAST_PLACES, MOST_PLACES, MOST_WEIGHT = 2, 12, 1_000_000
MOST_SPINS = 100_000
# Of the bank: the chips a day of a new wheel, and the most that an admin can choose.
USUAL_PART, MOST_PART = Fraction(1, 10_000), Fraction(1, 100)
# What a new wheel starts with, in smallest bets, and how likely each is out of STARTER_WEIGHT. The rest is nothing.
STARTER = ((5, 250), (10, 170), (20, 80), (50, 30), (100, 10))
# The same for the quibs of each level. No common ones: an ordinary egg costs the same and can hold more than that.
# They are few, because whoever has many accounts wins the most: an account costs about as much as an egg (scripts/quib_economy).
STARTER_QUIBS = (0, 40, 10, 3, 0)
STARTER_WEIGHT = 1000
CLAIM_DAYS, MOST_QUIBS = 30, 1000
# How long a claim still holds after a payment for it failed, however late that was.
TRY_AGAIN = timedelta(days=7)
NOTHING_SPRITE, SINGLE_SPRITES = 'leaf', ('crown', 'queen', 'king', 'wizard', 'joker', 'pirate')
CHIP_SPRITES = ('chip', 'coin', 'lantern', 'golden_light', 'seven', 'bar')
QUIB_SPRITES = ('mossquib', 'bloomquib', 'tidequib', 'violquib', 'solquib')
COIN_SPRITES = ('gem', 'star', 'clover', 'moon_drop', 'sun_drop', 'light', 'egg')


# ---------- Days ----------

def today():
    """Days since 1970, UTC. The same for everyone."""
    return int(timezone.now().timestamp()) // DAY


def start_of(day):
    return datetime.fromtimestamp(day * DAY, utc.utc)


# A claim that was not used: its quib was never paid for.
OPEN = Q(quib=None) | Q(quib__status=Quib.STATUS_OFFERED)


# ---------- What is on a wheel ----------

def wheel_of(house):
    """The wheel of a casino for its admins, closed and with a few prizes to begin with."""
    wheel = DailyWheel.objects.filter(house=house).first()
    if wheel:
        return wheel
    step = _step(house)
    chips_a_day = house.bank_sats * USUAL_PART.numerator // USUAL_PART.denominator // step * step
    places, nothing = [], STARTER_WEIGHT
    for times, weight in STARTER:
        sats = int(house.rules['min_bet'] * times * play.SATS)
        if sats <= chips_a_day:
            places.append(_place(places, house.coin, house.coin_name, sats, weight))
            nothing -= weight
    for level, weight in enumerate(STARTER_QUIBS):
        if weight:
            places.append(_quib_place(places, level, weight))
            nothing -= weight
    places.append(_place(places, '', '', 0, nothing))
    return DailyWheel.objects.get_or_create(house=house, defaults={'chips_a_day_sats': chips_a_day, 'places': places})[0]


def _step(house):
    return 10 ** (8 - house.units)


def _place(places, coin, coin_name, sats, weight, sprite='', is_single=False, waits=False):
    return {
        'id': max((one['id'] for one in places), default=0) + 1, 'coin': coin, 'coin_name': coin_name, 'sats': sats, 'weight': weight,
        'sprite': sprite or _sprite(places, coin, CHIP_SPRITES), 'is_single': is_single, 'waits': waits,
        'level': None,
    }


def _quib_place(places, level, weight):
    """A place that gives a quib of a level. It has no coin: nothing leaves the casino."""
    return {**_place(places, '', '', 0, weight, QUIB_SPRITES[level]), 'level': level}


def quib_name(level):
    return f'{RARITIES[level]} quib'


def _sprite(places, coin, among):
    """A picture that no other place has, where there is one left."""
    used = [one['sprite'] for one in places]
    return min(among, key=used.count) if coin else NOTHING_SPRITE


def shown(wheel, user=None):
    """The places that a player can win at now, with what they see as odds.

    Without those whose coins are still on their way, and without quibs while there are none to win: see why_no_quibs().
    """
    has_quibs = any(is_quib(one) for one in wheel.places) and not why_no_quibs(wheel, user)
    return [one for one in wheel.places if not one['waits'] and (has_quibs or not is_quib(one))]


def is_quib(one):
    return one['level'] is not None


def prizes(places, coin=None):
    """The places where something is won, or only those with one coin."""
    return [one for one in places if (one['coin'] or is_quib(one)) and coin in (None, one['coin'])]


# ---------- Quibs ----------

def garden_of(wheel):
    """The Quibloom game that quibs are won for: the one of the casino if it is open, or else the one that the admin chose. Can be None."""
    return next((one for one in (wheel.house.garden, wheel.garden) if one and one.status == Garden.STATUS_OPEN
                 and one.network_mode == wheel.house.network_mode), None)


def quibs_left(wheel, day):
    return max(wheel.quibs_a_day - QuibClaim.objects.filter(spin__wheel=wheel, spin__day=day).count(), 0)


def open_claims(user):
    """What a player won and can still collect, the first to run out first."""
    if not getattr(user, 'is_authenticated', False):
        return QuibClaim.objects.none()
    return QuibClaim.objects.filter(OPEN, user=user, expires_at__gt=timezone.now()).select_related('garden', 'house', 'quib').order_by('expires_at')


def why_no_quibs(wheel, user=None):
    """Why no quib can be won on a wheel now, or not by this player, as a sentence. '' where they can."""
    if garden_of(wheel) is None:
        return 'No quibs can be won right now, because there is no open Quibloom game for them.'
    if not quibs_left(wheel, today()):
        return 'All quibs of today are won. There are new ones after 00:00 UTC.'
    if user is not None and open_claims(user).filter(house=wheel.house).exists():
        return 'You still have a quib to collect, so there are none on your wheel until you did, or until it runs out. All other chances are higher for it.'
    return ''


def ordinary_chance(claim):
    """The chance of its level or a better one with an ordinary new quib of the same game, in percent."""
    return sum(draw.chances(claim.garden.rules)[claim.level:])


def _checked(claim):
    """A claim that can still be collected, read again under a lock."""
    claim = QuibClaim.objects.select_related('garden', 'quib').get(pk=claim.pk)
    if claim.quib and claim.quib.status != Quib.STATUS_OFFERED:
        raise PracticeError('You already collected this quib.')
    if claim.expires_at <= timezone.now():
        raise PracticeError('This quib could be collected until ' + format_time(claim.expires_at) + '. That time is over.')
    return claim


@on_its_network
def prepare(house, user, claim):
    """Make the quib that was won the one that its player can pay for in its game. Returns the Quib.

    What was on offer to them there before and never paid for makes room, as when they bring in a quib from their wallet.
    """
    claim = QuibClaim.objects.select_related('garden').get(pk=claim.pk, user=user)
    garden = claim.garden
    _checked(claim)
    if garden.status == Garden.STATUS_OPEN and not game.needs_quib(game.keeper_for(garden, user)):
        raise PracticeError(f'You can only look after one quib at a time in {garden.title}. Take yours out to your wallet first, then collect this one.')
    quibs.offer(garden, user)
    with transaction.atomic():
        keeper = game.locked_keeper(garden, user)
        claim = _checked(claim)
        quibs._check_moves_done(keeper)
        if not game.needs_quib(keeper):
            raise PracticeError('You already look after a quib in this game.')
        if claim.quib:
            return claim.quib
        quibs._drop_offer(keeper)
        secret = draw.new_secret()
        claim.quib = Quib.objects.create(garden=garden, keeper=keeper, secret=secret, commitment=draw.commitment(secret), won_level=claim.level)
        claim.save(update_fields=['quib'])
        return claim.quib


def tidy_claims():
    """Quibs that were won and not collected in time are not on offer any more. Not while their game is closed or a payment just failed."""
    now = timezone.now()
    QuibClaim.objects.filter(OPEN, expires_at__gt=now, expires_at__lt=now + TRY_AGAIN).exclude(garden__status=Garden.STATUS_OPEN).update(expires_at=now + TRY_AGAIN)
    for claim in QuibClaim.objects.filter(expires_at__lte=now, quib__status=Quib.STATUS_OFFERED).select_related('garden', 'user', 'quib'):
        with transaction.atomic():
            keeper = game.locked_keeper(claim.garden, claim.user)
            quib = Quib.objects.filter(pk=claim.quib_id, status=Quib.STATUS_OFFERED).first()
            if quib is None:
                continue
            last = quib.moves.order_by('-action__updated_at').values_list('action__updated_at', flat=True).first()
            if last and last + TRY_AGAIN > now:
                QuibClaim.objects.filter(pk=claim.pk).update(expires_at=last + TRY_AGAIN)
            else:
                quibs._drop_offer(keeper)


# ---------- In words ----------

def odds(places):
    """How likely each place is, as [(place, Fraction, words)]."""
    total = sum(one['weight'] for one in places)
    return [(one, Fraction(one['weight'], total), chance_words(Fraction(one['weight'], total))) for one in places]


def chance_words(chance):
    """A chance in percent, and as one in so many. Cut off, not rounded, so that it never looks better than it is."""
    digits = 1 if chance >= Fraction(1, 100) else 4
    text = plain(Decimal(math.floor(chance * 100 * 10 ** digits)).scaleb(-digits)) + '%'
    if chance > Fraction(1, 2):
        return text
    often = 1 / chance
    if chance.denominator <= 10:
        return f'{text}, {chance.numerator} in {chance.denominator}'
    return f'{text}, {"" if often.denominator == 1 else "about "}1 in {round(often):,}'


def prize_words(one, sats=None):
    """What a place gives, for people."""
    if is_quib(one):
        return quib_name(one['level'])
    if not one['coin']:
        return 'Nothing'
    if one['is_single']:
        return one['coin']
    return f'{coins(one["sats"] if sats is None else sats).normalize():,f} {one["coin_name"]}'


def fingerprint(places):
    """Changes whenever the odds do. A player only ever spins the wheel that they saw."""
    text = json.dumps([[one['id'], one['coin'], one['sats'], one['weight'], one['level']] for one in places])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# ---------- Whether it can be spun ----------

def spins_on(wheel, day):
    return wheel.spins.filter(day=day)


def chips_left(house, wheel, day):
    """The chips of today's limit that nobody won yet."""
    return wheel.chips_a_day_sats - (spins_on(wheel, day).filter(coin=house.coin).aggregate(sum=Sum('amount_sats'))['sum'] or 0)


def why_closed(house, wheel, day, user=None):
    """Why nobody can spin the wheel now, as a sentence, or ''."""
    if house.status != House.STATUS_OPEN:
        return 'The casino is closed right now, and so is the daily wheel.'
    if not wheel.is_open:
        return 'The daily wheel is closed right now.'
    places = shown(wheel, user)
    if len(places) < LEAST_PLACES or not prizes(places):
        return 'The daily wheel is closed until it has new prizes.'
    if spins_on(wheel, day).count() >= wheel.spins_a_day:
        return f'All {wheel.spins_a_day:,} spins of today are used up. There are new ones after 00:00 UTC.'
    most = max((one['sats'] for one in prizes(places, house.coin)), default=0)
    if most > house.bank_sats - play.at_risk(house):
        return 'The bank is too low for the daily wheel right now, so it is closed for the moment.'
    if most > chips_left(house, wheel, day):
        return f'The wheel gave away most of today\'s {house.coin_name}, and can\'t pay its biggest prize any more. It opens again after 00:00 UTC.'
    pools = dict(wheel.pools.values_list('coin', 'pool_sats'))
    for one in prizes(places):
        if one['coin'] and one['coin'] != house.coin and one['sats'] > pools.get(one['coin'], 0):
            return f'The wheel ran low on {one["coin_name"]}, so it is closed until it is refilled.'
    return ''


def has_made_quib(house, user):
    """Whether they ever paid for a quib on the network of a casino. Where it is now, or whether it is still there, doesn't matter."""
    return QuibMove.objects.filter(
        kind=QuibMove.KIND_MAKE, keeper__user=user, quib__garden__network_mode=house.network_mode, action__status=ChainAction.STATUS_CONFIRMED,
    ).exists()


def _quib_first(house):
    garden = next((one for one in (house.garden, *Garden.objects.filter(network_mode=house.network_mode)) if one and one.status == Garden.STATUS_OPEN), None)
    text = 'Make your first quib before you spin. It counts as soon as the payment for it is confirmed. '
    if garden is None:
        return {'text': text + 'There is no open Quibloom game for that right now.', 'url': '', 'label': ''}
    return {'text': text + 'One quib is enough for all days.', 'url': reverse('quibloom', args=[garden.pk]), 'label': f'Go to {garden.title}'}


def why_not_you(house, user, back=''):
    """What this player has to do first, as {'text', 'url', 'label'}, or None. back: the page to come back to."""
    if not user.is_authenticated:
        return {'text': 'Sign in to spin the wheel.', 'url': f'{settings.LOGIN_URL}?{urlencode({"next": back})}', 'label': 'Sign in'}
    if guests.guest_of(user):
        return {'text': 'The daily wheel is for accounts of this site. You play here as a guest from another one.', 'url': '', 'label': ''}
    try:
        check_break(user)
    except SpendingLimitReached as exc:
        # Someone who wanted to stay away should not be drawn back in by a prize.
        return {'text': str(exc), 'url': '', 'label': ''}
    problem = deposits.why_not(house, user)
    if problem:
        return {'text': problem, 'url': reverse('recieve_funds'), 'label': 'Show my address'}
    if not has_made_quib(house, user):
        return _quib_first(house)
    if user.date_joined > timezone.now() - NEW_FOR:
        return {'text': f'Your account is new. You can spin once it is {NEW_FOR.days} day old, from {format_time(user.date_joined + NEW_FOR + timedelta(minutes=1))}. '
                        'That keeps one person from spinning with many accounts.', 'url': '', 'label': ''}
    return None


def spin_today(house, user):
    """What this player already got today, or None."""
    if not user.is_authenticated:
        return None
    return DailySpin.objects.filter(seat__house=house, seat__user=user, day=today()).select_related('book').first()


# ---------- Spinning ----------

def spin(house, user, word, seen):
    """Spin the wheel once for today. seen: the fingerprint of the wheel on the player's page. Returns the DailySpin."""
    # Before anything is locked, because this can ask the node.
    obstacle = why_not_you(house, user)
    if obstacle:
        raise play.LuckyError(obstacle['text'])
    with transaction.atomic():
        house, day = play.lock(house), today()
        wheel = DailyWheel.objects.filter(house=house).first()
        if wheel is None:
            raise play.LuckyError('There is no daily wheel here.')
        seat = play.fresh(play.seat_of(house, user))
        if seat.daily_spins.filter(day=day).exists():
            raise play.LuckyError('You had your spin for today. The next one is after 00:00 UTC.')
        closed, places = why_closed(house, wheel, day, user), shown(wheel, user)
        if closed:
            raise play.LuckyError(closed)
        if seen != fingerprint(places):
            raise play.LuckyError('The prizes or odds of the wheel have just changed. Look at them again before you spin. You still have your spin.')
        book = play._book_for(seat, word)
        book.save(update_fields=['word'])
        stopped = wheel_place(book.secret, book.word, day, [one['weight'] for one in places])
        won = places[stopped]
        _give(house, wheel, seat, won, {
            'day': day, 'commitment': book.commitment, 'place': stopped,
            'wheel': [[one['coin'], plain(coins(one['sats'])), one['weight']] if not is_quib(one) else [quib_name(one['level']), '1', one['weight']] for one in places],
        })
        one = DailySpin.objects.create(
            wheel=wheel, seat=seat, book=book, day=day, places=places, place=stopped, coin=won['coin'], coin_name=won['coin_name'],
            amount_sats=won['sats'],
        )
        if is_quib(won):
            QuibClaim.objects.create(user=user, house=house, garden=garden_of(wheel), level=won['level'], spin=one, expires_at=timezone.now() + timedelta(days=CLAIM_DAYS))
        return one


def _give(house, wheel, seat, won, data):
    """Move a prize to a locked seat. The proof of the next payment tells of it, with all that it takes to check the spin."""
    if not won['coin']:
        return
    if won['coin'] == house.coin:
        house.bank_sats -= won['sats']
        play.save(house, 'bank_sats')
        play.add_entry(seat, Entry.KIND_WHEEL, won['sats'], **data)
        return
    pool = wheel.pools.get(coin=won['coin'])
    pool.pool_sats -= won['sats']
    play.save(pool, 'pool_sats')
    play.add_won(seat, Entry.KIND_WHEEL, play.purse_of(seat, pool.coin, pool.coin_name, pool.units), won['sats'], **data)
    if pool.is_single:
        # There is no second one, so from now on the wheel is without it.
        wheel.places = [one for one in wheel.places if one['id'] != won['id']]
        play.save(wheel, 'places')


def is_right(one):
    """Whether a spin came out as its secret and word decide. None while the secret is not shown yet."""
    book = one.book
    if book.revealed_at is None:
        return None
    if commitment(book.secret) != book.commitment:
        return False
    stopped = wheel_place(book.secret, book.word, one.day, [place['weight'] for place in one.places])
    won = one.places[stopped]
    return (stopped, won['coin'], won['sats']) == (one.place, one.coin, one.amount_sats)


# ---------- For admins: what is on it ----------

def _locked(house):
    """The casino and its wheel as they are now. Call inside a transaction."""
    house = play.lock(house)
    return house, DailyWheel.objects.get(house=house)


def _read_weight(value):
    text = str(value or '').strip()
    if not text.isdecimal() or not 1 <= int(text[:12]) <= MOST_WEIGHT:
        raise PracticeError(f'How likely: use a whole number from 1 to {MOST_WEIGHT:,}.')
    return int(text)


def _check_room(wheel):
    if len(wheel.places) >= MOST_PLACES:
        raise PracticeError(f'A wheel has at most {MOST_PLACES} places. Take one off first.')


def _check_chips(house, wheel, sats):
    if sats % _step(house):
        raise PracticeError(f'{house.coin_name} has at most {house.units} decimal places.' if house.units else f'{house.coin_name} only comes in whole numbers.')
    if sats > wheel.chips_a_day_sats:
        raise PracticeError(f'The wheel gives away at most {plain(coins(wheel.chips_a_day_sats))} {house.coin_name} a day. Choose a smaller prize or raise that limit first.')


def _read_coin(value):
    """A coin or a one-of-a-kind asset from Evrmore, as (name, units, whether there is only one)."""
    coin = normalize_asset_name(value)
    if not coin:
        raise PracticeError('Choose what can be won.')
    if coin == EVR:
        raise PracticeError('The wheel gives away chips, coins and collectibles that were made on Evrmore, never EVR.')
    if coin[0] in '$#' or any(mark in coin for mark in '!~'):
        raise PracticeError('This kind of asset can\'t be a prize. Use an ordinary coin or a collectible.')
    data = coin_data(coin)
    units = int(data.get('units') or 0)
    is_single = '#' in coin or (units == 0 and data.get('amount') == 1 and not data.get('reissuable'))
    return coin, units, is_single


def add_without_coin(house, weight, level=None):
    """A place where a quib of a level is won, or nothing at all."""
    weight = _read_weight(weight)
    if level is not None and level not in range(len(RARITIES)):
        raise PracticeError('Choose one of the levels of quibs.')
    with transaction.atomic():
        house, wheel = _locked(house)
        _check_room(wheel)
        wheel.places = [*wheel.places, _place(wheel.places, '', '', 0, weight) if level is None else _quib_place(wheel.places, level, weight)]
        play.save(wheel, 'places')


@on_its_network
def add_prize(user, house, coin, amount, weight, pool_amount=None):
    """Put a prize on the wheel. Coins other than the chips come out of the user's wallet, unless the wheel has enough of them.

    Returns the ChainAction, or None when nothing had to be sent.
    """
    bank._require_ready(house)
    weight, wheel = _read_weight(weight), wheel_of(house)
    _check_room(wheel)
    if (coin or house.coin) == house.coin:
        sats = to_sats(parse_amount(amount, house.coin, 'The prize'))
        with transaction.atomic():
            house, wheel = _locked(house)
            _check_room(wheel)
            _check_chips(house, wheel, sats)
            wheel.places = [*wheel.places, _place(wheel.places, house.coin, house.coin_name, sats, weight)]
            play.save(wheel, 'places')
        return None
    coin, units, is_single = _read_coin(coin)
    prize = parse_amount(1 if is_single else amount, coin, 'The prize')
    pool = wheel.pools.filter(coin=coin).first()
    has_some = pool is not None and (pool.pool_sats or in_transit(pool))
    if is_single and has_some:
        raise PracticeError(f'There is only one {coin}, and it is on the wheel already or on its way.')
    if has_some and pool_amount in (None, ''):
        with transaction.atomic():
            _house, wheel = _locked(house)
            _check_room(wheel)
            _add_other(wheel, wheel.pools.get(pk=pool.pk), to_sats(prize), weight)
        return None
    added = prize if is_single else parse_amount(pool_amount or 0, coin, 'What you put in')
    if not has_some and added < prize:
        raise PracticeError('Put in at least as much as one prize.')

    def record(action):
        _house, wheel = _locked(house)
        _check_room(wheel)
        pool = _pool_for(wheel, user, coin, units, is_single)
        _add_other(wheel, pool, to_sats(prize), weight)
        _record_fill(house, pool, added, action)
    return _send(user, house, coin, added, record)


def _add_other(wheel, pool, sats, weight):
    among = SINGLE_SPRITES if pool.is_single else COIN_SPRITES
    wheel.places = [*wheel.places, _place(
        wheel.places, pool.coin, pool.coin_name, sats, weight, _sprite(wheel.places, pool.coin, among), pool.is_single, waits=pool.pool_sats < sats,
    )]
    play.save(wheel, 'places')


def _pool_for(wheel, user, coin, units, is_single):
    """The pool that a user can fill. What is left goes back to one wallet, so it only has one owner at a time."""
    pool = wheel.pools.filter(coin=coin).first()
    if pool is None:
        return DailyPool.objects.create(wheel=wheel, coin=coin, coin_name=coin_title(coin), units=units, is_single=is_single, owner=user)
    if pool.owner_id != user.pk:
        if pool.pool_sats or in_transit(pool):
            raise PracticeError('What is left of this coin goes back to the admin who put it in, so only they can add more.')
        pool.owner = user
        play.save(pool, 'owner')
    return pool


def in_transit(pool):
    """Whether something is on its way in."""
    return pool.transfers.filter(kind=Transfer.KIND_FILL, settled_at=None).exclude(action__status=ChainAction.STATUS_FAILED).exists()


def _record_fill(house, pool, amount, action):
    Transfer.objects.create(house=house, daily_pool=pool, kind=Transfer.KIND_FILL, coin=pool.coin, amount=amount, action=action)


def _send(user, house, coin, amount, record):
    player = bank._payer(user, coin, amount)
    build = AtomicTransaction(player)
    build.move(player, house.pot.address, coin, amount)
    return perform(user, 'lucky_daily_fill', f'Put {plain(amount)} {coin} on the daily wheel of {house.title}', build, record=record)


@on_its_network
def fill(user, house, pool, amount):
    """Add more of a coin that is on the wheel already. Returns the ChainAction."""
    bank._require_ready(house)
    if pool.is_single:
        raise PracticeError('There is only one of this. Put it on the wheel as a new prize when you have it again.')
    amount = parse_amount(amount, pool.coin)

    def record(action):
        _house, wheel = _locked(house)
        if not prizes(wheel.places, pool.coin):
            raise PracticeError(f'{pool.coin_name} is not on the wheel any more.')
        _record_fill(house, _pool_for(wheel, user, pool.coin, pool.units, False), amount, action)
    return _send(user, house, pool.coin, amount, record)


@undo_for('lucky_daily_fill')
def _undo_fill(action):
    """A prize that waited for these coins never gets them, so it goes too."""
    transfer = Transfer.objects.select_related('house', 'daily_pool').get(action=action)
    _house, wheel = _locked(transfer.house)
    pool = transfer.daily_pool
    if not in_transit(pool):
        wheel.places = [one for one in wheel.places if one['coin'] != pool.coin or not one['waits']]
        play.save(wheel, 'places')


def add(pool_id, sats):
    """Coins that arrived for the wheel, or came back. The casino has to be locked. Prizes that waited for them can be won from now on."""
    pool = DailyPool.objects.select_related('wheel').get(pk=pool_id)
    pool.pool_sats += sats
    play.save(pool, 'pool_sats')
    wheel = pool.wheel
    wheel.places = [
        {**one, 'waits': False} if one['coin'] == pool.coin and one['sats'] <= pool.pool_sats else one for one in wheel.places
    ]
    play.save(wheel, 'places')


def _find(wheel, place_id):
    found = next((one for one in wheel.places if one['id'] == place_id), None)
    if found is None:
        raise PracticeError('This prize is not on the wheel any more.')
    return found


@on_its_network
def change_prize(house, place_id, amount, weight):
    """Another amount or chance for a place, for spins from now on. Spins keep the places as they were."""
    weight = _read_weight(weight)
    place = _find(wheel_of(house), place_id)
    fixed = not place['coin'] or place['is_single']
    sats = place['sats'] if fixed else to_sats(parse_amount(amount, place['coin'], 'The prize'))
    with transaction.atomic():
        house, wheel = _locked(house)
        place = _find(wheel, place_id)
        if place['coin'] == house.coin:
            _check_chips(house, wheel, sats)
        elif not fixed and sats != place['sats'] and sats > wheel.pools.get(coin=place['coin']).pool_sats:
            raise PracticeError(f'The wheel doesn\'t have that much {place["coin_name"]}. Add more first.')
        wheel.places = [{**one, 'sats': sats, 'weight': weight} if one['id'] == place_id else one for one in wheel.places]
        play.save(wheel, 'places')


def remove_prize(house, place_id):
    """Take a place off the wheel. Send back what is then left of its coin with return_rest(). Returns the pool of that coin, or None."""
    with transaction.atomic():
        _house, wheel = _locked(house)
        place = _find(wheel, place_id)
        wheel.places = [one for one in wheel.places if one['id'] != place_id]
        play.save(wheel, 'places')
        return wheel.pools.filter(coin=place['coin']).first() if place['coin'] else None


def set_limits(house, chips_a_day, spins_a_day, quibs_a_day, garden=None):
    """The most chips, spins and quibs in a day. garden: the Quibloom game for the quibs, where the casino has no open one."""
    text = str(spins_a_day or '').strip()
    if not text.isdecimal() or not 1 <= int(text[:12]) <= MOST_SPINS:
        raise PracticeError(f'Spins a day: use a whole number from 1 to {MOST_SPINS:,}.')
    quib_text = str(quibs_a_day or '0').strip()
    if not quib_text.isdecimal() or int(quib_text[:12]) > MOST_QUIBS:
        raise PracticeError(f'Quibs a day: use a whole number from 0 to {MOST_QUIBS:,}.')
    if garden and (garden.network_mode != house.network_mode or garden.status != Garden.STATUS_OPEN):
        raise PracticeError('Choose a Quibloom game that is open.')
    sats = 0 if str(chips_a_day or '').strip() in ('', '0') else to_sats(parse_amount(chips_a_day, house.coin, 'Chips a day'))
    with transaction.atomic():
        house, wheel = _locked(house)
        most = house.bank_sats * MOST_PART.numerator // MOST_PART.denominator
        if sats > most:
            raise PracticeError(f'The wheel can give away at most 1% of the bank a day, which is {plain(coins(most // _step(house) * _step(house)))} {house.coin_name}.')
        if sats < max((one['sats'] for one in prizes(wheel.places, house.coin)), default=0):
            raise PracticeError('Chips a day can\'t be less than the biggest prize in chips. Change that prize first.')
        wheel.chips_a_day_sats, wheel.spins_a_day, wheel.quibs_a_day, wheel.garden = sats, int(text), int(quib_text), garden
        play.save(wheel, 'chips_a_day_sats', 'spins_a_day', 'quibs_a_day', 'garden')


def set_open(house, is_open):
    with transaction.atomic():
        house, wheel = _locked(house)
        places = shown(wheel)
        if is_open and (len(places) < LEAST_PLACES or not prizes(places)):
            raise PracticeError(f'A wheel needs at least {LEAST_PLACES} places and one prize that has arrived.')
        wheel.is_open = bool(is_open)
        play.save(wheel, 'is_open')


# ---------- What is left ----------

def _is_unused(pool):
    return bool(pool.pool_sats) and not prizes(pool.wheel.places, pool.coin)


@on_its_network
def return_rest(house, pool):
    """Send back a coin that is not on the wheel any more, to the wallet that it came from, which pays the network fee.

    Returns the ChainAction, or None when there is nothing to send or more is still on its way in.
    """
    pool = DailyPool.objects.select_related('wheel', 'owner').get(pk=pool.pk)
    if not _is_unused(pool) or in_transit(pool):
        return None
    amount, player = coins(pool.pool_sats), bank._payer(pool.owner)
    build = AtomicTransaction(player)
    build.move(bank._pot(house), player.change, pool.coin, amount)

    def record(action):
        play.lock(house)
        now = DailyPool.objects.select_related('wheel').get(pk=pool.pk)
        if not _is_unused(now) or now.pool_sats != to_sats(amount) or now.owner_id != pool.owner_id:
            raise PracticeError('The wheel changed in the meantime. Try again.')
        now.pool_sats = 0
        play.save(now, 'pool_sats')
        Transfer.objects.create(house=house, daily_pool=now, kind=Transfer.KIND_EMPTY, coin=now.coin, amount=amount, action=action)
    return bank._twice(lambda: perform(
        pool.owner, 'lucky_daily_back', f'Got back {plain(amount)} {pool.coin} from the daily wheel of {house.title}', build, record=record,
    ))


@undo_for('lucky_daily_back')
def _undo_return(action):
    transfer = Transfer.objects.select_related('house').get(action=action)
    play.lock(transfer.house)
    add(transfer.daily_pool_id, to_sats(transfer.amount))


def run():
    """For the regular job, after bank.settle(): take back quibs that nobody collected in time, and send back
    what is not on a wheel any more. Yields each pool with the problem, or ''.

    Nothing else is needed: whether a wheel is open is worked out each time that somebody looks.
    """
    tidy_claims()
    for pool in DailyPool.objects.filter(wheel__house__in=House.objects.here(), pool_sats__gt=0).select_related('wheel__house__pot', 'owner'):
        if not _is_unused(pool):
            continue
        try:
            return_rest(pool.wheel.house, pool)
            yield pool, ''
        except PracticeError as exc:
            yield pool, str(exc)


# ---------- What it costs ----------

def costs(house, wheel):
    """What the wheel gives away in chips, for its admins: on average with every spin, and in a day."""
    places = shown(wheel)
    average = sum((share * one['sats'] for one, share, _words in odds(places) if one['coin'] == house.coin), Fraction(0)) if places else Fraction(0)
    return {'average': _round(average), 'day': _round(min(average * wheel.spins_a_day, wheel.chips_a_day_sats))}


def _round(sats):
    return coins(int(sats)).quantize(Decimal('0.01'))
