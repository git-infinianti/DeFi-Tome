"""The quibs in a town. Moving them between a wallet and the town is in wharf.py."""
from django.urls import reverse

from Quibloom import art, options as quibloom_options, rewards
from Quibloom.care import EVOLVED, EVOLVED_FORMS, path_of
from Quibloom.rules import RARITIES

from .models import BERRY, CRYSTAL, TIMBER, Resident
from .turn import TownError

# How a quib was raised decides what it is best at: sun food, moon food, or little care.
TALENTS = (BERRY, CRYSTAL, TIMBER)


def is_grown(quib):
    """For a quib in a wallet, whose pet is as it was when it was taken out."""
    return quib.pet.get('stage') == EVOLVED and quib.pet.get('form') in EVOLVED_FORMS


def power_of(quib):
    """The same in every town: that of a Quibloom game with the usual options. 10000 is an average quib."""
    luck = rewards.luck(quib.secret, quib.word, quib.asset, quib.rarity)
    return rewards.power(quibloom_options.defaults(), quib.rarity, luck)


def can_have(quib, power):
    """Whether a quib of that level can be this strong."""
    if quib.rarity not in range(len(RARITIES)):
        return power == rewards.FULL
    low, high = rewards.span(quibloom_options.defaults(), quib.rarity)
    return type(power) is int and low * 100 <= power <= high * 100


def talent_of(quib):
    return TALENTS[path_of(quib.pet['form'])]


def add_helper(settler):
    """The free helper that everybody starts with in an older town. It is no asset: it can't leave, be sold or be security."""
    return Resident.objects.create(
        land=settler.land, settler=settler, status=Resident.HERE, power=settler.land.rules['helper_power'] * 100, talent=BERRY,
    )


def in_town(turn):
    return turn.settler.residents.filter(status=Resident.HERE).select_related('quib')


def mine(turn, data, key='resident'):
    """The quib that a player means."""
    number = data.get(key)
    found = in_town(turn).filter(pk=number).first() if type(number) is int or type(number) is float and number.is_integer() else None
    if found is None:
        raise TownError('That quib is not in your town.')
    return found


def mine_idle(turn, data, key='resident'):
    """The same, for giving it a job."""
    found = mine(turn, data, key)
    check_free(found)
    return found


def check_free(resident):
    from .daycare import check_young
    check_young(resident)
    if resident.hold == Resident.FOR_SALE:
        raise TownError('This quib is for sale until your loan is safe again. Pay some of it back first.')
    if resident.job:
        raise TownError(f'This quib is busy: {resident.get_job_display().lower()}.')


def give_job(turn, resident, job, ends=None, **data):
    """ends: town time, or None when it goes on until somebody ends it."""
    from . import daycare, hire, rentals, upkeep
    daycare.check_young(resident)
    upkeep.before_job(turn, resident, job)
    rentals.before_job(turn, resident, job, ends)
    hire.before_job(turn, resident, job, ends)
    upkeep.comes_back(resident, turn.now)
    resident.job, resident.job_began, resident.job_ends, resident.job_data = job, turn.now, ends, data
    resident.save(update_fields=['job', 'job_began', 'job_ends', 'job_data'])


def end_job(resident, now):
    """now: the time of the turn."""
    from . import upkeep
    upkeep.comes_back(resident, now)
    resident.job, resident.job_ends, resident.job_data = Resident.IDLE, None, {}
    resident.save(update_fields=['job', 'job_ends', 'job_data'])


def name_of(resident):
    if resident.is_helper:
        return 'Town caretaker' if resident.settler.is_town else 'Town helper'
    return art.title(resident.quib.traits)


def form_of(resident):
    """A quibling shows as the baby that it is, also while it is an egg: that hatches when it arrives. A town quib and the helper of an
    older town show as a sun-fed grown quib."""
    if resident.is_helper:
        return 'solquib'
    if resident.young:
        return resident.quibling.baby
    return resident.quib.pet['form']


def show(resident, now):
    quib = resident.quib
    return {
        'id': resident.pk, 'name': name_of(resident), 'form': form_of(resident), 'is_helper': resident.is_helper,
        'rarity': None if quib is None else RARITIES[quib.rarity], 'asset': None if quib is None else quib.asset,
        # The picture without a background, for the town. Empty for a helper: the game draws a plain one.
        'picture': '' if quib is None else reverse('frontier_picture', args=[quib.pk]),
        'power': resident.power / 100, 'talent': resident.talent,
        'job': resident.job, 'job_name': resident.get_job_display(), 'hold': resident.hold,
        'left': None if resident.job_ends is None else max(0, resident.job_ends - now),
        'lasts': None if resident.job_ends is None else resident.job_ends - resident.job_began,
        'doing': {key: value for key, value in resident.job_data.items() if not key.startswith('_')},
        'status': resident.status,
        # An egg or a baby that the daycare raises. It can't work until it is grown.
        'young': resident.young,
        # Seconds until the rent of a rented helper ends. None for the free helper and for quibs.
        'rent_left': None if resident.until is None else max(0, resident.until - now),
    }


def show_all(turn):
    found = turn.settler.residents.exclude(status=Resident.GONE).select_related('quib')
    return [show(resident, turn.now) for resident in found]
