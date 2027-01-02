"""What the tests of every part start from: an open town without a network behind it, and players with grown quibs."""
import json
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from itertools import count
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import TestCase

from Chain.models import ChainAction
from Quibloom import draw, places
from Quibloom.care import baby_of
from Quibloom.models import Garden, Keeper, Quib
from Wallet.models import UserWallet, WalletAddress

from . import clock, deeds, draws, options, play, residents, specialty, turn as turns
from .models import CARGO, COIN, GOODS, Deed, Land, Line, Resident, Settler, Ware

SATS = turns.SATS
START = 2_000_000_000
SUPPLY = {COIN: 1_000_000, **dict.fromkeys(GOODS, 10_000_000)}
_numbers = count(1)
BLOCK = 60


def block_hash(height):
    return sha256(f'block {height}'.encode()).hexdigest()


class Touched:
    """Notices what a test changes behind the back of the game. Then its record can't come out."""

    def __init__(self):
        self.sql, self.is_done = '', False

    def __call__(self, execute, sql, params, many, context):
        found = deeds._WRITES.match(sql)
        if found and found[1] not in {*deeds.NOT_THE_TOWN, 'land', 'ware'} and turns.clock._standing.get() is None and not self.is_done:
            self.sql = self.sql or sql
        return execute(sql, params, many, context)


@deeds.deed('test_give')
def _give(turn, data):
    for unit, sats in sorted(data.items()):
        turn.arrive(turn.me, unit, sats)
    turn.note('arrived')


@deeds.deed('test_quib')
def _quib(turn, data):
    from . import hire
    deeds.add_quib(data['quib'])
    resident = Resident.objects.create(
        land=turn.land, settler=turn.settler, quib_id=data['quib']['id'], status=Resident.HERE, power=data['power'], talent=data['talent'])
    hire.grown_arrived(turn, resident)
    return resident


@deeds.deed('test_state')
def _state(turn, data):
    """What a shortcut of a test left behind, put in place as it was. Only tests write this deed, see shortcut_deeds()."""
    from Wallet.models import WalletAddress
    land = Land.objects.get(pk=turn.land.pk)
    with connection.cursor() as cursor:
        for model in deeds.tables():
            if model is not Land:
                cursor.execute(f'DELETE FROM "{model._meta.db_table}"')
    for model in deeds.tables():
        rows = data['town'].get(model._meta.model_name, [])
        made = [model(**{field.attname: field.to_python(row[field.attname]) for field in model._meta.concrete_fields if field.attname in row}) for row in rows]
        for one in made:
            if model is Land:
                one.pot_id = land.pot_id if WalletAddress.objects.filter(pk=land.pot_id).exists() else one.pot_id
                one.created_by_id = land.created_by_id
            elif model is Settler:
                deeds._nobody(one.pk)
                one.user_id = one.pk
        if model is Land:
            for one in made:
                Land.objects.filter(pk=one.pk).update(**{
                    field.attname: getattr(one, field.attname) for field in Land._meta.concrete_fields
                    if field.attname in data['town']['land'][0] and not field.primary_key})
            continue
        model.objects.bulk_create(made)
    with connection.cursor() as cursor:
        for name, seq in data['numbers'].items():
            cursor.execute('UPDATE sqlite_sequence SET seq = %s WHERE name = %s', [seq, name])
            if not cursor.rowcount:
                cursor.execute('INSERT INTO sqlite_sequence (name, seq) VALUES (%s, %s)', [name, seq])


# ---------- What a test makes up ----------
# Some tests make up what the game would work out, such as prices or the weather, to count with round numbers. The rules then can't
# come to the same answers when the record is done again. So each made-up answer is kept with the deed of the turn that asked for it,
# in the order it was asked, and the check of the record gets the same answers back in the same turn. Then those tests are checked too.

_tape = ContextVar('frontier_made_up', default=None)


class _Tape:
    def __init__(self, playing=None):
        self.said, self.playing = [], playing


class Tapes:
    """The made-up answers of one test: (land id, deed number) -> answers. queue: what the turns of the deed that is done again get."""

    def __init__(self):
        # last_tick: what the last tick of the test was told. An act begins with a tick of its own (play.pass_time()), which writes
        # nothing when nothing was due; when the act is done again, that tick has to get the same answers, or it finds something due.
        self.by_deed, self.queue, self.last_tick = {}, None, []

    def recording(self, recording):
        """Around deeds.recording(): each turn keeps what it was told."""
        @contextmanager
        def taped(turn, deed):
            if turn.is_replay and self.queue is not None:
                if self.queue:
                    playing = self.queue.pop(0)
                    playing = None if playing is None else list(playing)
                else:  # a turn inside a turn goes on with the answers of the one around it
                    outer = _tape.get()
                    playing = outer.playing if outer else None
                tape = _Tape(playing)
            else:
                tape = _Tape()
            token = _tape.set(tape)
            try:
                with recording(turn, deed):
                    yield
            finally:
                _tape.reset(token)
                if not turn.is_replay and deed and deed[0] == 'tick':
                    self.last_tick = tape.said
        return taped

    def written(self, land, deed):
        tape = _tape.get()
        if tape is not None and tape.playing is None and deed is not None:
            before = self.last_tick if json.loads(deed.body).get('what') == 'act' else None
            self.by_deed[land.pk, deed.number] = (tape.said, before)

    def replaying(self, land, number, body):
        """Before deed number is done again. An act begins with a tick of its own that may not write anything."""
        said, before = self.by_deed.get((land.pk, number), ([], None))
        self.queue = ([before or []] if json.loads(body).get('what') == 'act' else []) + [said]


def made_up(function):
    """function, for patch(): what it answers is kept with the deed that asked, and given again when the record is checked.
    tearDown() checks the record, so the patch has to last until then: start it in setUp() or with make_up(), not in a with block."""
    def answer(*args, **kwargs):
        tape = _tape.get()
        if tape is not None and tape.playing:
            return tape.playing.pop(0)
        value = function(*args, **kwargs)
        if tape is not None and tape.playing is None:
            tape.said.append(value)
        return value
    return answer


def _from_a_test():
    """Whether the turn that is being written down was started by a test itself, not by the game."""
    frame, seen = sys._getframe(), False
    while frame:
        name = frame.f_code.co_filename
        if frame.f_code.co_name == 'take_turn' and name.endswith('turn.py'):
            seen = True
        elif seen and not name.endswith('contextlib.py'):
            return '/tests/' in name.replace('\\', '/')
        frame = frame.f_back
    return False


def shortcut_deeds(write, tapes=None):
    """deeds._write for tests. A test that changes the town in a turn of its own, as a shortcut, leaves a deed that no rule can do
    again. Then the whole record of that test could not be checked. So such a turn is written as the town that it left behind instead.
    A turn that the game itself starts without saying what it is still stays 'unnamed', so that the check below finds it."""
    def written(land, last, body):
        if body.get('what') == 'unnamed' and _from_a_test():
            body = {**body, 'what': 'test_state', 'data': {'town': deeds.snapshot(land), 'numbers': deeds._sequences()}, 'result': deeds.digest(deeds.pack([]))}
        deed = write(land, last, body)
        if tapes is not None:
            tapes.written(land, deed)
        return deed
    return written


def check_record(case, land, tapes=None):
    """Do everything that was written down again, in an empty town, and compare everything. tapes: what the test made up."""
    texts = list(Deed.objects.filter(land=land).order_by('number').values_list('body', 'digest'))
    after = deeds.snapshot(land)
    with transaction.atomic():
        with connection.cursor() as cursor:
            for model in deeds.apps.get_app_config('Frontier').get_models():
                cursor.execute(f'DELETE FROM "{model._meta.db_table}"')
        town = deeds.Replay(texts[0][0])
        try:
            for number, (body, _digest) in enumerate(texts[1:], 2):
                if tapes is not None:
                    tapes.replaying(land, number, body)
                town.do(body, number, texts[number - 2][1])
        finally:
            if tapes is not None:
                tapes.queue = None
        found = deeds.snapshot(town.land)
        transaction.set_rollback(True)
    for table, rows in after.items():
        case.assertEqual(found[table], rows, table)


class TownCase(TestCase):
    """self.land is open, and time only passes with self.wait()."""

    # Round numbers to count with, and a town that buys nothing by itself. test_numbers.py has the real ones.
    USUAL = {
        'gather_berry': '1.2', 'gather_timber': '0.5', 'gather_crystal': '0.1', 'wage_percent': '0.3', 'scout_percent': '0.1', 'council_percent': '0.5',
        'pledge_percent': 50, 'town_buys': 0, 'quib_worth_common': 100, 'quib_worth_uncommon': 200, 'quib_worth_rare': 500, 'quib_worth_epic': 1500,
        'quib_worth_ultra': 5000, 'rune_berry': 200, 'rune_timber': 80, 'rune_crystal': 20, 'build_timber': 200, 'build_crystal': 50, 'build_coin': 20,
        # Players start at once, as in towns from before. test_hire.py has the other way.
        'start_grown': False,
        # The wild gives as much of each good as the rules say. test_specialty.py has the other way.
        'rich_good': 'none', 'poor_good': 'none',
        # No taxes, as in towns from before. test_taxes.py has them.
        'taxes': False,
        # All fees go to the chest, as in towns from before. test_burning.py has the other way.
        'fee_burn_percent': 0,
        # Older-town fixtures keep the original services free of local coin fees.
        'food_service_percent': 0, 'repair_service_percent': 0, 'daycare_coin_service': 0,
        # No town quibs, and all opening coins in the chest. test_civic.py has the other way.
        'town_quibs': False, 'civic_fund': 0,
        # No land, as in towns from before. test_land.py has it.
        'land': False,
    }
    CHOSEN = {}  # options that differ from those
    # Whether all that happens follows from the rules. A test that makes up prices or weather does that with make_up(), so that its record
    # still comes out. Off only where a test changes the rules of a town behind its back.
    is_real = True

    def setUp(self):
        self.time = START
        self.touched = Touched()
        self.tapes = Tapes()
        for target, value in (
            ('Frontier.clock.now', lambda land: self.time), ('Quibloom.uptime.ensure', lambda: None), ('Frontier.draws.look', self.draws),
            ('Frontier.deeds._write', shortcut_deeds(deeds._write, self.tapes)),
            ('Frontier.deeds.recording', self.tapes.recording(deeds.recording)),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        wrapper = connection.execute_wrapper(self.touched)
        wrapper.__enter__()
        self.addCleanup(wrapper.__exit__, None, None, None)
        self.land = self.open_land()

    def make_up(self, target, function):
        """Patch target with function, as a test that counts with made-up prices or weather does. See made_up()."""
        patcher = patch(target, made_up(function))
        patcher.start()
        self.addCleanup(patcher.stop)

    def draws(self, land):
        """A block a minute."""
        tip = self.time // BLOCK
        return draws.Draws(tip, {height: block_hash(height) for height in draws.waiting(land) if height + draws.DEPTH <= tip})

    def open_land(self, **chosen):
        number = next(_numbers)
        admin = get_user_model().objects.create_user(f'admin{number}', password='x')
        wallet = UserWallet.objects.create(user=admin, entropy='x')
        pot = WalletAddress.objects.create(wallet=wallet, network_mode='testnet', address=f'pot{number}', wif='x', account=0, index=0)
        names = {COIN: 'Spark', **{good: good.capitalize() for good in GOODS}}
        assets = {unit: f'ROOT/{name.upper()}{number}' for unit, name in names.items()}
        values = options.to_json(options.read({**self.USUAL, **self.CHOSEN, **chosen}, as_before=True))
        land = Land.objects.create(
            network_mode='testnet', title=f'Town {number}', pot=pot, created_by=admin, status=Land.STATUS_OPEN,
            options=specialty.settle(values, specialty.seed_of(f'Town {number}', list(assets.values()))),
        )
        for unit, name in names.items():
            Ware.objects.create(land=land, unit=unit, asset=assets[unit], name=name, amount_sats=SUPPLY[unit] * SATS)
        data = {'wares': {unit: amount * SATS for unit, amount in SUPPLY.items()}}
        with turns.take_turn(land, deed=('opened', data)) as turn:
            deeds.opened(turn, data)
        play.begin(land)
        return Land.objects.get(pk=land.pk)

    def player(self, name=None, land=None, helper=False, **purse):
        """A Settler with what is in purse, such as coin=100. Without the free helper unless asked."""
        name = name or f'player{next(_numbers)}'
        user = get_user_model().objects.create_user(name, f'{name}@example.com', 'x')
        settler = play.settler_of(land or self.land, user, helper)
        if purse:
            self.give(settler, **purse)
        return settler

    def give(self, settler, **purse):
        data = {unit: int(amount * SATS) for unit, amount in purse.items()}
        with turns.take_turn(settler.land, settler, deed=('test_give', data)) as turn:
            _give(turn, data)

    def quib(self, settler, rarity=0, form='solquib', power=10_000):
        """A grown quib that lives in the town, without a network behind it."""
        number = next(_numbers)
        garden = Garden.objects.first() or Garden.objects.create(
            network_mode='testnet', title='Garden', coin='SPARK', coin_name='Spark', units=0, options={}, rules_hash='',
            pot=settler.land.pot, created_by=settler.user, open_action=ChainAction.objects.create(
                user=settler.user, network_mode='testnet', kind='test', summary='', txid=f'tx{number}', signed_tx=''),
        )
        keeper = Keeper.objects.get_or_create(garden=garden, user=settler.user)[0]
        chances = [100 if level == rarity else 0 for level in range(5)]
        for salt in count():
            _level, traits = draw.draw(f'{number}-{salt}'.rjust(64, '0'), 'word', f'ROOT#QUIB-{number:08X}', chances, 0, illustration=True)
            if traits['kind'] == baby_of(form):
                break
        quib = Quib.objects.create(
            garden=garden, keeper=keeper, status=Quib.STATUS_OUT, secret=f'{number}-{salt}'.rjust(64, '0'), commitment=f'{number:064x}',
            word='word', rarity=rarity, traits=traits, looks_key=draw.looks_key(traits), asset=f'ROOT#QUIB-{number:08X}',
            vault=settler.land.pot, pet={'stage': 2, 'form': form},
        )
        data = {'quib': deeds.quib_facts(quib), 'power': power, 'talent': residents.talent_of(quib)}
        with turns.take_turn(settler.land, settler, deed=('test_quib', data)) as turn:
            return _quib(turn, data)

    def wait(self, seconds, land=None):
        """Let time pass, and what is due happen."""
        self.time += int(seconds)
        play.pass_time(land or self.land)

    def do(self, settler, what, /, **data):
        """What the browser would send. Returns the state after it, with result."""
        return play.act(settler.land, settler.user, what, data)

    def see(self, settler=None):
        return play.look(self.land, settler and settler.user)

    def has(self, owner, unit=COIN):
        """In satoshis. owner: a Settler or a name such as 'chest'."""
        owner = owner.owner if isinstance(owner, Settler) else owner
        with turns.take_turn(self.land) as turn:
            return turn.balance(owner, unit)

    def tearDown(self):
        """Whatever a test did, nothing appeared or vanished, and no quib is in two places (Quibloom/places.py)."""
        self.assertEqual(places.in_two_places(), {}, 'A quib is in two places at once.')
        for land in Land.objects.all():
            expected = dict.fromkeys(CARGO, 0)
            for source, target, unit, sats in Line.objects.filter(land=land, unit__in=CARGO).values_list('source', 'target', 'unit', 'sats'):
                expected[unit] += sats * (not source) - sats * (not target)
            self.assertEqual(turns.totals(land), expected)
            self.assertFalse(
                Deed.objects.filter(land=land, body__contains='"what":"unnamed"').exists(),
                'The game changed something in a turn that does not say what it was, so no other site can do it again.')
            if self.touched.sql or not self.is_real:
                continue
            self.touched.is_done = True
            check_record(self, land, self.tapes)


assert clock  # patched above
