"""A town with made-up players and no network, that runs the game's own rules as fast as a computer allows.

Nothing about the rules is copied here: every action goes through Frontier's own code, as if the browser had sent it. Only what
costs time and says nothing about the economy is left out: the record of deeds, the events, and what a screen would show.

    with World(seed=1, options={'gather_berry': '0.4'}) as world:
        anna = world.player(coin=100)
        world.quib(anna)
        world.wait(3600)
        world.act(anna, 'trade', good='berry', side='buy', amount='5', least='0.00000001')
"""
import os
import sqlite3
import sys
import tempfile
from collections import defaultdict
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from random import Random
from types import SimpleNamespace
from unittest.mock import patch

TOME = Path(__file__).resolve().parents[2] / 'Tome'


def start_django():
    """In memory, and never with the database of the site."""
    import django
    from django.conf import settings
    if settings.configured:
        return
    sys.path.insert(0, str(TOME))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'Tome.settings')
    os.environ.setdefault('DJANGO_DEBUG', 'True')
    settings.DATABASES['default'].update(NAME=':memory:')
    settings.DEBUG = False
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
    django.setup()
    _make_tables()


def _make_tables():
    """The migrations take half a minute, so an empty database is kept until one of them changes."""
    from django.core.management import call_command
    from django.db import connection
    key = sha256()
    for path in sorted(TOME.glob('*/migrations/*.py')):
        key.update(path.name.encode() + path.read_bytes())
    kept = Path(tempfile.gettempdir()) / f'quib-economy-{key.hexdigest()[:16]}.sqlite3'
    connection.ensure_connection()
    if kept.exists():
        with closing(sqlite3.connect(kept)) as source:
            source.backup(connection.connection)
        return
    call_command('migrate', verbosity=0, interactive=False)
    making = kept.with_suffix(f'.{os.getpid()}')
    with closing(sqlite3.connect(making)) as target:
        connection.connection.backup(target)
    making.replace(kept)


start_django()

from django.db import IntegrityError, connection, transaction  # noqa: E402

from Frontier import draws, play, turn as turns  # noqa: E402
from Frontier.models import COIN, GOODS, Account, Resident  # noqa: E402
from Frontier.testing import TownCase  # noqa: E402
from Quibloom.care import EVOLVED_FORMS  # noqa: E402

SATS = turns.SATS
MINUTE, HOUR, DAY = 60, 3600, 86_400
TownError = turns.TownError
FORMS = sorted(EVOLVED_FORMS)
# What a Quibloom game with the usual options draws: chance in percent, and the least and most that such a quib earns.
RARITY = ((55, 50, 70), (25, 60, 110), (13, 100, 200), (6, 150, 300), (1, 250, 500))


def kind_of(owner):
    """'settler:12' -> 'settler'. For adding up what flows where."""
    return owner.partition(':')[0] or 'outside'


@contextmanager
def _no_record(turn, _deed):
    turn.watch = SimpleNamespace(is_off=False, has_written=True)
    yield


class World(TownCase):
    is_real = False
    USUAL = {}  # the defaults of the game

    def __init__(self, seed=1, options=None, supply=None):
        super().__init__('look_at_nothing')
        self.random, self.seed, self.CHOSEN, self.supply = Random(seed), seed, options or {}, supply or {}
        # (kind of event, from, to, unit) -> satoshis, of all that ever moved. And what each player got or gave, by kind of event.
        self.flows, self.of_player = defaultdict(int), defaultdict(int)
        self.refused = defaultdict(int)
        self.happened = defaultdict(int)  # kind of event -> how often

    def look_at_nothing(self):
        pass

    def __enter__(self):
        self._undo = transaction.atomic()
        self._undo.__enter__()
        for patcher in (
            patch('Frontier.deeds.recording', _no_record), patch('Frontier.turn.Turn.note', self._noted()),
            patch.dict('Frontier.testing.SUPPLY', self.supply),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.setUp()
        self.start = self.time
        return self

    def __exit__(self, *_problem):
        self.doCleanups()
        transaction.set_rollback(True)
        self._undo.__exit__(None, None, None)

    def _noted(self):
        world = self

        def note(turn, kind, settler='', **data):
            whose = turn.settler if settler == '' else settler
            world.happened[kind] += 1
            for source, target, unit, sats in turn._lines:
                world.flows[kind, kind_of(source), kind_of(target), unit] += sats
                for owner, sign in ((source, -1), (target, 1)):
                    if owner.startswith('settler:'):
                        world.of_player[int(owner[8:]), kind, unit] += sign * sats
            turn._lines = []
            turn.happened.append((kind, whose and whose.pk, data))
            return SimpleNamespace(pk=0, id=0, settler_id=whose and whose.pk, kind=kind, data=data)
        return note

    def draws(self, land):
        """A block a minute, different in each world."""
        tip = self.time // MINUTE
        return draws.Draws(tip, {
            height: sha256(f'{self.seed} {height}'.encode()).hexdigest() for height in draws.waiting(land) if height + draws.DEPTH <= tip})

    @property
    def day(self):
        return (self.time - self.start) / DAY

    def wait(self, seconds, land=None):
        """Let time pass, in steps of at most an hour, as the job of the site does."""
        until = self.time + int(seconds)
        while self.time < until:
            self.time = min(until, self.time + HOUR)
            with turns.take_turn(self.land, now=self.time, draws=self.draws(self.land), deed=('tick', {})) as turn:
                play.tick(turn)

    def act(self, settler, what, /, **data):
        """What a player does. Raises TownError as the game would. Call wait() before when time should have passed."""
        with turns.take_turn(self.land, settler, self.time, draws=self.draws(self.land), deed=('act', {})) as turn:
            return play.do_act(turn, {**data, 'do': what})

    def tries(self, settler, what, /, **data):
        """The same, but None when the game refuses. world.refused says how often and why."""
        try:
            return self.act(settler, what, **data)
        except TownError as exc:
            self.refused[what, str(exc)[:60]] += 1
            return None

    @contextmanager
    def reading(self, settler=None):
        """A turn that only looks."""
        with turns.take_turn(self.land, settler, self.time, draws=self.draws(self.land)) as turn:
            yield turn

    def newcomer(self, quibs=0, helper=True, **purse):
        """A player with quibs as Quibloom draws them."""
        one = self.player(helper=helper, **purse)
        for _ in range(quibs):
            self.random_quib(one)
        return one

    def random_quib(self, settler):
        roll, rarity = self.random.random() * 100, 0
        while roll >= RARITY[rarity][0] and rarity < 4:
            roll -= RARITY[rarity][0]
            rarity += 1
        _chance, low, high = RARITY[rarity]
        luck = max(self.random.random() for _ in range(rarity + 1))
        power = int(100 * (low + (high - low) * luck))
        while True:
            try:
                with transaction.atomic():
                    return self.quib(settler, rarity=rarity, form=self.random.choice(FORMS), power=power)
            except IntegrityError:  # two that look the same
                continue

    def take_out(self, settler, unit, sats):
        """To a wallet, without the network."""
        with turns.take_turn(self.land, settler, self.time, deed=('out', {})) as turn:
            turn.depart(turn.me, unit, sats)
            turn.note('out')

    # What there is

    def accounts(self):
        """owner -> unit -> satoshis, of everything."""
        found = defaultdict(dict)
        for owner, unit, sats in Account.objects.filter(land=self.land, sats__gt=0).values_list('owner', 'unit', 'sats'):
            found[owner][unit] = sats
        return found

    def price(self, good):
        from Frontier import market
        return float(market.spot(self.land, good))

    def check(self):
        """Every coin and good is somewhere: what the accounts have is what ever came in, less what went out."""
        came = dict.fromkeys((COIN, *GOODS), 0)
        has = {unit: sats for unit, sats in turns.totals(self.land).items() if unit in came}
        for (_kind, source, target, unit), sats in self.flows.items():
            if unit in came:
                came[unit] += sats * (source == 'outside') - sats * (target == 'outside')
        assert has == came, (has, came)


__all__ = ['World', 'TownError', 'SATS', 'MINUTE', 'HOUR', 'DAY', 'COIN', 'GOODS', 'Resident', 'connection']
