"""The public record of a town: every change, in order, with all that it takes to do it again.

Each turn that changed something leaves a Deed. It names who did what and when, which blocks were known (draws.py), and the SHA-256
of everything that moved. It also has the digest of the deed before, so nothing in the past can be changed without changing
all that came after. The first one, 'start', has the town as it was.

Another copy of DeFi Tome does the same deeds again with the same code (Replay), in a database of its own, and has to get
the same result every time. So a site can't move anything in its town that the rules don't allow. What stays its word: that
a player really asked for what is written there, and what a quib is.

    with take_turn(land, settler, deed=('come_in', {...})) as turn:   # what is written down
        come_in(turn, {...})                                          # what is done, here and in every Replay
"""
import json
import re
import time
from contextlib import contextmanager
from hashlib import sha256
from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection

VERSION = 1
START = 'start'
# Of this site alone. They change nothing in the town, or are written while it is recorded.
NOT_THE_TOWN = {'deed', 'guard', 'keeping', 'keptpayment', 'shipment', 'passage', 'runepassage', 'bondpassage', 'event', 'line', 'guildbadge'}
NOT_RECORDED = {
    'created_at', 'updated_at', 'seen_at', 'last_key', 'last_result', 'carried', 'carried_line', 'user', 'created_by', 'pot', 'action',
    'paused_at', 'paused_seconds', 'pot_script',
}
_WRITES = re.compile(r'\s*(?:INSERT|UPDATE|DELETE|REPLACE)\b[^"]*"Frontier_(\w+)"')


class Broken(Exception):
    """A record that does not come out as it says."""


def pack(value):
    return json.dumps(value, cls=DjangoJSONEncoder, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def as_read(value):
    """As it will be when somebody reads it from the record, with everything in the same order."""
    return json.loads(pack(value))


def digest(text):
    return sha256(text.encode()).hexdigest()


# ---------- The town as data ----------

def _path_to_land(model):
    if model.__name__ == 'Land':
        return 'pk'
    names = [field.name for field in model._meta.concrete_fields if field.is_relation and field.related_model._meta.app_label == 'Frontier']
    if 'land' in names:
        return 'land'
    return next(f'{name}__{_path_to_land(model._meta.get_field(name).related_model)}' for name in names)


def tables():
    return [model for model in apps.get_app_config('Frontier').get_models() if model._meta.model_name not in NOT_THE_TOWN]


def snapshot(land):
    """{table: rows} of everything that a town is. The same for two towns in which the same happened."""
    found = {}
    for model in tables():
        names = [field.attname for field in model._meta.concrete_fields if field.name not in NOT_RECORDED]
        found[model._meta.model_name] = [
            dict(zip(names, row)) for row in model.objects.filter(**{_path_to_land(model): land.pk}).order_by('pk').values_list(*names)
        ]
    return json.loads(pack(found))


def quib_facts(quib):
    return {'id': quib.pk, 'asset': quib.asset, 'rarity': quib.rarity, 'traits': quib.traits, 'pet': {key: quib.pet.get(key) for key in ('stage', 'form')}}


def _start(land):
    from .models import Resident
    residents = Resident.objects.filter(land=land, quib__isnull=False).select_related('quib')
    return {
        'version': VERSION, 'pot': land.pot.address, 'town': snapshot(land), 'quibs': [quib_facts(one.quib) for one in residents],
    }


# ---------- Writing it down ----------

def _sequences():
    """The last number that each table gave out. Evrmore has no say in it, but two sites must count alike."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT name, seq FROM sqlite_sequence WHERE name LIKE 'Frontier%%'")
        return {name: seq for name, seq in cursor.fetchall() if name.partition('_')[2] not in NOT_THE_TOWN}


class _Watch:
    """Notices whether a turn wrote anything. As an execute_wrapper."""

    def __init__(self):
        self.has_written, self.is_off = False, False

    def __call__(self, execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        found = None if self.has_written or self.is_off else _WRITES.match(sql)
        if found and found[1] not in NOT_THE_TOWN:
            # An UPDATE that found nothing changed nothing. An INSERT always did, and SQLite can't count its rows yet.
            self.has_written = context['cursor'].rowcount != 0 or 'INSERT' in sql[:20]
        return result


@contextmanager
def aside(turn):
    """What is written in here is only for the screen, and no reason for a deed."""
    before, turn.watch.is_off = turn.watch.is_off, True
    try:
        yield
    finally:
        turn.watch.is_off = before


def last_of(land):
    from .models import Deed
    return Deed.objects.filter(land=land).order_by('-number').first()


def _write(land, last, body):
    from .models import Deed
    body = pack({'n': last.number + 1 if last else 1, 'before': last.digest if last else '', 'time': int(time.time()), **body})
    return Deed.objects.create(land=land, number=last.number + 1 if last else 1, body=body, digest=digest(body))


def result_of(turn):
    """The digest of all that happened in a turn."""
    return digest(pack(turn.happened))


@contextmanager
def recording(turn, deed):
    """Around everything in a turn. deed: (what, data), or None for a turn that only looks."""
    turn.watch = _Watch()
    if turn.is_replay:
        with connection.execute_wrapper(turn.watch):
            yield
        return
    if last_of(turn.land) is None:
        _write(turn.land, None, {'what': START, 'at': turn.now, 'who': None, 'data': _start(turn.land)})
    before = _sequences()
    with connection.execute_wrapper(turn.watch):
        yield
    if not turn.watch.has_written and not turn.happened:
        return
    what, data = deed or ('unnamed', {})
    # Asked now: this turn can have had another one inside.
    _write(turn.land, last_of(turn.land), {
        'what': what, 'at': turn.now, 'who': turn.settler and turn.settler.pk, 'data': data, 'tip': turn.draws.tip,
        'blocks': {str(height): one for height, one in turn.draws.blocks.items()},
        # Where the tables stood of which something was added.
        'ids': {name: before.get(name, 0) for name, seq in _sequences().items() if seq != before.get(name, 0)},
        'result': result_of(turn),
    })


# ---------- What can be done again ----------

_known = {}


def deed(name):
    """Register what a kind of deed does: (turn, data)."""
    def register(function):
        _known[name] = function
        return function
    return register


@deed('tick')
def _tick(turn, _data):
    from . import play
    play.tick(turn)


@deed('begin')
def begin(turn, data):
    from . import play
    # What the parts need from outside the town when it opens, such as the Quibery rate it starts with.
    turn.begin_data = data or {}
    for _name, part in play.parts():
        if hasattr(part, 'begin'):
            part.begin(turn)


@deed('quibery_rate')
def _quibery_rate(turn, data):
    from . import granary
    granary.follow(turn, data)


@deed('act')
def _act(turn, data):
    from . import play
    play.do_act(turn, data)


def _nobody(number):
    """Somebody in the database of a Replay. bulk_create, since a new account of a site gets a wallet and gifts there."""
    people = get_user_model().objects
    people.bulk_create([get_user_model()(pk=number, username=f'player{number}')], ignore_conflicts=True)
    return people.get(pk=number)


@deed('join')
def join(turn, data, user=None):
    """Somebody comes to town for the first time. user: only here. A Replay knows people by their number alone."""
    from . import residents
    from .models import Settler
    settler = Settler(land=turn.land, home=str(data.get('home') or ''))
    if user is None:
        settler.user_id = 0
        settler.save()
        settler.user = _nobody(settler.pk)
        settler.save(update_fields=['user'])
    else:
        settler.user = user
        settler.save()
    if data.get('helper') and turn.rules['helper_power'] and not turn.rules['start_grown']:
        residents.add_helper(settler)
    return settler


@deed('opened')
def opened(turn, data):
    from .models import COIN, UNITS
    for unit in UNITS:
        turn.arrive('chest' if unit == COIN else 'wild', unit, data['wares'][unit])
    turn.note('opened')


@deed('status')
def set_status(turn, data):
    from .models import Land
    if data['status'] not in (Land.STATUS_OPEN, Land.STATUS_PAUSED):
        raise ValueError(data['status'])
    turn.land.status = data['status']
    Land.objects.filter(pk=turn.land.pk).update(status=data['status'])


@deed('rules')
def change_rules(turn, data):
    """An admin changed options of the town (open.change_rules). Done again by every guard, with the same checks: an option
    that is fixed stays as it was, the new options must fit together, and the fingerprint must be theirs."""
    from . import options
    from .models import Land
    from .open import rules_hash
    before, after = turn.land.options, data['options']
    if not isinstance(after, dict) or data.get('before') != turn.land.rules_hash:
        raise ValueError('These are not changes of the rules that the town has.')
    known = options.by_key()
    if set(after) - set(known):
        raise ValueError('There is an option that the town does not know.')
    was, will = options.from_json(before), options.from_json(after)
    if any(option.fixed and was[key] != will[key] for key, option in known.items()):
        raise ValueError('An option that can\'t change has changed.')
    if (not was['follows_reference'] and will['follows_reference']) or (was['local_policy'] and not will['local_policy']):
        raise ValueError('An independent town cannot return to the shared rate.')
    if was['reserve_policy'] and not will['reserve_policy']:
        raise ValueError('Essential reserve protection cannot be disabled after adoption.')
    options.check(will)
    coins = {ware.unit: ware.asset for ware in turn.land.ware_set.all()}
    if data['rules_hash'] != rules_hash(after, coins):
        raise ValueError('The fingerprint is not that of these rules.')
    from . import granary
    if granary.changes_interest(was, will):
        # Interest up to now is counted at the old rates, as when the Quibery rate changes.
        granary.settle_interest(turn)
    Land.objects.filter(pk=turn.land.pk).update(options=after, rules_hash=data['rules_hash'])
    turn.land.options, turn.land.rules_hash = after, data['rules_hash']
    turn.land.__dict__.pop('rules', None)


# ---------- Doing it again ----------

class Replay:
    """A town in a database of its own, brought forward deed by deed. Everything in that database is this one town."""

    def __init__(self, first=None):
        """first: the body of the first deed, for an empty database."""
        import_module('Frontier.rune_wharf')  # with wharf.py, it registers what comes and goes
        import_module('Frontier.bond_wharf')
        import_module('Frontier.rentals')
        import_module('Frontier.night')
        import_module('Frontier.hire')
        from .models import Land
        if first is not None:
            self._load(first)
        self.land = Land.objects.get()

    def _load(self, text):
        from Wallet.models import WalletAddress
        from .models import Settler
        body = json.loads(text)
        if body['n'] != 1 or body['before'] != '' or body['what'] != START or body['data']['version'] != VERSION:
            raise Broken('This is not the first deed of a town that can be read here.')
        pot, _is_new = WalletAddress.objects.get_or_create(
            address=body['data']['pot'], defaults={'wallet_id': 0, 'network_mode': 'testnet', 'wif': '', 'account': 0, 'index': 0})
        for model in tables():
            rows = body['data']['town'].get(model._meta.model_name, [])
            made = [model(**{field.attname: field.to_python(row[field.attname]) for field in model._meta.concrete_fields if field.attname in row}) for row in rows]
            for one in made:
                if model.__name__ == 'Land':
                    one.pot, one.created_by_id = pot, 0
                elif model is Settler:
                    one.user_id = one.pk
            model.objects.bulk_create(made)
        for number in Settler.objects.values_list('pk', flat=True):
            _nobody(number)
        for facts in body['data']['quibs']:
            add_quib(facts)

    def do(self, text, number, before):
        """Do one deed again. Returns its body. Raises Broken when it doesn't come out as written."""
        body = json.loads(text)
        try:
            if body['n'] != number or body['before'] != before:
                raise Broken('It does not follow the deed before.')
            self._do(body)
        except Broken as exc:
            raise Broken(f'Deed {number}: {exc}') from exc
        except Exception as exc:
            raise Broken(f'Deed {number}: {body.get("what")!s:.20} can\'t be done here ({type(exc).__name__}: {str(exc)[:120]}).') from exc
        return body

    def _do(self, body):
        from .draws import Draws
        from .models import Settler
        from .turn import _last, take_turn
        what, data, at = body['what'], body['data'], body['at']
        if type(at) is not int or at < _last(self.land):
            raise Broken('It happened before the deed before.')
        if what not in _known:
            raise Broken('The rules know nothing like that.')
        who = None if body['who'] is None else Settler.objects.get(pk=body['who'])
        draws = Draws(body['tip'], {int(height): one for height, one in body['blocks'].items()})
        if what == 'act':
            # A player can't get ahead of what time was to do first.
            with take_turn(self.land, now=at, draws=draws, is_replay=True) as turn:
                _tick(turn, {})
            if turn.watch.has_written:
                raise Broken('Something that was due before was left out.')
        self._count_from(body['ids'])
        with take_turn(self.land, who, now=at, draws=draws, is_replay=True) as turn:
            _known[what](turn, data)
        if result_of(turn) != body['result']:
            raise Broken('The rules give another result.')

    def _count_from(self, ids):
        names = {model._meta.db_table for model in tables()}
        with connection.cursor() as cursor:
            for name, seq in ids.items():
                if name not in names or type(seq) is not int or seq < 0:
                    raise Broken('It counts something that is not in a town.')
                cursor.execute('UPDATE sqlite_sequence SET seq = %s WHERE name = %s', [seq, name])
                if not cursor.rowcount:
                    cursor.execute('INSERT INTO sqlite_sequence (name, seq) VALUES (%s, %s)', [name, seq])


def add_quib(facts):
    """Only what the rules of a town ask about a quib. In a Replay there is nothing else of it."""
    from Quibloom.models import Quib
    if not Quib.objects.filter(pk=facts['id']).exists():
        Quib.objects.bulk_create([Quib(
            pk=facts['id'], garden_id=0, keeper_id=0, vault_id=0, asset=facts['asset'], rarity=facts['rarity'], traits=facts['traits'], pet=facts['pet'],
        )])
