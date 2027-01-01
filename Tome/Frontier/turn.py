"""One thing that happens in a town, and the only way in which anything changes hands there.

    with take_turn(land, settler) as turn:
        turn.move(turn.me, 'stall:berry', BERRY, sats)
        turn.note('swap', good='berry')

A turn holds the write lock of the town, so nothing can happen in between. Never ask the network anything during one.
Everything is undone when something in it raises.

Owners:
    settler:ID   a player                       wild        goods that nobody has found yet, from which harvests come
    chest        the coins of the town, from which wages and bonuses come
    wages        coins that guards have earned and not collected yet
    trip:ID      the harvest that a Resident is bringing home
    stall:GOOD   what lies in a stall           granary     coins that were saved and are not lent out
    bonus:GOOD   coins that the owners of a stall get over the next days
    pledge:ID    goods given as security for a Loan
    term:ID      a Certificate, with all of its interest
    bond:ID      coins behind a price Report    voyage:ID   what was put into a Voyage
    guild:ID     the treasury of a Guild        banner:ID   coins locked for a region
    treasury     taxes, until the budget shares them out (taxes.py)    fund:LINE   what a line of the budget has to spend
                 Land tax, transfer tax and what the town gets for its plots go there too (land.py)
    insurance    the pool of storm insurance, only premiums fill it (insurance.py)
    dues:PLACE   the part of the fees for whoever holds the region: berry, timber, crystal, lodge, harbour, night
    tips         the tip jar of the night district     shift_pay   tips that quibs on a night shift earned, not paid yet
    wrecks       what expeditions lost, from which later treasures come
    craft:ID     the EVR and the goods for a Craft of an artisan

Shares start with '~' and only exist here: '~stall:GOOD' and '~granary'. They can be made and unmade.
"""
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from . import clock, deeds
from .draws import NONE
from .models import CARGO, COIN, Account, Event, Land, Line, Settler

SATS = 100_000_000
MOST = 21_000_000_000 * SATS


class TownError(Exception):
    """It did not happen. The message is for the player."""


def plain(sats):
    """Satoshis as text for people and for JSON, such as '12.5'."""
    return f'{(Decimal(int(sats)) / SATS).normalize():f}'


def read_sats(value, what='The amount'):
    """What somebody typed, in satoshis. Always above 0."""
    try:
        amount = Decimal(str(value)[:40].strip())
    except InvalidOperation as exc:
        raise TownError(f'{what} must be a number.') from exc
    if not amount.is_finite() or amount <= 0:
        raise TownError(f'{what} must be more than zero.')
    if amount > MOST // SATS:
        raise TownError(f'{what} is too large.')
    if amount * SATS != int(amount * SATS):
        raise TownError(f'{what} can have at most 8 decimal places.')
    return int(amount * SATS)


def read_number(value, problem):
    """A whole number above 0 that came as JSON, where a browser may have made 3 into 3.0. Raises TownError(problem)."""
    if type(value) not in (int, float) or not 0 < value < 2 ** 53 or value != int(value):
        raise TownError(problem)
    return int(value)


def lock(land):
    """Take the write lock, and return the town as it is now. Inside a transaction, before anything is read."""
    Land.objects.filter(pk=land.pk).update(updated_at=timezone.now())
    return Land.objects.select_related('pot').get(pk=land.pk)


def _now(land):
    """Never before the last thing that happened: a command's clock can be a minute behind the one of the site, and statements need the order."""
    return max(clock.now(land), _last(land))


def _last(land):
    return Event.objects.filter(land=land).order_by('-id').values_list('at', flat=True).first() or 0


@contextmanager
def take_turn(land, settler=None, now=None, *, draws=NONE, deed=None, is_replay=False):
    """settler: whose turn it is, or None for what time does. now: only for turns that belong together, replays and tests.

    draws: what draws.look() found before. deed: (what, data) for the record, see deeds.py. Every turn that changes something has one.
    """
    with transaction.atomic():
        land = lock(land)
        at = _now(land) if now is None else now if is_replay else max(now, _last(land))
        turn = Turn(land, settler and Settler.objects.select_related('user').get(pk=settler.pk), at, draws, is_replay)
        with deeds.recording(turn, deed), clock.standing(at):
            yield turn
            turn.finish()


class Turn:
    def __init__(self, land, settler, now, draws=NONE, is_replay=False):
        self.land, self.settler, self.now, self.draws, self.is_replay = land, settler, now, draws, is_replay
        self._lines = []
        self.happened = []  # everything that was noted, for the record
        self.earned, self.repaid = {}, {}  # Settler id -> satoshis
        self.taxed = {}  # Settler id -> satoshis of what they earned that is income, see taxes.py

    @property
    def me(self):
        return self.settler.owner

    @property
    def rules(self):
        return self.land.rules

    def balance(self, owner, unit=COIN):
        return Account.objects.filter(land=self.land, owner=owner, unit=unit).values_list('sats', flat=True).first() or 0

    def move(self, source, target, unit, sats):
        """0 does nothing. Raises TownError when the source has too little."""
        self._check(unit, sats)
        if not sats or source == target:
            return
        self._add(source, unit, -sats)
        self._add(target, unit, sats)
        self._lines.append((source, target, unit, sats))

    def arrive(self, target, unit, sats):
        """Coins or goods that came from the network. Only wharf.py calls this, once for each shipment. Also makes shares."""
        self._check(unit, sats)
        if sats:
            self._add(target, unit, sats)
            self._lines.append(('', target, unit, sats))

    def depart(self, source, unit, sats):
        """The other way."""
        self._check(unit, sats)
        if sats:
            self._add(source, unit, -sats)
            self._lines.append((source, '', unit, sats))

    def earn(self, settler, sats, income=False):
        """Coins that a player got for something, after they moved. When the turn ends, they pay back what that player owes first.
        income: whether it is income for the income tax (taxes.py), which is taken before that."""
        if sats:
            self.earned[settler.pk] = self.earned.get(settler.pk, 0) + sats
            if income:
                self.taxed[settler.pk] = self.taxed.get(settler.pk, 0) + sats

    def note(self, kind, settler='', **data):
        """Write down what happened, with all that moved since the last note. settler: whose event it is, if not of whose turn it is."""
        event = Event.objects.create(
            land=self.land, settler=self.settler if settler == '' else settler, kind=kind, data=data, at=self.now,
        )
        Line.objects.bulk_create(
            Line(land=self.land, event=event, source=source, target=target, unit=unit, sats=sats)
            for source, target, unit, sats in self._lines
        )
        self.happened.append([kind, event.settler_id, data, self._lines])
        self._lines = []
        return event

    def finish(self):
        if self._lines:
            raise AssertionError('Something moved in this turn that no note tells of.')
        if self.taxed:
            from .taxes import take_income_tax
            take_income_tax(self)
        if self.earned:
            from .land import pay_arrears
            from .lodge import pay_debts
            pay_arrears(self)
            pay_debts(self)

    def _check(self, unit, sats):
        if type(sats) is not int or sats < 0:
            raise AssertionError(f'{sats!r} is not an amount in satoshis.')
        if unit not in CARGO and not unit.startswith('~'):
            raise AssertionError(f'{unit!r} is not a unit.')

    def _add(self, owner, unit, sats):
        account, _is_new = Account.objects.get_or_create(land=self.land, owner=owner, unit=unit)
        if account.sats + sats < 0:
            whose = 'You have' if self.settler and owner == self.settler.owner else 'There is'
            name = self.land.cargo[unit].name if unit in self.land.cargo else 'shares'
            raise TownError(f'{whose} only {plain(account.sats)} {name} here, and this takes {plain(-sats)}.')
        account.sats += sats
        account.save(update_fields=['sats'])


def totals(land):
    """unit -> all that the owners in a town have together: what should lie in its pot."""
    found = dict.fromkeys(CARGO, 0)
    for unit, sats in Account.objects.filter(land=land, unit__in=CARGO).values_list('unit', 'sats'):
        found[unit] += sats
    return found
