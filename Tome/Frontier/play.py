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

from . import residents
from .models import Land, Settler
from .turn import TownError, plain, take_turn

PARTS = ('work', 'build', 'market', 'granary', 'lodge', 'watch', 'voyages', 'guilds')


def parts():
    return [(name, import_module(f'Frontier.{name}')) for name in PARTS]


def settler_of(land, user):
    settler, is_new = Settler.objects.get_or_create(land=land, user=user)
    if is_new and land.rules['helper_power']:
        residents.add_helper(settler)
    return settler


def begin(land):
    """Set up a town whose coin and goods have arrived. Inside a turn of its own."""
    with take_turn(land) as turn:
        for _name, part in parts():
            if hasattr(part, 'begin'):
                part.begin(turn)


def tick(turn):
    if turn.land.status != Land.STATUS_OPEN:
        return
    for _name, part in parts():
        if hasattr(part, 'tick'):
            part.tick(turn)


def look(land, user=None):
    """Let time catch up, and show the town."""
    uptime.ensure()
    settler = settler_of(land, user) if user is not None and user.is_authenticated and land.status == Land.STATUS_OPEN else None
    if settler is None and user is not None and user.is_authenticated:
        settler = Settler.objects.filter(land=land, user=user).first()
    with take_turn(land, settler) as turn:
        tick(turn)
        return _state(turn)


def act(land, user, name, data):
    """Do one thing. Returns what the screen gets: the state after it, with `result`."""
    uptime.ensure()
    do = next((part.ACTIONS[name] for _part, part in parts() if name in part.ACTIONS), None)
    if do is None:
        raise TownError('That is not something you can do here.')
    if land.status == Land.STATUS_OPEN:
        settler = settler_of(land, user)
    else:
        raise TownError('This town is paused. What you have here is safe.')
    # What time did stays, also when the thing itself is refused.
    with take_turn(land) as turn:
        tick(turn)
    with take_turn(land, settler) as turn:
        if turn.land.status != Land.STATUS_OPEN:
            raise TownError('This town is paused. What you have here is safe.')
        key = str(data.get('key') or '')[:40]
        if not key or key != turn.settler.last_key:
            result = do(turn, data) or {}
            turn.finish()
            if turn.repaid.get(settler.pk):
                result['to_loans'] = plain(turn.repaid[settler.pk])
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
        'wares': {unit: {'name': ware.name, 'asset': ware.asset} for unit, ware in land.wares.items()},
        'me': None if settler is None else {
            'id': settler.pk,
            'purse': {unit: plain(turn.balance(settler.owner, unit)) for unit in land.wares},
            'residents': residents.show_all(turn),
            'notes': settler.notes,
        },
        **{name: part.state(turn) for name, part in parts()},
    }
