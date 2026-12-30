"""The daily wheel: one spin a day for every player, at no cost, with real prizes.

Chips come from the bank when they are won, up to a limit a day and never out of what others are playing for. Other coins
and one-of-a-kind assets come from a pool for each, which an admin filled from their own wallet. EVR and bitcoin are never
on it. While the wheel can't pay every prize that it shows, nobody can spin it, so its odds are always true.

A spin uses the open book of a seat, with a draw of its own (proof.wheel_place). The places are kept with it as they were,
so that anyone can check it once the secret of the book is shown.

One person with many accounts is what costs money here. So an account has to be a week old, with a confirmed email address,
and there is an end to the spins and the chips of a day. The site never looks at where players come from.
"""
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone as utc
from decimal import Decimal
from fractions import Fraction

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode

from Casino.limits import SpendingLimitReached, check_break, format_time, is_adult
from Practice.actions import perform, undo_for
from Practice.chain import EVR, AtomicTransaction, PracticeError, coin_data, parse_amount, to_sats
from Practice.models import ChainAction
from Quibloom.coin import coin_title
from User.models import EmailVerification
from Wallet.asset_names import normalize_asset_name

from . import bank, play
from .games.fair import commitment
from .models import DailyPool, DailySpin, DailyWheel, Entry, House, Transfer
from .network import on_its_network
from .proof import coins, plain, wheel_place

DAY = 24 * 60 * 60
NEW_FOR = timedelta(days=7)
LEAST_PLACES, MOST_PLACES, MOST_WEIGHT = 2, 12, 1_000_000
MOST_SPINS = 100_000
# Of the bank: the chips a day of a new wheel, and the most that an admin can choose.
USUAL_PART, MOST_PART = Fraction(1, 10_000), Fraction(1, 100)
# What a new wheel starts with, in smallest bets, and how likely each is out of 100. The rest is nothing.
STARTER = ((5, 30), (10, 20), (20, 10), (50, 4), (100, 1))
# Backends that print or keep emails instead of sending them.
NOT_SENDING = ('console', 'dummy', 'filebased')
NOTHING_SPRITE, SINGLE_SPRITES = 'leaf', ('crown', 'queen', 'king', 'wizard', 'joker', 'pirate')
CHIP_SPRITES = ('chip', 'coin', 'lantern', 'golden_light', 'seven', 'bar')
COIN_SPRITES = ('gem', 'star', 'clover', 'moon_drop', 'sun_drop', 'light', 'egg')


# ---------- Days ----------

def today():
    """Days since 1970, UTC. The same for everyone."""
    return int(timezone.now().timestamp()) // DAY


def start_of(day):
    return datetime.fromtimestamp(day * DAY, utc.utc)


# ---------- What is on a wheel ----------

def wheel_of(house):
    """The wheel of a casino for its admins, closed and with a few prizes to begin with."""
    wheel = DailyWheel.objects.filter(house=house).first()
    if wheel:
        return wheel
    step = _step(house)
    chips_a_day = house.bank_sats * USUAL_PART.numerator // USUAL_PART.denominator // step * step
    places, nothing = [], 100
    for times, weight in STARTER:
        sats = int(house.rules['min_bet'] * times * play.SATS)
        if sats <= chips_a_day:
            places.append(_place(places, house.coin, house.coin_name, sats, weight))
            nothing -= weight
    if places:
        places.append(_place(places, '', '', 0, nothing))
    return DailyWheel.objects.get_or_create(house=house, defaults={'chips_a_day_sats': chips_a_day, 'places': places})[0]


def _step(house):
    return 10 ** (8 - house.units)


def _place(places, coin, coin_name, sats, weight, sprite='', is_single=False, waits=False):
    return {
        'id': max((one['id'] for one in places), default=0) + 1, 'coin': coin, 'coin_name': coin_name, 'sats': sats, 'weight': weight,
        'sprite': sprite or _sprite(places, coin, CHIP_SPRITES), 'is_single': is_single, 'waits': waits,
    }


def _sprite(places, coin, among):
    """A picture that no other place has, where there is one left."""
    used = [one['sprite'] for one in places]
    return min(among, key=used.count) if coin else NOTHING_SPRITE


def shown(wheel):
    """The places that players see: all but those whose coins are still on their way."""
    return [one for one in wheel.places if not one['waits']]


def prizes(places, coin=None):
    """The places where something is won, or only those with one coin."""
    return [one for one in places if one['coin'] and coin in (None, one['coin'])]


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
    if not one['coin']:
        return 'Nothing'
    if one['is_single']:
        return one['coin']
    return f'{coins(one["sats"] if sats is None else sats).normalize():,f} {one["coin_name"]}'


def fingerprint(places):
    """Changes whenever the odds do. A player only ever spins the wheel that they saw."""
    text = json.dumps([[one['id'], one['coin'], one['sats'], one['weight']] for one in places])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# ---------- Whether it can be spun ----------

def spins_on(wheel, day):
    return wheel.spins.filter(day=day)


def chips_left(house, wheel, day):
    """The chips of today's limit that nobody won yet."""
    return wheel.chips_a_day_sats - (spins_on(wheel, day).filter(coin=house.coin).aggregate(sum=Sum('amount_sats'))['sum'] or 0)


def why_closed(house, wheel, day):
    """Why nobody can spin the wheel now, as a sentence, or ''."""
    if house.status != House.STATUS_OPEN:
        return 'The casino is closed right now, and so is the daily wheel.'
    if not wheel.is_open:
        return 'The daily wheel is closed right now.'
    places = shown(wheel)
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
        if one['coin'] != house.coin and one['sats'] > pools.get(one['coin'], 0):
            return f'The wheel ran low on {one["coin_name"]}, so it is closed until it is refilled.'
    return ''


def sends_email():
    """Whether this site can really send the link that confirms an address."""
    return not any(f'.{name}.' in settings.EMAIL_BACKEND for name in NOT_SENDING)


def why_not_you(user, back=''):
    """What this player has to do first, as {'text', 'url', 'label'}, or None. back: the page to come back to."""
    if not user.is_authenticated:
        return {'text': 'Sign in to spin the wheel.', 'url': f'{settings.LOGIN_URL}?{urlencode({"next": back})}', 'label': 'Sign in'}
    if not is_adult(user):
        return {'text': 'The casino is only for adults. Confirm first that you are 18 or older.',
                'url': f'{reverse("arcade_age")}?{urlencode({"next": back})}', 'label': 'Answer the question'}
    try:
        check_break(user)
    except SpendingLimitReached as exc:
        # Someone who wanted to stay away should not be drawn back in by a prize.
        return {'text': str(exc), 'url': '', 'label': ''}
    if not EmailVerification.objects.filter(user=user, is_verified=True).exists():
        return {
            'text': 'Confirm your email address first. That keeps one person from spinning with many accounts. ' + (
                'You can have the link sent again in your settings.' if sends_email()
                else 'This site can\'t send emails yet, so please ask its admin.'),
            'url': reverse('settings'), 'label': 'Go to settings',
        }
    if user.date_joined > timezone.now() - NEW_FOR:
        return {'text': f'Your account is new. You can spin once it is {NEW_FOR.days} days old, from {format_time(user.date_joined + NEW_FOR + timedelta(minutes=1))}. '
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
    with transaction.atomic():
        house, day = play.lock(house), today()
        wheel = DailyWheel.objects.filter(house=house).first()
        if wheel is None:
            raise play.LuckyError('There is no daily wheel here.')
        obstacle = why_not_you(user)
        if obstacle:
            raise play.LuckyError(obstacle['text'])
        seat = play.fresh(play.seat_of(house, user))
        if seat.daily_spins.filter(day=day).exists():
            raise play.LuckyError('You had your spin for today. The next one is after 00:00 UTC.')
        closed, places = why_closed(house, wheel, day), shown(wheel)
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
            'wheel': [[one['coin'], plain(coins(one['sats'])), one['weight']] for one in places],
        })
        return DailySpin.objects.create(
            wheel=wheel, seat=seat, book=book, day=day, places=places, place=stopped, coin=won['coin'], coin_name=won['coin_name'],
            amount_sats=won['sats'],
        )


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


def add_nothing(house, weight):
    """A place where nothing is won."""
    weight = _read_weight(weight)
    with transaction.atomic():
        house, wheel = _locked(house)
        _check_room(wheel)
        wheel.places = [*wheel.places, _place(wheel.places, '', '', 0, weight)]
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


def set_limits(house, chips_a_day, spins_a_day):
    """The most chips and the most spins in a day."""
    text = str(spins_a_day or '').strip()
    if not text.isdecimal() or not 1 <= int(text[:12]) <= MOST_SPINS:
        raise PracticeError(f'Spins a day: use a whole number from 1 to {MOST_SPINS:,}.')
    sats = 0 if str(chips_a_day or '').strip() in ('', '0') else to_sats(parse_amount(chips_a_day, house.coin, 'Chips a day'))
    with transaction.atomic():
        house, wheel = _locked(house)
        most = house.bank_sats * MOST_PART.numerator // MOST_PART.denominator
        if sats > most:
            raise PracticeError(f'The wheel can give away at most 1% of the bank a day, which is {plain(coins(most // _step(house) * _step(house)))} {house.coin_name}.')
        if sats < max((one['sats'] for one in prizes(wheel.places, house.coin)), default=0):
            raise PracticeError('Chips a day can\'t be less than the biggest prize in chips. Change that prize first.')
        wheel.chips_a_day_sats, wheel.spins_a_day = sats, int(text)
        play.save(wheel, 'chips_a_day_sats', 'spins_a_day')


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
    """For the regular job, after bank.settle(): send back what is not on a wheel any more. Yields each pool with the problem, or ''.

    Nothing else is needed: whether a wheel is open is worked out each time that somebody looks.
    """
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
