"""What a player can do in a town, and what they see of it. Each part of the game is a module of its own, with:

    OPTIONS = ()                       options.py
    ACTIONS = {'name': function}       function(turn, data) for each thing a player can do. It returns None, or a dict that
                                       the screen gets as `result`. It raises TownError with a sentence for the player.
    def begin(turn): ...               once, when a town opens (optional)
    def tick(turn): ...                what time does: everything that is due at turn.now (optional). It has to be quick when
                                       nothing is due, and give the same result however late it comes.
    def state(turn): ...               what the screen of this part shows, as JSON: amounts as text (plain()), and times as
                                       seconds that are left, never as a moment.

turn.settler is None where nobody is signed in: state() then shows the town without them.
"""
from importlib import import_module

from django.utils import timezone

from Quibloom import uptime

from . import clock, daycare, deeds, draws, hire, residents
from .models import Land, Settler
from .turn import TownError, plain, take_turn

PARTS = ('work', 'build', 'market', 'granary', 'certificates', 'lodge', 'watch', 'voyages', 'guilds', 'runes', 'board', 'upkeep', 'rentals', 'night', 'hire', 'daycare', 'bonds', 'taxes',
         'civic', 'land')


def parts():
    return [(name, import_module(f'Frontier.{name}')) for name in PARTS]


def settler_of(land, user, helper=False):
    """helper: only for tests of older towns. Nobody gets a free town helper any more (hire.py), and the join deed says so."""
    settler = Settler.objects.filter(land=land, user=user).first()
    if settler is None:
        from .wharf import home_of
        data = {'home': home_of(user), 'helper': helper}
        with take_turn(land, deed=('join', data)) as turn:
            # Two requests of the same player can come at once.
            settler = Settler.objects.filter(land=land, user=user).first() or deeds.join(turn, data, user)
    return settler


def begin(land):
    """Set up a town whose coin and goods have arrived. Inside a turn of its own."""
    data = {}
    if land.rules.get('follows_reference'):
        from Quibery import bank
        data['quibery_rate'] = f'{bank.reference_rate(network=land.network_mode):f}'
    with take_turn(land, draws=draws.look(land), deed=('begin', data)) as turn:
        deeds.begin(turn, data)


def tick(turn):
    if turn.land.status != Land.STATUS_OPEN:
        return
    for _name, part in parts():
        if hasattr(part, 'tick'):
            part.tick(turn)


def pass_time(land):
    """Let time catch up, whoever looks. Returns the turn."""
    uptime.ensure()
    if land.status == Land.STATUS_OPEN and land.rules.get('follows_reference'):
        from Quibery import bank
        bank.town_catch_up(land)
    with take_turn(land, draws=draws.look(land), deed=('tick', {})) as turn:
        tick(turn)
    return turn


def time_of(land):
    uptime.ensure()
    return clock.now(land)


def look(land, user=None):
    """Let time catch up, and show the town."""
    uptime.ensure()
    settler = settler_of(land, user) if user is not None and user.is_authenticated and land.status == Land.STATUS_OPEN else None
    if settler is None and user is not None and user.is_authenticated:
        settler = Settler.objects.filter(land=land, user=user).first()
    turn = pass_time(land)
    with take_turn(land, settler, turn.now, draws=turn.draws) as turn:
        return _state(turn)


def do_act(turn, data):
    """What a player asked for. Returns the result."""
    do = next((part.ACTIONS[data['do']] for _part, part in parts() if data['do'] in part.ACTIONS), None)
    if do is None or turn.settler is None:
        raise TownError('That is not something you can do here.')
    if turn.land.status != Land.STATUS_OPEN:
        raise TownError('This town is paused. What you have here is safe.')
    if data['do'] not in daycare.BEFORE_START:
        hire.check_started(turn)
    result = do(turn, data) or {}
    turn.finish()
    if turn.repaid.get(turn.settler.pk):
        result['to_loans'] = plain(turn.repaid[turn.settler.pk])
    return result


def act(land, user, name, data):
    """Do one thing. Returns what the screen gets: the state after it, with `result`."""
    if not any(name in part.ACTIONS for _part, part in parts()):
        raise TownError('That is not something you can do here.')
    if land.status == Land.STATUS_OPEN:
        settler = settler_of(land, user)
    else:
        raise TownError('This town is paused. What you have here is safe.')
    # What time did stays, also when the thing itself is refused.
    turn = pass_time(land)
    adds = next((part.ADDS.get(name, {}) for _name, part in parts() if hasattr(part, 'ADDS')), {})
    asked = deeds.as_read({**{field: value for field, value in data.items() if field != 'key'}, **adds, 'do': name})
    with take_turn(land, settler, turn.now, draws=turn.draws, deed=('act', asked)) as turn:
        key = str(data.get('key') or '')[:40]
        if not key or key != turn.settler.last_key:
            result = do_act(turn, asked)
            with deeds.aside(turn):
                Settler.objects.filter(pk=settler.pk).update(last_key=key, last_result=result, seen_at=timezone.now())
        else:
            # The same thing sent again, because its answer got lost.
            result = turn.settler.last_result
        # As it is after that.
        turn.settler.refresh_from_db()
        return {**_state(turn), 'result': result}


def _state(turn):
    land, settler = turn.land, turn.settler
    return {
        'title': land.title,
        'is_open': land.status == Land.STATUS_OPEN,
        'wares': {unit: {'name': ware.name, 'asset': ware.asset} for unit, ware in land.cargo.items()},
        'me': None if settler is None else {
            'id': settler.pk,
            'purse': {unit: plain(turn.balance(settler.owner, unit)) for unit in land.cargo},
            'residents': residents.show_all(turn),
            'notes': settler.notes,
        },
        **{name: part.state(turn) for name, part in parts()},
    }
