"""Keeper's marks: proof on Evrmore itself that somebody looked after quibs well for months.

A mark is a badge (a qualifier) that the site puts on a player's address. It has three levels, which are badges under it
(sub-qualifiers): 90, 180 and 365 good days. They match the steps at which interest goes up (interest.STEPS).

    #ROOT_KEEP               made once by an admin, 1000 EVR, which Evrmore destroys
    #ROOT_KEEP/#STEADY       90 good days     100 EVR each, once
    #ROOT_KEEP/#DEVOTED      180 good days
    #ROOT_KEEP/#ELDER        365 good days

A good day is a day (UTC) on which a player's quibs together earned at least 12 hours of good care, by the same rule as
rewards: nothing counts while a quib's needs are low, its upkeep is overdue or nobody looks after it. Only care that is
sealed into proof entries counts, and it is played again from them. Several quibs at once make no day longer than it is,
and a day with a little care is not a good day. That takes months of real care; it is not made to be easy.

The player asks for the mark and pays for it: what Evrmore destroys for a badge on an address, and the network fee. The
site only signs with the badge that it holds. The proof, with every care entry that counted, goes on IPFS, and its hash
goes with the badge in the same transaction, so anyone can play it again with check() and see why the mark was given.

A mark can't be sold or moved. It stays when the quibs leave: it is what was done, not what is owned. Because a rule
that asks for #ROOT_KEEP is passed by every level, a members-only coin can be for proven keepers only.
"""
import hashlib
import json

from django.core.cache import cache

from Chain import asset_guide
from Chain.actions import perform
from Chain.chain import ISSUE_COSTS, TAG_COST, AtomicTransaction, ChainError, call, to_amount, user_party
from Chain.issuer import get_issuer, publish_metadata, require_issuer, treasury_party
from Chain.models import ChainAction
from Clubs import services as clubs
from Lucky.guests import guest_of, require_here
from Media.asset_metadata import store_asset_metadata
from Media.kubo_api import StorageUnavailable

from . import options, proof
from .care import DAY, HOUR, Pet
from .models import Keeper, ProofEntry

VERSION = 1
GOOD_DAY = 12 * HOUR
# (the name under the badge, good days needed, what players read)
LEVELS = (
    ('STEADY', 90, 'Steady keeper'),
    ('DEVOTED', 180, 'Devoted keeper'),
    ('ELDER', 365, 'Elder keeper'),
)
SET_UP, CLAIM = 'keeper_marks_set_up', 'keeper_mark'
# How long the good care of one entry, played again, is kept. Entries never change, so only memory limits it.
KEEP_SECONDS = 30 * 24 * 3600
KINDS = (SET_UP, CLAIM)


# ---------- Names ----------

def badge_of(issuer):
    return f'#{issuer.root_name}_KEEP'


def level_badge(issuer, code):
    return f'{badge_of(issuer)}/#{code}'


def pieces(issuer):
    """What an admin makes, in order: the badge, then its levels. [(name, days or 0, title)]"""
    return [(badge_of(issuer), 0, 'Keeper\'s mark'), *((level_badge(issuer, code), days, title) for code, days, title in LEVELS)]


# ---------- Good days ----------

def _points_by_day(start, log, until, values):
    """Good care of one proof entry, day by day (UTC): day number -> points. Played again from the entry alone."""
    pet, days = Pet.from_dict(start, **proof.pet_rules(values)), {}

    def go(to):
        while pet.last_time < to:
            day, before = int(pet.last_time // DAY), pet.care_points
            pet.advance_to(min(to, (day + 1) * DAY))
            days[day] = days.get(day, 0.0) + pet.care_points - before
    for time, action, arg in log:
        go(time)
        if not proof.do(pet, action, arg)[0]:
            raise ValueError('The pet would have refused that.')
    go(until)
    return days


def _entry_days(entry):
    """_points_by_day of one entry. An entry never changes, so what it gives is kept, by its exact content, for the next look."""
    data = entry['data']
    key = 'keeper-days-' + hashlib.sha256(json.dumps([entry['rules'], data], sort_keys=True, default=str).encode()).hexdigest()
    found = cache.get(key)
    if found is None:
        found = _points_by_day(data['pet'], data['log'], data['until'], options.from_json(entry['rules']))
        cache.set(key, found, KEEP_SECONDS)
    return found


def good_days(entries):
    """The days (UTC day numbers, sorted) with at least GOOD_DAY of good care, from entries as evidence() makes them."""
    total = {}
    for entry in entries:
        if proof.rules_hash(entry['rules'], entry['coin']) != entry['rules_hash']:
            raise ValueError(f'The rules of {entry["game"]} do not match their hash.')
        data = entry['data']
        if not data.get('quib'):
            continue
        for day, points in _entry_days(entry).items():
            total[day] = total.get(day, 0.0) + points
    return sorted(day for day, points in total.items() if points >= GOOD_DAY)


def evidence(user):
    """All sealed care of a player's quibs in the games of this network, as a proof can carry it."""
    found = []
    entries = ProofEntry.objects.filter(
        keeper__in=Keeper.objects.filter(user=user, garden__in=_gardens()), kind=ProofEntry.KIND_CARE,
    ).select_related('keeper__garden').order_by('id')
    for entry in entries:
        if not entry.data.get('quib'):
            continue
        garden = entry.keeper.garden
        found.append({
            'game': garden.title, 'coin': garden.coin, 'rules': garden.options, 'rules_hash': proof.rules_hash(garden.options, garden.coin),
            'data': entry.data,
        })
    return found


def _gardens():
    from .models import Garden
    return Garden.objects.here()


def level_for(days):
    """The highest level that this many good days earn, as (code, days, title), or None."""
    earned = [level for level in LEVELS if days >= level[1]]
    return earned[-1] if earned else None


# ---------- The proof ----------

def document(issuer, user, level, address, entries, days):
    code, needed, title = level
    return {
        'version': VERSION, 'kind': 'keeper mark', 'badge': level_badge(issuer, code), 'title': title, 'days_needed': needed,
        'good_day_hours': int(GOOD_DAY // HOUR), 'address': address, 'good_days': days, 'entries': entries,
        'how': (
            'Each entry is care of a quib as the game sealed it. Play it again with the rules that its hash names, count the good '
            'care of all entries day by day (UTC), and count the days with at least good_day_hours of it.'
        ),
    }


def check(doc):
    """Play a mark's proof again. Returns (whether it holds, what was found)."""
    try:
        days = good_days(doc['entries'])
    except Exception:  # A forged proof can hold anything.
        return False, 'The care in this proof cannot be played again.'
    if days != doc['good_days']:
        return False, f'Played again, the care makes {len(days)} good days, and the proof says {len(doc["good_days"])}.'
    if len(days) < doc['days_needed']:
        return False, f'{len(days)} good days are fewer than the {doc["days_needed"]} that this mark needs.'
    return True, f'{len(days)} good days of care played again; {doc["title"]} needs {doc["days_needed"]}.'


# ---------- Setting it up ----------

def _exists(name):
    return bool(call('getassetdata', name))


def _open(kind, **where):
    return ChainAction.objects.here().filter(kind=kind, status__in=ChainAction.OPEN_STATUSES, **where)


def _details(name, days, title):
    """What the metadata of one piece says. The wizard shows it before anything is made."""
    is_level = bool(days)
    return {
        'kind': 'sub_qualifier' if is_level else 'qualifier', 'name': title, 'type': 'Access',
        'description': (
            f'{title}: whoever has it looked after quibs in Quibloom well on at least {days} days, each with {int(GOOD_DAY // HOUR)} '
            'hours of good care, which the site played again before it gave the mark.' if is_level else
            'The keeper\'s mark of Quibloom. It only goes on an address with one of its levels, each given for proven months of good care.'
        ),
        'use': 'A level of the keeper\'s mark, for proven good care of quibs.' if is_level else 'The keeper\'s mark, proof of months of good care.',
        'terms': {'good_day_hours': str(int(GOOD_DAY // HOUR)), **({'good_days_needed': str(days)} if is_level else {})},
    }


def set_up_next(user, expected=''):
    """Make the next missing piece: the badge, then each level. One transaction each, paid by the admin. Returns its ChainAction.

    expected: the name that the wizard showed as the next step. If another piece is next by now (the page was old, or the form was
    sent twice), nothing is made, so nobody pays for a step that they did not see.
    """
    issuer = require_issuer()
    if _open(SET_UP).exists():
        raise ChainError('The last step is still on its way. The next one opens after the next block, in about a minute.')
    missing = [piece for piece in pieces(issuer) if not _exists(piece[0])]
    if not missing:
        raise ChainError('The keeper\'s marks are all made.')
    name, days, title = missing[0]
    if expected and expected != name:
        raise ChainError(f'The next step is {name} now, not {expected}. Nothing was made; look at it again.')
    about = _details(name, days, title)
    cid = publish_metadata(
        name, name=about['name'], description=about['description'], type=about['type'], kind=about['kind'], game=asset_guide.QUIBLOOM,
        use=about['use'], terms=about['terms'],
    )
    build = AtomicTransaction(user_party(user))
    if days:
        build.issue_asset('sub_qualifier', name, issuer.treasury.address, metadata_cid=cid, owner=treasury_party(issuer))
    else:
        build.issue_asset('qualifier', name, issuer.treasury.address, metadata_cid=cid)
    return perform(user, SET_UP, f'Made {name} for the keeper\'s marks', build, details={'name': name})


def setup_state():
    """The steps of the wizard: each piece, whether it is made or on its way, and which one is next. None without a Counting House."""
    issuer = get_issuer()
    if issuer is None:
        return None
    waiting = set(_open(SET_UP).values_list('details__name', flat=True))
    steps, found_next = [], False
    for number, (name, days, title) in enumerate(pieces(issuer), 1):
        is_made = _exists(name)
        is_waiting = not is_made and name in waiting
        is_next = not (is_made or is_waiting or found_next or waiting - {name})
        found_next = found_next or is_next or is_waiting
        steps.append({
            'number': number, 'name': name, 'days': days, 'title': title, 'is_made': is_made, 'is_waiting': is_waiting, 'is_next': is_next,
            'cost': to_amount(ISSUE_COSTS['sub_qualifier' if days else 'qualifier'][1]), 'details': _details(name, days, title),
        })
    return steps


# ---------- Asking for a mark ----------

def address_of(user):
    """Where a mark goes: the player's own address. That of a guest is at home, not the wallet that this site keeps for them."""
    guest = guest_of(user)
    return guest.address if guest else clubs.badge_addresses(user)[0]


def look(user):
    """What the page shows a player: their good days, their marks, and which they can ask for."""
    issuer = require_issuer()
    days = good_days(evidence(user))
    address = address_of(user)
    has = set(clubs.badges_on([address]))
    return {
        'days': len(days), 'address': address, 'cost': to_amount(TAG_COST), 'good_day_hours': int(GOOD_DAY // HOUR),
        'levels': [{
            'badge': level_badge(issuer, code), 'days': needed, 'title': title, 'is_earned': len(days) >= needed,
            'has_it': level_badge(issuer, code) in has, 'is_ready': _exists(level_badge(issuer, code)),
        } for code, needed, title in LEVELS],
        'waiting': _open(CLAIM, user=user).exists(),
    }


def claim(user):
    """Put the highest level earned on the player's address, with its proof. The player pays. Returns its ChainAction."""
    require_here(user)
    issuer = require_issuer()
    if _open(CLAIM, user=user).exists():
        raise ChainError('Your last mark is still on its way. Wait for the next block.')
    entries = evidence(user)
    days = good_days(entries)
    level = level_for(len(days))
    if level is None:
        raise ChainError(f'You have {len(days)} good days of care. The first mark needs {LEVELS[0][1]}.')
    badge, address = level_badge(issuer, level[0]), address_of(user)
    if not _exists(badge):
        raise ChainError(f'The mark {badge} is not made on this network yet. A site admin has to make it first.')
    has = set(clubs.badges_on([address]))
    higher = [level_badge(issuer, code) for code, needed, _title in LEVELS if needed >= level[1]]
    if has & set(higher):
        raise ChainError('You have this mark already. The next one needs more good days.')
    doc = document(issuer, user, level, address, entries, days)
    ok, found = check(doc)
    if not ok:
        raise ChainError(f'Your care could not be played again: {found}')
    try:
        cid = store_asset_metadata(doc)
    except StorageUnavailable as exc:
        raise ChainError('The proof of your care could not be stored, because file storage (IPFS) is off. Nothing was paid.') from exc
    build = AtomicTransaction(user_party(user))
    build.tag(treasury_party(issuer), badge, [address], message=cid)
    return perform(user, CLAIM, f'Got the keeper\'s mark {level[2]} ({badge})', build, details={'badge': badge, 'proof_cid': cid, 'days': len(days)})


def proof_of(cid):
    """Load a mark's proof, for anyone who wants to check it."""
    from Media.asset_metadata import fetch_metadata_json
    doc = fetch_metadata_json(cid)
    if not isinstance(doc, dict) or doc.get('kind') != 'keeper mark':
        raise ValueError('That is not the proof of a keeper\'s mark.')
    return doc

