"""Town bonds: a town borrows coins from its players against the taxes that it will get, and the Quibery trades its bonds to steer the rate.

This is how real governments and central banks do it:

- **Selling a bond.** A player lends the town coins for 4, 13, 26 or 52 weeks. The coins go to its treasury, where the voted budget
  spends them. The bond pays a coupon each week and the face at the end, both from the treasury. What it pays a year is fixed on the
  day it is sold: the reference rate of the Quibery, a spread, a little more for a longer term, and more the closer the town is to
  the most that it may owe.
- **The most that a town may owe** on all of its bonds, coupons included, is a number of weeks of its taxes (the average of the last
  4 weeks). A young town, or one whose taxes fall, can't borrow much. Like a fiscal rule, it keeps a town from promising what its
  taxes can't pay.
- **Bonds are paid first.** What falls due comes out of the treasury before anything that players voted for: when a round of the
  budget ends, the coupons that fall due before the next one ends stay in the treasury, and a part of each face that grows with
  the time that has passed of its term, so that it is all there at the end (keep_back). When the treasury has
  too little, the rest is owed: it is paid as soon as taxes come in, oldest first, and the town sells no new bonds until it is
  paid. No coins are ever made for it.
- **The Quibery** holds a reserve in each town that admins fund. It never buys a bond from the town itself, only from players,
  like a central bank that may not finance its government. It always buys at the price that earns the reference rate and a band
  above it (or the bond's own rate where that is higher, so lending and selling to it at once gains nothing), and sells the bonds
  that it holds at the price that earns the band below it. Players trade bonds on the notice board
  at any price, but nobody sells for less than the Quibery pays or buys for more than it asks. So the reference rate steers what
  money costs in the town. It trades at most a part of its reserve a day, so one player can't empty it.
- **Proof of game.** Every step is a deed that the guards of the town do again. The reference rate enters the town as a deed of
  its own with where it came from (RateNote), so a Replay needs no setting from outside the record. A bond in a wallet is a unique
  asset whose metadata holds its terms and the record that they come from (bond_wharf.py).

Owners: 'treasury' (the taxes of the town), 'quibery' (the reserve of the Quibery here) and 'townbond:ID' (what fell due to a bond
while it was in a wallet).
"""
from decimal import Decimal, localcontext

from django.db.models import Sum

from . import deeds
from .clock import DAY, WEEK
from .models import COIN, BoardOffer, Line, RateNote, TownBond
from .options import COIN as COIN_AMOUNT, PERCENT, WHOLE, Option
from .turn import SATS, TownError, plain, read_number, read_sats, take_turn

GROUP = 'Town bonds'
TREASURY = 'treasury'
QUIBERY = 'quibery'
TERMS = (4, 13, 26, 52)
MOST_BONDS = 20
BP = 10_000
NEVER = 2 ** 62
# What comes into the treasury and is not a tax.
NOT_TAXES = ('bond_sold',)
TRADES = ('quibery_bought', 'quibery_sold')
RUNNING = (TownBond.HERE, TownBond.LEAVING, TownBond.OUT, TownBond.COMING)

OPTIONS = (
    Option('bond_limit_weeks', GROUP, 'Most that the town may owe on bonds, in weeks of its taxes', WHOLE, 26, 0, 520, missing=0,
           help='What it owes on all bonds, coupons included, can be at most this many times its average weekly taxes of the last 4 weeks. '
                '0: this town sells no bonds.'),
    Option('bond_base_rate', GROUP, 'Reference rate until the Quibery sets one, a year', PERCENT, Decimal(4), 0, 50, places=2, missing=Decimal(0)),
    Option('bond_spread', GROUP, 'Interest above the reference rate, a year', PERCENT, Decimal(1), 0, 20, places=2, missing=Decimal(0)),
    Option('bond_term_premium', GROUP, 'More interest for each year that a bond runs', PERCENT, Decimal('0.5'), 0, 10, places=2, missing=Decimal(0)),
    Option('bond_risk', GROUP, 'More interest when the town owes all that it may', PERCENT, Decimal(4), 0, 50, places=2, missing=Decimal(0),
           help='In steps: at half of the most, half of this.'),
    Option('bond_least', GROUP, 'Smallest bond', COIN_AMOUNT, Decimal(10), Decimal('0.01'), Decimal(1_000_000_000), missing=Decimal(10)),
    Option('quibery_band', GROUP, 'How far from the reference rate the Quibery buys and sells bonds, a year', PERCENT, Decimal('0.5'), 0, 10,
           places=2, missing=Decimal(0), help='It buys at the price that earns the reference rate and this, and sells at the price that earns the '
                                              'reference rate less this. 0: the Quibery does not trade bonds here.'),
    Option('quibery_daily', GROUP, 'Most of its reserve that the Quibery trades a day', PERCENT, 5, 1, 100, missing=5,
           help='Counting the bonds that it holds at their face.'),
)


def is_on(rules):
    return rules['bond_limit_weeks'] > 0 and bool(rules['taxes'])




def _bp(percent):
    return int(percent * 100)


def _percent(bp):
    return f'{(Decimal(bp) / 100).normalize():f}'


# ---------- The reference rate ----------

def reference(turn):
    """Basis points a year: what the Quibery set, as the town has it in its record, or the option of the town until then."""
    note = RateNote.objects.filter(land=turn.land).first()
    return note.rate if note else _bp(turn.rules['bond_base_rate'])


def _source(turn):
    note = RateNote.objects.filter(land=turn.land).first()
    return note.source if note else {'kind': 'town_rules'}


@deeds.deed('reference_rate')
def _reference_rate(turn, data):
    rate, source = data['rate'], data['source']
    if type(rate) is not int or not 0 <= rate <= 100 * BP or not isinstance(source, dict):
        raise ValueError('That is not a rate.')
    RateNote.objects.create(land=turn.land, rate=rate, at=turn.now, source=source)
    turn.note('reference_rate', settler=None, rate=rate, source=source)


def note_rate(land, rate, source):
    """What the Quibery publishes, written into the record of a town. rate: basis points a year. source: where anybody can check it,
    such as {'kind': 'quibery', 'record': <digest>, 'cid': <metadata>}. Does nothing when the town has it already."""
    data = deeds.as_read({'rate': int(rate), 'source': source})
    last = RateNote.objects.filter(land=land).first()
    if last and last.rate == data['rate'] and last.source == data['source']:
        return
    with take_turn(land, deed=('reference_rate', data)) as turn:
        _reference_rate(turn, data)


def published_rate():
    """(basis points a year, source) that the Quibery has set, or None while it sets none. The Quibery central bank fills this in."""
    try:
        from Quibery import central
    except ImportError:
        return None
    found = getattr(central, 'reference_rate', lambda: None)()
    return found if found and type(found[0]) is int else None


def sync_rate(land):
    """Before time passes in a town (play.pass_time): take over a rate that the Quibery set since."""
    if not is_on(land.rules):
        return
    found = published_rate()
    if found is not None:
        note_rate(land, *found)


# ---------- What the town owes and can borrow ----------

def weekly_taxes(turn):
    """The average of what came into the treasury a week over the last 4 weeks, without what bonds brought."""
    found = Line.objects.filter(land=turn.land, target=TREASURY, unit=COIN, event__at__gt=turn.now - 4 * WEEK).exclude(source=TREASURY)
    return (found.exclude(event__kind__in=NOT_TAXES).aggregate(all=Sum('sats'))['all'] or 0) // 4


def left_to_pay(bond):
    """Everything that this bond will still get: what is owed now, the coupons to come and the face."""
    coming = bond.weeks - bond.due_count
    return bond.owed + bond.coupon * coming + (bond.face if coming else 0)


def owes(land):
    return sum(left_to_pay(bond) for bond in TownBond.objects.filter(land=land, status__in=RUNNING))


def is_late(land):
    return TownBond.objects.filter(land=land, status__in=RUNNING, owed__gt=0).exists()


def most(turn):
    return turn.rules['bond_limit_weeks'] * weekly_taxes(turn)


def coupon_of(face, rate):
    return face * rate * 7 // (365 * BP)


def rate_for(turn, weeks, owed_after, limit):
    """Basis points a year for a bond that is sold now."""
    rules = turn.rules
    share = min(BP, owed_after * BP // limit) if limit else BP
    return reference(turn) + _bp(rules['bond_spread']) + _bp(rules['bond_term_premium']) * weeks // 52 + _bp(rules['bond_risk']) * share // BP


def _most_face(turn, weeks, owed, limit):
    """The largest bond of this term that the town may sell now, counted at the highest rate that it can have."""
    room = limit - owed
    if room <= 0:
        return 0
    rate = rate_for(turn, weeks, limit, limit)
    return room * 365 * BP // (365 * BP + rate * 7 * weeks)


def _terms(turn):
    if not is_on(turn.rules) or is_late(turn.land):
        return []
    owed, limit = owes(turn.land), most(turn)
    found = []
    for weeks in TERMS:
        most_face = _most_face(turn, weeks, owed, limit)
        start = rate_for(turn, weeks, owed + most_face // 100, limit)
        found.append({'weeks': weeks, 'rate': _percent(start), 'most': plain(most_face)})
    return found


def buy_new(turn, data):
    """Lend the town coins: a new bond."""
    rules = turn.rules
    if not is_on(rules):
        raise TownError('This town sells no bonds.')
    weeks = data.get('weeks')
    if type(weeks) not in (int, float) or weeks not in TERMS:
        raise TownError('A bond runs for 4, 13, 26 or 52 weeks.')
    weeks, face = int(weeks), read_sats(data.get('amount'))
    if face < int(rules['bond_least'] * SATS):
        raise TownError(f'The smallest bond here is {plain(int(rules["bond_least"] * SATS))}.')
    if is_late(turn.land):
        raise TownError('The town is behind with what it owes on its bonds, so it sells no new ones until that is paid.')
    if turn.settler.bonds.filter(status__in=RUNNING).count() >= MOST_BONDS:
        raise TownError(f'You hold {MOST_BONDS} bonds already. That is the most.')
    owed, limit = owes(turn.land), most(turn)
    # Whether it fits is checked at the rate that it gets, which depends on what the town owes then.
    rate = rate_for(turn, weeks, owed + face, limit)
    coupon = coupon_of(face, rate)
    if owed + face + coupon * weeks > limit:
        most_face = _most_face(turn, weeks, owed, limit)
        raise TownError(f'The town may borrow at most {plain(most_face)} for that time right now.' if most_face else
                        'The town owes all that its taxes allow right now. It can sell bonds again when it has paid some back or its taxes grow.')
    if not coupon:
        raise TownError('That is too little to earn anything.')
    bond = TownBond.objects.create(
        land=turn.land, holder=turn.settler, lender=turn.settler, face=face, rate=rate, reference=reference(turn), coupon=coupon,
        weeks=weeks, began=turn.now, ends=turn.now + weeks * WEEK, next_due=turn.now + WEEK)
    turn.move(turn.me, TREASURY, COIN, face)
    turn.note('bond_sold', bond=bond.pk, face=face, rate=rate, weeks=weeks)
    return {'bond': bond.pk, 'lent': plain(face), 'rate': _percent(rate), 'coupon': plain(coupon)}


# ---------- Paying ----------

def _payee(bond):
    """(owner, Settler or None) of who gets what falls due now."""
    if bond.status == TownBond.HERE and bond.holder_id:
        return bond.holder.owner, bond.holder
    if bond.status == TownBond.HERE and bond.at_quibery:
        return QUIBERY, None
    return bond.owner, None


def _fall_due(turn, bond):
    """One payment falls due: it is owed until the treasury pays it."""
    bond.due_count += 1
    bond.owed += bond.coupon + (bond.face if bond.due_count == bond.weeks else 0)
    if bond.late_since is None:
        bond.late_since = bond.next_due
    bond.next_due = bond.began + (bond.due_count + 1) * WEEK if bond.due_count < bond.weeks else NEVER
    bond.save(update_fields=['due_count', 'owed', 'late_since', 'next_due'])


def _pay(turn, bond, sats):
    target, settler = _payee(bond)
    face_part = min(bond.owed, bond.face) if bond.due_count == bond.weeks else 0
    coupon_part = min(sats, bond.owed - face_part)
    turn.move(TREASURY, target, COIN, sats)
    if settler:
        turn.earn(settler, coupon_part)
    bond.owed -= sats
    if not bond.owed:
        bond.late_since = None
        if bond.due_count == bond.weeks and bond.status == TownBond.HERE:
            bond.status = TownBond.PAID
    bond.save(update_fields=['owed', 'late_since', 'status'])
    turn.note('bond_paid', settler=settler, bond=bond.pk, sats=sats, late=bond.owed)


def keep_back(turn, until):
    """What the treasury keeps for bonds when a round of the budget ends (taxes.py), and shares out only the rest: what is owed now, the
    coupons that fall due until `until`, and a sinking fund for each face that grows with the time that has passed of its term, so that
    the whole face is there when it falls due. What the town borrowed can still be spent, a little less each round."""
    found = 0
    for bond in TownBond.objects.filter(land=turn.land, status__in=RUNNING):
        found += bond.owed
        for number in range(bond.due_count + 1, bond.weeks + 1):
            if bond.began + number * WEEK > until:
                break
            found += bond.coupon
        if bond.due_count < bond.weeks:
            found += bond.face * min(until - bond.began, bond.ends - bond.began) // (bond.ends - bond.began)
    return found


def pay_owed(turn):
    """What the treasury has goes to what the town owes on bonds first, to what fell due first."""
    for bond in TownBond.objects.filter(land=turn.land, owed__gt=0).select_related('holder').order_by('late_since', 'id'):
        sats = min(bond.owed, turn.balance(TREASURY))
        if not sats:
            return
        _pay(turn, bond, sats)


def tick(turn):
    """Payments that fall due, each at its time, then all that the treasury can pay. Before the budget spends anything."""
    due = TownBond.objects.filter(land=turn.land, status__in=RUNNING, next_due__lte=turn.now)
    if not due.exists() and not TownBond.objects.filter(land=turn.land, owed__gt=0).exists():
        return
    for bond in due.order_by('next_due', 'id'):
        while bond.next_due <= turn.now:
            _fall_due(turn, bond)
    pay_owed(turn)


# ---------- The Quibery ----------

def price_at(turn, bond, rate):
    """What a bond is worth now to somebody who wants to earn `rate` basis points a year: all that it will still pay, each
    payment discounted for the weeks until it falls due. Decimal, so that every site gets the same satoshi."""
    with localcontext() as context:
        context.prec = 40
        step = 1 + Decimal(rate) / (BP * 52)
        worth = Decimal(bond.owed)
        for number in range(bond.due_count + 1, bond.weeks + 1):
            pays = bond.coupon + (bond.face if number == bond.weeks else 0)
            weeks = Decimal(max(0, bond.began + number * WEEK - turn.now)) / WEEK
            worth += pays / step ** weeks
        return int(worth)


def _buys_at(turn, bond=None):
    """The yield at which the Quibery buys: the reference rate and the band, or the bond's own rate where that is higher. So it never
    pays more for a bond than the bond is worth at its own rate, and nobody gains by lending to the town and selling to it at once."""
    rate = reference(turn) + _bp(turn.rules['quibery_band'])
    return max(rate, bond.rate) if bond else rate


def _sells_at(turn):
    return max(0, reference(turn) - _bp(turn.rules['quibery_band']))


def _traded_today(turn):
    lines = Line.objects.filter(land=turn.land, event__kind__in=TRADES, event__at__gt=turn.now - DAY, unit=COIN)
    return lines.aggregate(all=Sum('sats'))['all'] or 0


def _held(turn):
    return TownBond.objects.filter(land=turn.land, status=TownBond.HERE, at_quibery=True)


def _left_today(turn):
    """What the Quibery can still trade today."""
    size = turn.balance(QUIBERY) + (_held(turn).aggregate(all=Sum('face'))['all'] or 0)
    return max(0, size * turn.rules['quibery_daily'] // 100 - _traded_today(turn))


def _trades(turn):
    if not is_on(turn.rules) or not turn.rules['quibery_band']:
        raise TownError('The Quibery does not trade bonds in this town.')


def _bond(turn, data, problem):
    return TownBond.objects.filter(land=turn.land, pk=read_number(data.get('bond'), problem)).select_related('holder').first()


def mine(turn, number):
    """A bond in town that the player whose turn it is holds."""
    problem = 'You don\'t hold that bond any more.'
    bond = TownBond.objects.filter(land=turn.land, pk=read_number(number, problem), holder=turn.settler, status=TownBond.HERE).first()
    if bond is None:
        raise TownError(problem)
    return bond


def on_board(bond):
    return BoardOffer.objects.filter(bond=bond, status=BoardOffer.OPEN).exists()


def sell_to_quibery(turn, data):
    _trades(turn)
    bond = mine(turn, data.get('bond'))
    if bond.owed:
        raise TownError('The Quibery does not buy a bond that the town is behind with.')
    if bond.due_count >= bond.weeks:
        raise TownError('This bond is paid back already.')
    if on_board(bond):
        raise TownError('This bond is on the notice board. Take it down first.')
    price = price_at(turn, bond, _buys_at(turn, bond))
    if price > min(turn.balance(QUIBERY), _left_today(turn)):
        raise TownError('The Quibery has bought all that it buys today. Try again tomorrow, or sell on the notice board.')
    bond.holder, bond.at_quibery = None, True
    bond.save(update_fields=['holder', 'at_quibery'])
    turn.move(QUIBERY, turn.me, COIN, price)
    turn.earn(turn.settler, price)
    turn.note('quibery_bought', bond=bond.pk, price=price)
    return {'bond': bond.pk, 'price': plain(price)}


def buy_from_quibery(turn, data):
    _trades(turn)
    problem = 'The Quibery does not hold that bond any more.'
    bond = _held(turn).filter(pk=read_number(data.get('bond'), problem)).first()
    if bond is None:
        raise TownError(problem)
    if turn.settler.bonds.filter(status__in=RUNNING).count() >= MOST_BONDS:
        raise TownError(f'You hold {MOST_BONDS} bonds already. That is the most.')
    price = price_at(turn, bond, _sells_at(turn))
    if price > _left_today(turn):
        raise TownError('The Quibery has sold all that it sells today. Try again tomorrow.')
    bond.holder, bond.at_quibery = turn.settler, False
    bond.save(update_fields=['holder', 'at_quibery'])
    turn.move(turn.me, QUIBERY, COIN, price)
    turn.note('quibery_sold', bond=bond.pk, price=price)
    return {'bond': bond.pk, 'price': plain(price)}


ACTIONS = {'buy_bond': buy_new, 'sell_bond': sell_to_quibery, 'buy_quibery_bond': buy_from_quibery}


@deeds.deed('reserve_in')
def reserve_in(turn, data):
    """Coins that admins sent for the reserve of the Quibery in this town are in a block (wharf.settle)."""
    turn.arrive(QUIBERY, COIN, data['sats'])
    turn.note('reserve_in', shipment=data['shipment'])


# ---------- What the screen shows ----------

def show(turn, bond, quibery_price=True):
    found = {
        'id': bond.pk, 'face': plain(bond.face), 'rate': _percent(bond.rate), 'coupon': plain(bond.coupon), 'weeks': bond.weeks,
        'paid_weeks': bond.due_count, 'next': max(0, bond.next_due - turn.now) if bond.next_due < NEVER else None,
        'left': max(0, bond.ends - turn.now), 'owed': plain(bond.owed), 'is_late': bond.owed > 0, 'still_pays': plain(left_to_pay(bond)),
    }
    if quibery_price and turn.rules['quibery_band'] and not bond.owed and bond.due_count < bond.weeks:
        found['quibery_pays'] = plain(price_at(turn, bond, _buys_at(turn, bond)))
    return found


def state(turn):
    """
    is_on        whether this town sells bonds
    reference    the reference rate (percent a year) and source: where it comes from (kind 'town_rules' until the Quibery sets one)
    owes         all that the town still pays on bonds, most: what its taxes allow, taxes: its average weekly taxes, is_late
    terms        what it sells now: weeks, rate (percent a year for a small bond), most (the largest bond)
    mine         the bonds of this player in town: id, face, rate, coupon, weeks, paid_weeks, next and left (seconds), owed, is_late,
                 still_pays, quibery_pays (what the Quibery gives for it now)
    quibery      trades, reserve, buys_at and sells_at (percent a year), left_today, for_sale (bonds that it holds, with price)
    """
    rules = turn.rules
    if not is_on(rules) and not TownBond.objects.filter(land=turn.land).exists():
        return {'is_on': False}
    rate = reference(turn)
    found = {
        'is_on': is_on(rules), 'reference': _percent(rate), 'source': _source(turn).get('kind', ''), 'owes': plain(owes(turn.land)),
        'most': plain(most(turn)), 'taxes': plain(weekly_taxes(turn)), 'is_late': is_late(turn.land), 'terms': _terms(turn),
        'mine': [] if turn.settler is None else [
            show(turn, bond) for bond in turn.settler.bonds.filter(status=TownBond.HERE).order_by('ends', 'id')],
    }
    trades = bool(is_on(rules) and rules['quibery_band'])
    found['quibery'] = {'trades': trades}
    if trades:
        selling = _sells_at(turn)
        found['quibery'].update({
            'reserve': plain(turn.balance(QUIBERY)), 'buys_at': _percent(_buys_at(turn)), 'sells_at': _percent(selling),
            'left_today': plain(_left_today(turn)),
            'for_sale': [{**show(turn, bond, False), 'price': plain(price_at(turn, bond, selling))} for bond in _held(turn).order_by('ends', 'id')[:20]],
        })
    return found
