"""Land: plots in the meadow, the wood and the caves, which players own and pay a tax on. Only in towns that open with the option `land`.

Each of the three regions of goods has `plots` plots. The quibs of a player who owns one there bring land_percent more of its good: berries
from the meadow, timber from the wood, crystal from the caves. One plot in a region is enough, more don't add up, and nobody can own more
than most_plots. Only their own quibs count: not the town helper and not a quib that they rent from somebody else. What a trip brings is
fixed when it leaves (work.py), so a plot that changes hands during a trip changes nothing about it.

Plots are taxed on what their owners say they are worth, a self-assessed tax (also called a Harberger tax):
- The town owns every plot at first and sells it for plot_price to anybody who has started.
- The owner says what it is worth, when they buy it and then at most once a day. Not below least (a tenth of the first price), not above
  a hundred times the first price.
- Anybody can buy it for that value at once. The owner is not asked. They get the price less transfer_tax, and pay what they still owe
  on it out of that first. A plot that changed hands can't be bought again for a day.
- Land tax is land_tax of the value each week. It is charged a day at a time, when the day begins: the first day when the plot is bought.
  A day is charged on the highest value that the plot had during the day before, so saying it is worth more only for a moment costs the same.
So whoever says a plot is worth little pays little tax, but can lose it cheaply. Whoever keeps it by saying it is worth a lot pays for that.
Keeping plots that one does not use costs more than they bring, and many accounts only mean many plots to pay tax on.

Tax that the purse of an owner can't pay is owed (arrears). It is paid first from the next coins that they earn in town, before loans
(turn.py), and from their purse when the next day is charged. After arrears_days of owing, the town takes the plot back and sells it. The
price starts at what the owner said it is worth and falls evenly over SALE_DAYS days to the first price, or to what is owed if that is more.
Whoever buys it pays what is owed to the treasury first; the former owner gets the rest, less the transfer tax. An owner can also give a
plot back to the town, once they owe nothing on it. They get nothing for it.

Where the coins go, like in a country with a central bank apart from its treasury (taxes.py): land tax, transfer tax and what the town
gets for selling its own plots go to the treasury, which shares them out by the voted budget. Land tax and transfer tax count as tax paid
for the votes on the budget; buying a plot from the town does not. In a town without taxes, all of it goes to the chest instead, as a fee (burning.py). The chest
never pays for land, and no coin comes from nowhere: everything that is paid comes from a player.

Towns from before this have no land at all.
"""
from decimal import Decimal
from fractions import Fraction

from . import burning, taxes
from .clock import DAY
from .models import COIN, GOODS, Plot, Resident
from .options import COIN as COINS, PERCENT, WHOLE, YES_NO, Option
from .turn import SATS, TownError, plain, read_number, read_sats

GROUP = 'Land'
OPTIONS = (
    Option('land', GROUP, 'The town has plots of land that players can own', YES_NO, True, missing=False,
           help='The quibs of an owner bring more of the good of its region. Owners say what their plots are worth, pay land tax on that, '
                'and have to sell to anybody who pays it. The taxes go to the treasury, or to the chest in a town without taxes.'),
    Option('plots', GROUP, 'Plots in each of the meadow, the wood and the caves', WHOLE, 12, 1, 200),
    Option('plot_price', GROUP, 'What the town sells a plot for', COINS, Decimal(100), Decimal(1), Decimal(1_000_000),
           help='Also the lowest price when the town sells a plot that it took back. What the town gets goes to the treasury.'),
    Option('land_percent', GROUP, 'More of its good for the quibs of an owner', PERCENT, 10, 1, 50,
           help='One plot in a region counts, more do not add up. Not for the town helper or a rented quib.'),
    Option('most_plots', GROUP, 'The most plots that one player can own', WHOLE, 2, 1, 50),
    Option('land_tax', GROUP, 'Land tax each week, of what the owner says a plot is worth', PERCENT, Decimal(2), Decimal('0.01'), 25, places=2,
           help='Charged a day at a time from the purse of the owner. To the treasury, or to the chest in a town without taxes.'),
    Option('transfer_tax', GROUP, 'Transfer tax when a plot is sold by its owner', PERCENT, 5, 0, 50,
           help='Of the price. The owner pays it out of what they get.'),
    Option('arrears_days', GROUP, 'Days of unpaid land tax before the town takes a plot back', WHOLE, 3, 1, 30),
)

REGIONS = {'berry': 'meadow', 'timber': 'wood', 'crystal': 'caves'}
SALE_DAYS = 7
LEAST_PART = 10  # the least value is a tenth of the first price
MOST_TIMES = 100  # the most is a hundred times the first price
WEEK = 7 * DAY
ALL = 10_000


def is_on(rules):
    return bool(rules['land'])


def _to(rules):
    """Where land tax and what the town gets go."""
    return taxes.TREASURY if taxes.is_on(rules) else taxes.CHEST


def _pay_town(turn, source, sats):
    """To the treasury, or in a town without taxes to the chest like any fee, where its share is destroyed (burning.py)."""
    if taxes.is_on(turn.rules):
        turn.move(source, taxes.TREASURY, COIN, sats)
    else:
        burning.pay_fee(turn, source, sats)


def first_price(rules):
    return int(rules['plot_price'] * SATS)


def least(rules):
    return first_price(rules) // LEAST_PART


def most(rules):
    return first_price(rules) * MOST_TIMES


def day_tax(rules, value):
    """Land tax of one day on a value, in satoshis, rounded down."""
    return value * int(rules['land_tax'] * 100) // (ALL * 7)


def price_of(turn, plot):
    """What a plot costs now."""
    if plot.owner_id is not None:
        return plot.value
    if plot.sale_began is None:
        return first_price(turn.rules)
    passed = min(SALE_DAYS * DAY, max(0, turn.now - plot.sale_began))
    return plot.sale_floor + (plot.sale_from - plot.sale_floor) * (SALE_DAYS * DAY - passed) // (SALE_DAYS * DAY)


def _pay_tax(turn, settler_id, sats):
    """A player pays land or transfer tax. It counts for their vote on the budget. The caller notes it."""
    if sats:
        _pay_town(turn, f'settler:{settler_id}', sats)
        taxes._record(turn, settler_id, sats)


# ---------- What the other parts ask ----------

def haul_factor(turn):
    """A function (resident, good) -> what a plot adds to a trip, as a Fraction. work.Outlook asks it."""
    if not is_on(turn.rules):
        return lambda _resident, _good: 1
    owned = {}
    for settler_id, good in Plot.objects.filter(land=turn.land, owner__isnull=False).values_list('owner_id', 'good'):
        owned.setdefault(settler_id, set()).add(good)
    more = Fraction(100 + turn.rules['land_percent'], 100)

    def factor(resident, good):
        if resident.is_helper or resident.hold == Resident.RENTED or good not in owned.get(resident.settler_id, ()):
            return 1
        return more
    return factor


def pay_arrears(turn):
    """What players earned in this turn pays the land tax that they owe first. turn.py calls this before their loans are paid."""
    if not is_on(turn.rules):
        return
    owing = Plot.objects.filter(land=turn.land, owner_id__in=sorted(turn.earned), arrears__gt=0).select_related('owner').order_by('id')
    for plot in owing:
        settler = plot.owner
        sats = min(plot.arrears, turn.earned.get(settler.pk, 0), turn.balance(settler.owner))
        if sats <= 0:
            continue
        _pay_tax(turn, settler.pk, sats)
        turn.earned[settler.pk] -= sats
        plot.arrears -= sats
        if not plot.arrears:
            plot.owing_since = None
        plot.save(update_fields=['arrears', 'owing_since'])
        turn.note('land_arrears', settler=settler, plot=plot.pk, paid=plain(sats), owes=plain(plot.arrears))


# ---------- What players do ----------

def _plot(turn, data):
    number = read_number(data.get('plot'), 'Choose a plot.')
    plot = Plot.objects.filter(land=turn.land, pk=number).select_related('owner', 'former').first()
    if plot is None:
        raise TownError('There is no such plot in this town.')
    return plot


def _value(turn, data):
    value = read_sats(data.get('value'), 'What it is worth')
    if value < least(turn.rules):
        raise TownError(f'A plot is worth at least {plain(least(turn.rules))} here.')
    if value > most(turn.rules):
        raise TownError(f'A plot can be worth at most {plain(most(turn.rules))} here.')
    return value


def _check_on(turn):
    if not is_on(turn.rules):
        raise TownError('This town has no land to own.')


def buy(turn, data):
    """data: plot, value: what the buyer says it is worth from now on, most: the most that they want to pay (optional)."""
    _check_on(turn)
    plot, value = _plot(turn, data), _value(turn, data)
    me = turn.settler
    if plot.owner_id == me.pk:
        raise TownError('This plot is yours already.')
    if plot.changed_at is not None and turn.now < plot.changed_at + DAY:
        from .rentals import _time
        raise TownError(f'This plot changed hands a short while ago. It can be bought again in {_time(plot.changed_at + DAY - turn.now)}.')
    if Plot.objects.filter(land=turn.land, owner=me).count() >= turn.rules['most_plots']:
        raise TownError(f'Nobody can own more than {turn.rules["most_plots"]} plots here. Give one back or let somebody buy it first.')
    price = price_of(turn, plot)
    if 'most' in data and price > read_sats(data.get('most'), 'The most that you pay'):
        raise TownError(f'The price is {plain(price)} now. Look again.')
    tax = day_tax(turn.rules, value)
    if turn.balance(me.owner) < price + tax:
        raise TownError(f'This plot costs {plain(price)}, and {plain(tax)} of land tax for the first day.')
    seller = plot.owner or plot.former
    owed = plot.arrears if plot.owner_id is not None else plot.debt
    paid_owed = transfer = 0
    if seller is None:
        _pay_town(turn, me.owner, price)  # the town sells its own plot
    else:
        paid_owed = min(owed, price)
        turn.move(me.owner, seller.owner, COIN, price)
        _pay_tax(turn, seller.pk, paid_owed)
        transfer = min(price - paid_owed, -(-(price - paid_owed) * turn.rules['transfer_tax'] // 100))
        _pay_tax(turn, seller.pk, transfer)
        turn.earn(seller, price - paid_owed - transfer)
    plot.owner, plot.value, plot.taxed_value, plot.paid_value, plot.valued_at, plot.changed_at = me, value, value, value, turn.now, turn.now
    plot.arrears, plot.owing_since, plot.sale_began, plot.sale_from, plot.sale_floor, plot.debt, plot.former = 0, None, None, 0, 0, 0, None
    _pay_tax(turn, me.pk, tax)
    plot.paid_until = turn.now + DAY
    plot.save()
    turn.note('land_buy', plot=plot.pk, good=plot.good, number=plot.number, price=plain(price), value=plain(value), tax=plain(tax),
              seller=None if seller is None else seller.pk, owed=plain(paid_owed), transfer_tax=plain(transfer))
    return {'plot': plot.pk, 'price': plain(price), 'tax': plain(tax)}


def declare(turn, data):
    """data: plot, value. The land tax of the next day is on the higher of this and what it was worth before during the day."""
    _check_on(turn)
    plot, value = _plot(turn, data), _value(turn, data)
    if plot.owner_id != turn.settler.pk:
        raise TownError('This plot is not yours.')
    if plot.valued_at is not None and turn.now < plot.valued_at + DAY:
        from .rentals import _time
        raise TownError(f'You can say what a plot is worth once a day. Again in {_time(plot.valued_at + DAY - turn.now)}.')
    plot.value, plot.valued_at, plot.taxed_value = value, turn.now, max(plot.taxed_value, value)
    plot.save(update_fields=['value', 'valued_at', 'taxed_value'])
    turn.note('land_value', plot=plot.pk, value=plain(value))
    return {'plot': plot.pk, 'value': plain(value), 'tax': plain(day_tax(turn.rules, value))}


def give_up(turn, data):
    """data: plot. It goes back to the town, which sells it again for the first price. Nothing is paid back."""
    _check_on(turn)
    plot = _plot(turn, data)
    if plot.owner_id != turn.settler.pk:
        raise TownError('This plot is not yours.')
    if plot.arrears:
        if turn.balance(turn.me) < plot.arrears:
            raise TownError(f'You owe {plain(plot.arrears)} of land tax on this plot. Pay it first: it is taken when you have the coins.')
        _pay_tax(turn, turn.settler.pk, plot.arrears)
    owed = plot.arrears
    plot.owner, plot.value, plot.taxed_value, plot.paid_value, plot.changed_at, plot.arrears, plot.owing_since = None, 0, 0, 0, turn.now, 0, None
    plot.save()
    turn.note('land_give_up', plot=plot.pk, owed=plain(owed))


ACTIONS = {'land_buy': buy, 'land_value': declare, 'land_give_up': give_up}


# ---------- Time ----------

def begin(turn):
    if not is_on(turn.rules):
        return
    Plot.objects.bulk_create([Plot(land=turn.land, good=good, number=number) for good in GOODS for number in range(1, turn.rules['plots'] + 1)])


def _charge(turn, plot):
    """One day of land tax begins for a plot."""
    at, settler = plot.paid_until, plot.owner
    tax = day_tax(turn.rules, plot.taxed_value)
    plot.arrears += tax
    paid = min(plot.arrears, turn.balance(settler.owner))
    _pay_tax(turn, settler.pk, paid)
    plot.arrears -= paid
    if not plot.arrears:
        plot.paid_value = plot.taxed_value
    plot.owing_since = (at if plot.owing_since is None else plot.owing_since) if plot.arrears else None
    plot.paid_until, plot.taxed_value = at + DAY, plot.value
    if plot.arrears and at - plot.owing_since >= turn.rules['arrears_days'] * DAY:
        turn.note('land_tax', settler=settler, plot=plot.pk, tax=plain(tax), paid=plain(paid), owes=plain(plot.arrears))
        _take_back(turn, plot, at)
        return
    plot.save()
    turn.note('land_tax', settler=settler, plot=plot.pk, tax=plain(tax), paid=plain(paid), owes=plain(plot.arrears))


def _take_back(turn, plot, at):
    """The owner owed land tax for too long. The town sells the plot, and the price pays what is owed first."""
    floor = first_price(turn.rules)
    starts = max(min(plot.value, plot.paid_value), floor)
    plot.former, plot.debt, plot.sale_began, plot.sale_floor, plot.sale_from = plot.owner, plot.arrears, at, floor, starts
    plot.owner, plot.value, plot.taxed_value, plot.paid_value, plot.arrears, plot.owing_since = None, 0, 0, 0, 0, None
    plot.save()
    turn.note('land_taken', settler=plot.former, plot=plot.pk, owes=plain(plot.debt), starts=plain(plot.sale_from), floor=plain(floor))


def tick(turn):
    """Days of land tax that are due, in order, however late this comes."""
    if not is_on(turn.rules):
        return
    due = Plot.objects.filter(land=turn.land, owner__isnull=False, paid_until__lte=turn.now).select_related('owner')
    while (plot := due.order_by('paid_until', 'id').first()) is not None:
        _charge(turn, plot)


# ---------- What the screen shows ----------

def _left(turn, at):
    return max(0, at - turn.now) if at is not None else 0


def state(turn):
    """
    null where the town has no land, or {
      regions      good -> {name, plots: [plot]}: name is meadow, wood or caves
        plot       {id, number, owner, mine, value, price, tax, locked, sale, arrears, value_in, lost_in, next_tax}
                   owner: the number of its owner in the town, or null for the town. value: what the owner says it is worth, as text, or null.
                   price: what it costs now. tax: land tax a day at its value, or at the price where the town has it.
                   locked: seconds until it can be bought again, 0 when it can. sale: null, or {left, floor, from}: the town sells it after
                   it took it back, and the price falls for `left` more seconds. Only on plots of this player: arrears (owed, as text),
                   value_in (seconds until they can say what it is worth again), lost_in (seconds until the town takes it back, or null),
                   next_tax (seconds until the next day is charged)
      first_price, least, most     coins as text: the first price, and the least and most that a plot can be said to be worth
      percent, most_plots, land_tax, transfer_tax, arrears_days, sale_days   land_tax: percent a week, as text
      to           'treasury' or 'chest': where land tax goes
      mine         null where nobody is signed in, or {plots: [id], tax: coins a day, arrears: coins, goods: [good]}
    }
    """
    rules = turn.rules
    if not is_on(rules):
        return None
    me = turn.settler.pk if turn.settler is not None else None
    regions = {good: {'name': REGIONS[good], 'plots': []} for good in GOODS}
    mine = {'plots': [], 'tax': 0, 'arrears': 0, 'goods': []} if me is not None else None
    for plot in Plot.objects.filter(land=turn.land).order_by('good', 'number'):
        price = price_of(turn, plot)
        row = {
            'id': plot.pk, 'number': plot.number, 'owner': plot.owner_id, 'mine': plot.owner_id is not None and plot.owner_id == me,
            'value': plain(plot.value) if plot.owner_id is not None else None, 'price': plain(price), 'tax': plain(day_tax(rules, price)),
            'locked': _left(turn, plot.changed_at + DAY) if plot.changed_at is not None else 0,
            'sale': None if plot.sale_began is None else {
                'left': _left(turn, plot.sale_began + SALE_DAYS * DAY), 'floor': plain(plot.sale_floor), 'from': plain(plot.sale_from)},
        }
        if row['mine']:
            lost = plot.owing_since + rules['arrears_days'] * DAY if plot.arrears else None
            row.update({
                'arrears': plain(plot.arrears), 'value_in': _left(turn, plot.valued_at + DAY) if plot.valued_at is not None else 0,
                'lost_in': None if lost is None else _left(turn, lost), 'next_tax': _left(turn, plot.paid_until),
            })
            mine['plots'].append(plot.pk)
            mine['tax'] += day_tax(rules, plot.value)
            mine['arrears'] += plot.arrears
            if plot.good not in mine['goods']:
                mine['goods'].append(plot.good)
        regions[plot.good]['plots'].append(row)
    if mine is not None:
        mine['tax'], mine['arrears'] = plain(mine['tax']), plain(mine['arrears'])
    return {
        'regions': regions, 'first_price': plain(first_price(rules)), 'least': plain(least(rules)), 'most': plain(most(rules)),
        'percent': rules['land_percent'], 'most_plots': rules['most_plots'], 'land_tax': f'{Decimal(rules["land_tax"]).normalize():f}',
        'transfer_tax': rules['transfer_tax'], 'arrears_days': rules['arrears_days'], 'sale_days': SALE_DAYS, 'to': _to(rules), 'mine': mine,
    }

