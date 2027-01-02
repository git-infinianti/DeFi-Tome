"""The daycare: grown quibs raise eggs and baby quibs of any player, for upkeep that goes to their owners.

A player brings an egg or a baby from their wallet at the wharf, like any quib (wharf.py), in a town with daycare_places. An egg hatches
when it arrives. It needs twice the time that it had left to grow up in the Quibloom game that it comes from, and a day: 2x + 1 days for
a baby that takes x days there. A quibling can't work, be security or be rented out until it is grown, and it takes a place in the cabin.

Any player can give a grown quib of their own the job of caretaker. It looks after up to daycare_places quiblings at once, of anybody.
Where quiblings are paid for and wait, and no caretaker of a player has room, the town has caretakers of its own (civic.py): quibs
that the system owns, as few as it takes. Players come first: a town caretaker hands its quiblings to a caretaker of a player as soon
as one has room, and leaves when it has nobody to look after. A town caretaker is never skilled, so it costs the unskilled price, and
what it earns goes to the chest of the town.

Its upkeep costs a little more in all than raising it in the Quibloom game that it comes from: what that game asks in upkeep a day, in
EVR, for the days that it had left to grow there, and daycare_markup percent, spread over its longer time here. It is paid ahead, in EVR that the player brought into the town, for as many days as they like, and lies with 'nursery:ID'. From
there it goes to the owner of the caretaker, for each second of care: that is the player whose quib does the work. A quibling only grows
while a caretaker looks after it, so a day without one is no day of care, and costs nothing. When what was paid ahead runs out, it goes
back to its owner's cabin, still a baby, and keeps the care that it had: nothing is lost, and it goes on once they pay again. Its owner
can also take it back from the daycare, or out of the town, at any time. What was paid ahead and not used goes back to them.

Caretakers get better: each quibling that one raises to maturity in this town makes it more skilled, until it has raised daycare_skilled.
A fully skilled caretaker costs daycare_skill_fee percent more a day, and the quibs that it raises are daycare_skill_power percent
stronger as long as they live in this town. The time that a quibling takes stays the same. The price of a quibling is fixed while one
caretaker looks after it.

How it grows up: like a baby in Quibloom after good care, into the form of the same path as its caretaker: a sun-fed caretaker raises
sun-fed quibs, a moon-fed one moon-fed quibs, and one that grew up with little care raises quibs like that. Once it is grown, it is a
resident of this town like any quib, ready to work, and in a town where players start with a grown quib, its owner has started.
When it leaves for a wallet, it carries a new record of its stats from Quibloom (wharf.py).
"""
from decimal import Decimal
from fractions import Fraction
from statistics import median

from Quibloom.care import BABY, BABY_FORMS, EGG, EVOLVED, GROWS_INTO, path_of

from . import hire, residents, civic
from .clock import DAY, HOUR, MINUTE
from .models import COIN, EVR, GOODS, Quibling, Resident
from .options import COIN as COIN_AMOUNT, EVR as EVR_AMOUNT, PERCENT, WHOLE, Option
from .turn import SATS, TownError, plain, read_number

GROUP = 'Daycare'
OPTIONS = (
    Option('daycare_places', GROUP, 'Quiblings that one caretaker looks after at once', WHOLE, 3, 0, 12, missing=0,
           help='Players bring eggs and baby quibs to be raised by grown quibs of any player. A quibling takes twice the time that it had left '
                'to grow in Quibloom, and a day. 0: this town has no daycare.'),
    Option('daycare_markup', GROUP, 'Daycare upkeep in all, above what raising the quib in its game costs', PERCENT, 10, 0, 1000, missing=10,
           help='What its game asks a day for upkeep in EVR, for the days that it had left to grow there. Spread over its days in the daycare, '
                'paid ahead by its owner with EVR that they brought into the town, and paid to the owner of its caretaker for each second of care.'),
    Option('daycare_evr', GROUP, 'Least daycare upkeep of one quibling a day', EVR_AMOUNT, Decimal('0.01'), Decimal(0), Decimal(1_000_000), missing=Decimal(0),
           help='For quiblings from games that ask little or no upkeep.'),
    Option('daycare_coin_service', GROUP, 'Base local coin service fee for paying daycare upkeep ahead', COIN_AMOUNT,
           Decimal('0.1'), Decimal(0), Decimal(1_000_000), missing=Decimal(0),
           help='One non-refundable fee per payment, adjusted by the local conservative goods price index from opening. Original EVR upkeep and its refunds stay the same.'),
    Option('daycare_skilled', GROUP, 'Quiblings that a caretaker raises to be fully skilled', WHOLE, 10, 1, 1000, missing=10),
    Option('daycare_skill_fee', GROUP, 'More upkeep a day for a fully skilled caretaker', PERCENT, 50, 0, 100, missing=0,
           help='Less skilled caretakers get a part of it. The time that a quibling takes stays the same.'),
    Option('daycare_skill_power', GROUP, 'Stronger quibs from a fully skilled caretaker', PERCENT, 5, 0, 25, missing=0,
           help='As long as they live in this town.'),
)

MOST_DAYS = 60
# What a quib is best at (residents.TALENTS) by its path: sun food, moon food, little care.
PATHS = ('sun', 'moon', 'thin')
# What a record of its stats says of its care: as after good care, a little better with a skilled caretaker, or little care.
CARE, SKILLED_CARE, THIN_CARE = 60, 30, 30
# Players who have not started yet (hire.py) can do these, so that their first quib can grow up here.
BEFORE_START = ('daycare_pay', 'daycare_home')


def is_open(rules):
    return rules['daycare_places'] > 0


# ---------- What the wharf asks ----------

def is_young(quib):
    """An egg, or a baby that is still growing. For a quib in a wallet, whose pet is as it was when it was taken out."""
    stage = quib.pet.get('stage')
    return stage == EGG or stage == BABY and quib.pet.get('form') in BABY_FORMS


def young_facts(quib):
    """What the town has to know of an egg or a baby when it comes. Only the site of the quib knows its game, so the sites that guard
    the town take it from the record, like its strength."""
    is_egg = quib.pet.get('stage') == EGG
    baby = quib.traits.get('kind') if is_egg else quib.pet.get('form')
    rules = quib.garden.rules
    grows = int(rules['grow_hours']) * HOUR
    age = 0 if is_egg else min(grows, int(float(quib.pet.get('age_seconds') or 0)))
    # What a day of upkeep costs there, in EVR.
    upkeep = int(rules['upkeep_day'] * SATS) if rules.get('upkeep_day') else 0
    return {'baby': baby if baby in BABY_FORMS else 'minquib', 'grows': grows, 'age': age, 'upkeep': upkeep}


def needs_of(grows, age):
    """Seconds of care that a baby needs here: 2x + 1 days, where x is what it had left to grow in Quibloom."""
    return 2 * max(0, grows - age) + DAY


def base_of(rules, upkeep, grows, age):
    """Satoshis of EVR a day with an unskilled caretaker. In all, daycare_markup percent more than its game asks in upkeep for the days that
    it had left to grow there: the daycare takes longer, and the owner pays for not having to look after it."""
    needs = needs_of(grows, age)
    in_all = upkeep * max(0, grows - age) * (100 + rules['daycare_markup'])
    return max(int(rules['daycare_evr'] * SATS), -(-in_all // (100 * needs)))


def arriving(turn, resident, facts):
    """wharf.py: an egg or a baby is on its way. It waits in its owner's cabin until its upkeep is paid."""
    grows, age, upkeep = _whole(facts['grows']), _whole(facts['age']), _whole(facts['upkeep'])
    Quibling.objects.create(
        land=turn.land, resident=resident, baby=facts['baby'] if facts['baby'] in BABY_FORMS else 'minquib', grows=grows, age=age,
        needs=needs_of(grows, age), base=base_of(turn.rules, upkeep, grows, age),
    )


def _whole(value):
    if type(value) is not int or value < 0:
        raise ValueError(value)
    return value


def leaving(turn, resident):
    """wharf.py: a quibling leaves town, grown or not. What was paid ahead goes back to its owner. Its care here is lost."""
    quibling = _of(resident)
    if quibling is None or quibling.status in (Quibling.GROWN, Quibling.LEFT):
        return
    _to_owner(turn, quibling, 'daycare_left')


def gone(resident_id):
    """wharf.py: it is in a wallet now, or never came."""
    Quibling.objects.filter(resident=resident_id).exclude(status=Quibling.GROWN).update(status=Quibling.LEFT, caretaker=None, due=None)


def end_early(turn, resident):
    """lodge.py, when a quib goes on sale: a caretaker stops, and its quiblings go to another one."""
    if resident.job == Resident.NURSE:
        _stop(turn, resident)


def check_young(resident):
    if resident.young:
        raise TownError('This quib is still a quibling. It can work once it is grown in the daycare.')


# ---------- Care and upkeep ----------

def _of(resident):
    return Quibling.objects.filter(resident=resident).select_related('resident__settler', 'caretaker__settler').first()


def skill(rules, caretaker):
    """How skilled a caretaker is, from 0 to 1. A town caretaker is never skilled."""
    if caretaker.is_civic:
        return Fraction(0)
    return Fraction(min(caretaker.raised, rules['daycare_skilled']), rules['daycare_skilled'])


def price(rules, quibling, caretaker=None):
    """Satoshis of EVR a day for a quibling with this caretaker, or with an unskilled one."""
    extra = 0 if caretaker is None else quibling.base * rules['daycare_skill_fee'] * skill(rules, caretaker) / 100
    return quibling.base + int(extra)


def extra(rules, caretaker):
    """Percent more a day with this caretaker."""
    return int(rules['daycare_skill_fee'] * skill(rules, caretaker))


def _affords(quibling, ahead, price_a_day=None):
    """The most seconds of care that what is paid ahead pays for, beyond those paid with this caretaker already, or None for no end."""
    price_a_day = quibling.price if price_a_day is None else price_a_day
    if not price_a_day:
        return None
    return ((quibling.paid + ahead + 1) * DAY - 1) // price_a_day


def _reach(turn, quibling, at):
    """(care, upkeep owed to the caretaker since it began) at a time, for a quibling that is cared for now. Changes nothing."""
    most = quibling.needs
    paid_for = _affords(quibling, turn.balance(quibling.owner, EVR))
    if paid_for is not None:
        most = min(most, quibling.began_at + paid_for)
    cared = max(quibling.cared, min(most, quibling.cared + max(0, at - quibling.since)))
    return cared, quibling.price * (cared - quibling.began_at) // DAY


def _settle(turn, quibling, at):
    """Bring the care and the upkeep of a quibling up to a time. The upkeep goes to the owner of its caretaker: for a town caretaker,
    back to the town, into its chest."""
    if quibling.status != Quibling.CARED or at <= quibling.since:
        return
    cared, owed = _reach(turn, quibling, at)
    quibling.cared, quibling.since = cared, at
    if owed > quibling.paid:
        caretaker = quibling.caretaker
        to_town = caretaker.is_civic
        turn.move(quibling.owner, civic.CHEST if to_town else caretaker.settler.owner, EVR, owed - quibling.paid)
        turn.note('daycare_upkeep', settler=None if to_town else caretaker.settler, resident=quibling.caretaker_id, quibling=quibling.resident_id,
                  evr=plain(owed - quibling.paid), to_town=to_town)
        quibling.paid = owed
    quibling.save(update_fields=['cared', 'since', 'paid'])


def _set_due(turn, quibling):
    left = quibling.needs - quibling.cared
    paid_for = _affords(quibling, turn.balance(quibling.owner, EVR))
    if paid_for is not None:
        left = min(left, quibling.began_at + paid_for - quibling.cared)
    quibling.due = quibling.since + max(0, left)
    quibling.save(update_fields=['due'])


def _attach(turn, quibling, caretaker, at):
    quibling.status, quibling.caretaker, quibling.since = Quibling.CARED, caretaker, at
    quibling.price, quibling.began_at, quibling.paid = price(turn.rules, quibling, caretaker), quibling.cared, 0
    quibling.save(update_fields=['status', 'caretaker', 'since', 'price', 'began_at', 'paid'])
    _set_due(turn, quibling)
    turn.note('daycare_cared', settler=quibling.resident.settler, resident=quibling.resident_id, caretaker=caretaker.pk,
              price=plain(quibling.price))


def _detach(quibling):
    quibling.status, quibling.caretaker, quibling.due, quibling.price, quibling.paid = Quibling.WAITING, None, None, 0, 0
    quibling.save(update_fields=['status', 'caretaker', 'due', 'price', 'paid'])


def _to_owner(turn, quibling, kind):
    """It goes back to its owner's cabin, ungrown, with the care that it had, and what was paid ahead and not used. Returns that."""
    _settle(turn, quibling, turn.now)
    _detach(quibling)
    back = turn.balance(quibling.owner, EVR)
    turn.move(quibling.owner, quibling.resident.settler.owner, EVR, back)
    turn.note(kind, settler=quibling.resident.settler, resident=quibling.resident_id, back=plain(back))
    _fill(turn, turn.now)
    return back


def _room(turn, caretaker):
    return turn.rules['daycare_places'] - caretaker.cared_for.filter(status=Quibling.CARED).count()


def _can_pay(turn, quibling, caretaker):
    """Whether what was paid ahead pays for a minute with this caretaker at least. For one that waits, so has paid nobody yet."""
    paid_for = _affords(quibling, turn.balance(quibling.owner, EVR), price(turn.rules, quibling, caretaker))
    return paid_for is None or paid_for >= MINUTE


def _caretakers(turn):
    """Those of players first, then the town's."""
    return Resident.objects.filter(land=turn.land, status=Resident.HERE, job=Resident.NURSE).select_related('settler', 'quib').order_by('settler__is_town', 'id')


def _waiting(turn):
    return Quibling.objects.filter(land=turn.land, status=Quibling.WAITING, resident__status=Resident.HERE).select_related('resident__settler').order_by('id')


def _give_out(turn, at):
    """Give quiblings that wait, and are paid for, to caretakers with room: the first to come first, to those of players first."""
    caretakers = [one for one in _caretakers(turn) if _room(turn, one) > 0]
    if not caretakers:
        return
    for quibling in _waiting(turn):
        caretaker = next((one for one in caretakers if _room(turn, one) > 0 and _can_pay(turn, quibling, one)), None)
        if caretaker is not None:
            _attach(turn, quibling, caretaker, at)


def _to_players(turn, at):
    """Players first: the quiblings of town caretakers go to caretakers of players that have room, and that their owners can pay."""
    players = [one for one in _caretakers(turn) if not one.settler.is_town]
    if not players:
        return
    for town in civic.on_duty(turn, Resident.NURSE):
        for quibling in town.cared_for.filter(status=Quibling.CARED).select_related('resident__settler', 'caretaker__settler').order_by('id'):
            _settle(turn, quibling, at)
            caretaker = next((one for one in players if _room(turn, one) > 0 and _can_pay(turn, quibling, one)), None)
            if caretaker is None:
                continue
            _detach(quibling)
            _attach(turn, quibling, caretaker, at)
            turn.note('daycare_handed_over', settler=quibling.resident.settler, resident=quibling.resident_id, town=town.pk, caretaker=caretaker.pk)


def _fill(turn, at):
    """Who looks after whom. Players first (_to_players), then quiblings that wait (_give_out). Where a quibling that is paid for still
    waits, the town has a caretaker of its own generated for it (civic.py), one at a time and no more than it takes. Town caretakers that
    have nobody to look after leave."""
    _to_players(turn, at)
    _give_out(turn, at)
    if not civic.is_on(turn.rules):
        return
    # One that can pay the unskilled price, which is what a town caretaker costs, has nobody with room.
    while any(_can_pay(turn, one, None) for one in _waiting(turn)) and civic.hire(turn, Resident.NURSE, at) is not None:
        _give_out(turn, at)
    for town in civic.on_duty(turn, Resident.NURSE):
        if not town.cared_for.filter(status=Quibling.CARED).exists():
            civic.let_go(turn, town, 'not_needed')


def _feed_town_quibs(turn):
    """Town caretakers get their meals. One that the town can't feed stops, and its quiblings wait for another."""
    for town in civic.on_duty(turn, Resident.NURSE):
        if civic.feed(turn, town):
            continue
        for quibling in town.cared_for.filter(status=Quibling.CARED).select_related('resident__settler', 'caretaker__settler').order_by('id'):
            _settle(turn, quibling, turn.now)
            _detach(quibling)
            turn.note('daycare_waits', settler=quibling.resident.settler, resident=quibling.resident_id)
        civic.let_go(turn, town, 'no_food')


def _grow(turn, quibling, at):
    """It had all the care that it needs: it is a grown quib of this town now."""
    caretaker, resident = quibling.caretaker, quibling.resident
    path = max(0, path_of(residents.form_of(caretaker)))
    form = GROWS_INTO[quibling.baby][path]
    skilled = skill(turn.rules, caretaker)
    resident.young, resident.talent = False, residents.TALENTS[path]
    resident.power += int(resident.power * turn.rules['daycare_skill_power'] * skilled / 100)
    resident.save(update_fields=['young', 'talent', 'power'])
    caretaker.raised += 1
    caretaker.save(update_fields=['raised'])
    quibling.status, quibling.due = Quibling.GROWN, None
    quibling.save(update_fields=['status', 'due'])
    quib = resident.quib
    care = THIN_CARE if path == 2 else CARE + int(SKILLED_CARE * skilled)
    quib.pet = grown_pet(quib.pet, quibling.baby, form, quibling.grows, care, proof={
        # Goes into the record of its stats from Quibloom when it leaves for a wallet, which is stored on IPFS and carried by the transfer
        # (wharf.py): anyone can look up these deeds in the record of the town, and the sites that guard it have done them again.
        'town': turn.land.title, 'pot': turn.land.pot.address, 'grown_at': at,
        'caretaker': 'town' if caretaker.quib_id is None else caretaker.quib.asset,
        'care_seconds': quibling.cared, 'raised_as': quibling.baby,
    })
    quib.save(update_fields=['pet'])
    back = turn.balance(quibling.owner, EVR)
    turn.move(quibling.owner, resident.settler.owner, EVR, back)
    turn.note('daycare_grown', settler=resident.settler, resident=resident.pk, form=form, caretaker=caretaker.pk, back=plain(back))
    hire.grown_arrived(turn, resident)


def grown_pet(pet, baby, form, grows, care, proof=None):
    """The pet of a quib as after it grew up in Quibloom with good care. A site that guards a town only knows stage and form.

    proof: where, when and by whom it was raised, kept in the pet as 'daycare', so that it is part of the metadata of its next record."""
    pet = {**pet, 'stage': EVOLVED, 'form': form}
    if 'age_seconds' not in pet:
        return pet
    if proof:
        pet['daycare'] = proof
    age = max(float(pet.get('age_seconds') or 0), float(grows))
    pet.update({
        'baby': baby, 'hatch_progress': 1.0, 'age_seconds': age, 'care_sum': float(care) * age, 'neglect_seconds': 0.0,
        'food': 100.0, 'joy': 100.0, 'clean': 100.0, 'rest': 100.0,
        'babies': [*[one for one in pet.get('babies') or [] if one != baby], baby],
        'collection': [*[one for one in pet.get('collection') or [] if one != form], form],
    })
    sun, moon = int(pet.get('sun_fed') or 0), int(pet.get('moon_fed') or 0)
    if form == GROWS_INTO[baby][0]:
        pet.update({'sun_fed': max(sun, moon + 1), 'last_drop': 'sun'})
    elif form == GROWS_INTO[baby][1]:
        pet.update({'moon_fed': max(moon, sun + 1), 'last_drop': 'moon'})
    return pet


def _stop(turn, caretaker):
    """A caretaker stops. Its quiblings wait for another one, with the care that they had."""
    for quibling in caretaker.cared_for.filter(status=Quibling.CARED).select_related('resident__settler', 'caretaker__settler').order_by('id'):
        _settle(turn, quibling, turn.now)
        _detach(quibling)
        turn.note('daycare_waits', settler=quibling.resident.settler, resident=quibling.resident_id)
    residents.end_job(caretaker, turn.now)
    turn.note('daycare_stop', settler=caretaker.settler, resident=caretaker.pk)
    _fill(turn, turn.now)


# ---------- What players do ----------

def _check_open(turn):
    if not is_open(turn.rules):
        raise TownError('This town has no daycare.')


def care(turn, data):
    """Give a grown quib of your own the job of caretaker."""
    _check_open(turn)
    resident = residents.mine_idle(turn, data)
    if resident.is_helper:
        raise TownError('The town helper can only gather. A caretaker has to be a grown quib of your own.')
    residents.give_job(turn, resident, Resident.NURSE)
    turn.note('daycare_care', resident=resident.pk)
    _fill(turn, turn.now)


def stop(turn, data):
    resident = residents.mine(turn, data)
    if resident.job != Resident.NURSE:
        raise TownError('This quib is not a caretaker.')
    _stop(turn, resident)


def _my_quibling(turn, data):
    resident = residents.mine(turn, data)
    quibling = _of(resident)
    if quibling is None or quibling.status not in (Quibling.WAITING, Quibling.CARED):
        raise TownError('This quib is no quibling.')
    return quibling


def service_fee(turn):
    """Local payment service fee indexed by the median goods price ratio.
    Slow prices and the town's own starting basket are replayable without
    an oracle, and a single thin market cannot alone inflate this fee.
    """
    nominal = Fraction(turn.rules['daycare_coin_service']) * SATS
    if not nominal:
        return 0
    from .upkeep import service_price
    index = median(service_price(turn, good) / Fraction(turn.rules[f'price_{good}']) for good in GOODS)
    cost = nominal * index
    return -(-cost.numerator // cost.denominator)


def pay(turn, data):
    """Pay the upkeep of a quibling ahead for some days, and bring it to the daycare. caretaker: the one that it should go to, if any."""
    _check_open(turn)
    quibling = _my_quibling(turn, data)
    days = read_number(data.get('days'), f'Pay ahead for 1 to {MOST_DAYS} days.')
    if days > MOST_DAYS:
        raise TownError(f'Pay ahead for 1 to {MOST_DAYS} days.')
    chosen = None
    if data.get('caretaker') is not None:
        number = read_number(data.get('caretaker'), 'That quib is no caretaker here.')
        chosen = _caretakers(turn).filter(pk=number).first()
        if chosen is None:
            raise TownError('That quib is no caretaker here.')
        if chosen.pk != quibling.caretaker_id and _room(turn, chosen) < 1:
            raise TownError('That caretaker has no room for another quibling.')
    _settle(turn, quibling, turn.now)
    if quibling.status == Quibling.CARED:
        a_day = quibling.price if chosen is None or chosen.pk == quibling.caretaker_id else price(turn.rules, quibling, chosen)
    else:
        free = chosen or next((one for one in _caretakers(turn) if _room(turn, one) > 0), None)
        a_day = price(turn.rules, quibling, free)
    service = service_fee(turn)
    if service:
        from .upkeep import _charge_service
        _charge_service(turn, data, service)
    turn.move(turn.me, quibling.owner, EVR, a_day * days)
    turn.note('daycare_paid', resident=quibling.resident_id, days=days, evr=plain(a_day * days), **({'coin_fee': plain(service)} if service else {}))
    if chosen is not None and chosen.pk != quibling.caretaker_id:
        was_cared = quibling.status == Quibling.CARED
        _detach(quibling)
        _attach(turn, quibling, chosen, turn.now)
        if was_cared:
            _fill(turn, turn.now)  # the place that it left
    elif quibling.status == Quibling.CARED:
        _set_due(turn, quibling)
    else:
        _fill(turn, turn.now)
    quibling.refresh_from_db()
    return {'cared': quibling.status == Quibling.CARED, **({'coin_fee': plain(service)} if service else {})}


def take_home(turn, data):
    """Take a quibling back from the daycare to your cabin. It keeps the care that it had, and you get back what was not used."""
    quibling = _my_quibling(turn, data)
    return {'back': plain(_to_owner(turn, quibling, 'daycare_home'))}


ACTIONS = {'daycare_care': care, 'daycare_stop': stop, 'daycare_pay': pay, 'daycare_home': take_home}


# ---------- What time does ----------

def tick(turn):
    """Quiblings that grow up, or whose upkeep runs out, each at its own time, in the order in which that happens."""
    if not is_open(turn.rules):
        return
    _feed_town_quibs(turn)
    while True:
        quibling = Quibling.objects.filter(land=turn.land, status=Quibling.CARED, due__lte=turn.now).select_related(
            'resident__settler', 'resident__quib', 'caretaker__settler', 'caretaker__quib').order_by('due', 'id').first()
        if quibling is None:
            return
        at = quibling.due
        _settle(turn, quibling, at)
        if quibling.cared >= quibling.needs:
            _grow(turn, quibling, at)
        else:
            # Its upkeep ran out. It waits at home, and keeps its care.
            _detach(quibling)
            turn.note('daycare_unpaid', settler=quibling.resident.settler, resident=quibling.resident_id)
        _fill(turn, at)


# ---------- What the screen shows ----------

def _show_caretaker(turn, caretaker):
    path = path_of(residents.form_of(caretaker))
    return {
        'resident': caretaker.pk, 'name': residents.name_of(caretaker), 'form': residents.form_of(caretaker),
        'raises': PATHS[path] if path >= 0 else PATHS[0], 'raised': caretaker.raised,
        'skill': int(skill(turn.rules, caretaker) * 100), 'extra': extra(turn.rules, caretaker),
        'room': _room(turn, caretaker), 'is_mine': turn.settler is not None and caretaker.settler_id == turn.settler.pk,
        'is_town': caretaker.settler.is_town,
    }


def _show_quibling(turn, quibling):
    ahead = turn.balance(quibling.owner, EVR)
    cared, owed = _reach(turn, quibling, turn.now) if quibling.status == Quibling.CARED else (quibling.cared, quibling.paid)
    left_paid = None
    if quibling.status == Quibling.CARED and quibling.price:
        left_paid = max(0, quibling.began_at + _affords(quibling, ahead) - cared)
    return {
        'resident': quibling.resident_id, 'baby': quibling.baby, 'status': quibling.status,
        'needs': quibling.needs, 'cared': cared, 'left': quibling.needs - cared,
        'caretaker': quibling.caretaker_id, 'caretaker_name': '' if quibling.caretaker is None else residents.name_of(quibling.caretaker),
        'price': plain(quibling.price if quibling.status == Quibling.CARED else quibling.base), 'base': plain(quibling.base), 'ahead': plain(ahead - (owed - quibling.paid)),
        # Seconds of care that are paid for, with this caretaker. None where it has none, or costs nothing.
        'paid_for': left_paid,
    }


def state(turn):
    """
    is_open      whether this town has a daycare. places: quiblings for each caretaker. days: the most days to pay ahead
    skilled      how many quiblings a caretaker raises to be fully skilled, and then skill_fee: percent more a day, skill_power: percent
                 stronger quibs
    caretakers   all caretakers in town, those of players first: resident, name, form, raises (sun, moon or thin), raised, skill (percent),
                 extra (percent more a day than with an unskilled one), room (places left), is_mine, is_town (a town caretaker, civic.py)
    mine         the quiblings of this player: resident, baby, status (waiting or cared), needs and cared (seconds), left, caretaker
                 and caretaker_name, price (EVR a day now, or with an unskilled caretaker while it waits), base (that), ahead (EVR paid
                 ahead and not used), paid_for (seconds)
    """
    rules = turn.rules
    if not is_open(rules):
        return {'is_open': False}
    mine = []
    if turn.settler is not None:
        found = Quibling.objects.filter(land=turn.land, resident__settler=turn.settler, status__in=(Quibling.WAITING, Quibling.CARED),
                                        resident__status=Resident.HERE).select_related('caretaker__quib').order_by('id')
        mine = [_show_quibling(turn, one) for one in found]
    return {
        'is_open': True, 'places': rules['daycare_places'], 'days': MOST_DAYS,
        'skilled': rules['daycare_skilled'], 'skill_fee': rules['daycare_skill_fee'], 'skill_power': rules['daycare_skill_power'],
        'caretakers': [_show_caretaker(turn, one) for one in _caretakers(turn)],
        'mine': mine,
        **({'coin_service': plain(service_fee(turn))} if rules['daycare_coin_service'] else {}),
    }
