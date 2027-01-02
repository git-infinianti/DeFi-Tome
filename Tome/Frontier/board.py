"""The notice board: players hand things to each other, or sell them for coins at a price of their own. Runes also for EVR.

What can change hands: coins, goods, savings in the Granary, a share of a stall, certificates, town bonds and runes. Players know each other by
their public address (Settler.home), which the board shows by its last characters. What is offered stays with its owner, and an offer
that they can't keep any more is not shown.
"""
from . import bonds, certificates, granary, market, runes
from .models import COIN, EVR, GOODS, UNITS, BoardOffer, Certificate, GuildMember, Loan, Rune, Settler, TownBond
from .turn import TownError, plain, read_number, read_sats

SAVINGS, CERTIFICATE, RUNE, BOND = 'savings', 'certificate', 'rune', 'bond'
MOST_OFFERS, SHOWN = 10, 60
# The least of an address that somebody types to find a player: as much as the board shows.
LEAST_TYPED = 12
OPTIONS = ()


def _player(turn, data):
    """The player that somebody means: by their public address, all of it or its end, or by their number in the town."""
    wanted = data.get('player')
    if isinstance(wanted, str):
        found = _by_address(turn, wanted)
    else:
        number = read_number(wanted, 'Type the address of a player.')
        found = Settler.objects.select_related('user').filter(land=turn.land, pk=number).first()
        if found is None:
            raise TownError(f'There is no player {number} in this town.')
    if found.pk == turn.settler.pk:
        raise TownError('That is you.')
    return found


def _by_address(turn, typed):
    typed = typed.strip()[:64]
    if len(typed) < LEAST_TYPED:
        raise TownError(f'Type at least the last {LEAST_TYPED} characters of their address, as the board shows them.')
    players = Settler.objects.select_related('user').filter(land=turn.land).exclude(home='')
    found = list(players.filter(home=typed)) or list(players.filter(home__endswith=typed)[:2])
    if not found:
        raise TownError('Nobody in this town has an address like that.')
    if len(found) > 1:
        raise TownError('The addresses of more than one player end like that. Type all of it.')
    return found[0]


def _wanted(turn, data):
    """(unit, sats, Certificate, TownBond or Rune) of what somebody hands on, checked."""
    what = data.get('what')
    if what == CERTIFICATE:
        return '', 0, certificates.mine(turn, data.get('certificate'))
    if what == BOND:
        return '', 0, bonds.mine(turn, data.get('bond'))
    if what == RUNE:
        rune = runes.free_rune(turn, data)
        return '', rune.left, rune
    if what in UNITS:
        unit, sats = what, read_sats(data.get('amount'))
    elif what == SAVINGS:
        unit, books = granary.SHARE, granary.Books(turn)
        has = turn.balance(turn.me, unit)
        sats = has if data.get('all') is True else granary.shares_to_take(read_sats(data.get('amount')), books.shares, books.worth)
        if not sats or sats > has:
            raise TownError(f'Your savings are worth {plain(granary.coins_for(has, books.shares, books.worth))}.')
    elif isinstance(what, str) and what.startswith('stall:') and what[6:] in GOODS:
        unit, part = f'~{what}', read_number(data.get('part'), 'Choose how much of your share, from 1 to 100 percent.')
        if part > 100:
            raise TownError('Choose how much of your share, from 1 to 100 percent.')
        sats = turn.balance(turn.me, unit) * part // 100
        if not sats:
            raise TownError('You have no share of this stall.')
    else:
        raise TownError('That can\'t be handed on.')
    if sats > turn.balance(turn.me, unit):
        raise TownError(f'You have only {plain(turn.balance(turn.me, unit))} {turn.land.wares[unit].name if unit in turn.land.wares else ""} here.'.replace('  ', ' '))
    return unit, sats, None


def _hand(turn, source, target, unit, sats, thing):
    if isinstance(thing, Rune):
        runes.hand_on(turn, thing, target)
    elif isinstance(thing, TownBond):
        if thing.holder_id != source.pk or thing.status != TownBond.HERE:
            raise TownError('They don\'t have that any more.')
        if target.bonds.filter(status__in=bonds.RUNNING).count() >= bonds.MOST_BONDS:
            raise TownError(f'{bonds.MOST_BONDS} bonds are the most that one player can hold.')
        thing.holder = target
        thing.save(update_fields=['holder'])
    elif thing:
        certificate = thing
        if certificate.holder_id != source.pk:
            raise TownError('They don\'t have that any more.')
        if target.certificates.filter(status=Certificate.OPEN).count() >= certificates.MOST_CERTIFICATES:
            raise TownError(f'{certificates.MOST_CERTIFICATES} certificates are the most that one player can have.')
        certificate.holder = target
        certificate.save(update_fields=['holder'])
    elif unit == granary.SHARE:
        granary.hand_on(turn, source, target, sats)
    elif unit.startswith('~stall:'):
        market.hand_on(turn, unit.partition(':')[2], source, target, sats)
    else:
        turn.move(source.owner, target.owner, unit, sats)


def look_up_player(turn, data):
    """Who that is, before somebody gives them something."""
    found = _player(turn, data)
    member = GuildMember.objects.filter(settler=found).select_related('guild').first()
    return {
        'player': found.pk, 'address': found.home, 'guild': member.guild.name if member else '',
        'quibs': found.residents.filter(status='here', quib__isnull=False, young=False).exclude(hold='rented').count(),
    }


def give(turn, data):
    other, (unit, sats, thing) = _player(turn, data), _wanted(turn, data)
    _hand(turn, turn.settler, other, unit, sats, thing)
    is_rune, is_bond = isinstance(thing, Rune), isinstance(thing, TownBond)
    turn.note('give', player=other.pk, certificate=thing.pk if thing and not is_rune and not is_bond else None,
              **({'rune': thing.pk} if is_rune else {}), **({'bond': thing.pk} if is_bond else {}))
    return {'player': other.pk, 'address': other.home}


def offer(turn, data):
    unit, sats, thing = _wanted(turn, data)
    rune = thing if isinstance(thing, Rune) else None
    bond = thing if isinstance(thing, TownBond) else None
    certificate = thing if isinstance(thing, Certificate) else None
    money = data.get('money', COIN)
    if money not in ((COIN, EVR) if rune else (COIN,)):
        raise TownError('Only runes can be sold for EVR here. Everything else is sold for coins.')
    if money == EVR and _owes(turn.settler):
        raise TownError('You have a loan, so what you sell here has to pay it back first. Sell it for coins.')
    if unit == COIN:
        raise TownError('Coins can\'t be sold for coins.')
    price = read_sats(data.get('price'), 'The price')
    open_now = BoardOffer.objects.filter(land=turn.land, settler=turn.settler, status=BoardOffer.OPEN)
    # Those that can't be kept any more make room.
    for one in open_now.select_related('certificate', 'bond', 'rune', 'settler'):
        if not _holds(turn, one):
            one.status = BoardOffer.ENDED
            one.save(update_fields=['status'])
    if open_now.count() >= MOST_OFFERS:
        raise TownError(f'You have {MOST_OFFERS} offers on the board already. Take one down first.')
    if certificate and open_now.filter(certificate=certificate).exists():
        raise TownError('This certificate is on the board already.')
    if rune and open_now.filter(rune=rune).exists():
        raise TownError('This rune is on the board already.')
    if bond and BoardOffer.objects.filter(bond=bond, status=BoardOffer.OPEN).exists():
        raise TownError('This bond is on the board already.')
    made = BoardOffer.objects.create(
        land=turn.land, settler=turn.settler, unit=unit, sats=sats, certificate=certificate, bond=bond, rune=rune, price=price, money=money,
        began=turn.now)
    turn.note('board_offer', offer=made.pk)
    return {'offer': made.pk}


def _open_offer(turn, data):
    number = read_number(data.get('offer'), 'Choose an offer.')
    found = BoardOffer.objects.select_related('certificate', 'bond', 'rune', 'settler__user').filter(land=turn.land, pk=number, status=BoardOffer.OPEN).first()
    if found is None:
        raise TownError('Somebody was faster, or it was taken down.')
    return found


def take_down(turn, data):
    one = _open_offer(turn, data)
    if one.settler_id != turn.settler.pk:
        raise TownError('That is not your offer.')
    one.status = BoardOffer.ENDED
    one.save(update_fields=['status'])
    turn.note('board_end', offer=one.pk)


def buy(turn, data):
    one = _open_offer(turn, data)
    if one.settler_id == turn.settler.pk:
        raise TownError('That is your own offer.')
    if not _holds(turn, one):
        raise TownError('The seller doesn\'t have that any more.')
    if one.money == EVR and _owes(one.settler):
        raise TownError('The seller has a loan now, and can only sell for coins until it is paid.')
    turn.move(turn.me, one.settler.owner, one.money, one.price)
    _hand(turn, one.settler, turn.settler, one.unit, one.sats, one.certificate or one.bond or one.rune)
    if one.money == COIN:
        # What somebody gets for something pays their debts first, as everywhere in town.
        turn.earn(one.settler, one.price)
    one.status = BoardOffer.SOLD
    one.save(update_fields=['status'])
    turn.note('board_buy', offer=one.pk, player=one.settler_id)
    return {'paid': plain(one.price), 'money': one.money}


def _owes(settler):
    return Loan.objects.filter(settler=settler, status__in=Loan.RUNNING).exists()


ACTIONS = {'look_up_player': look_up_player, 'give': give, 'board_offer': offer, 'board_end': take_down, 'board_buy': buy}


def _holds(turn, one):
    if one.rune:
        # As it was offered: not on a quib, and not used or repaired since.
        rune = one.rune
        return rune.settler_id == one.settler_id and rune.status == Rune.HERE and rune.on_id is None and rune.left == one.sats
    if one.certificate:
        return one.certificate.status == Certificate.OPEN and one.certificate.holder_id == one.settler_id
    if one.bond:
        return one.bond.status == TownBond.HERE and one.bond.holder_id == one.settler_id
    return turn.balance(one.settler.owner, one.unit) >= one.sats


def _show(turn, one, worth):
    unit, more = one.unit, {}
    if one.certificate:
        what, more = CERTIFICATE, {'certificate': certificates.show(turn, one.certificate)}
    elif one.bond:
        what, more = BOND, {'bond': bonds.show(turn, one.bond)}
    elif one.rune:
        what, more = RUNE, {'rune': runes.show_rune(turn, one.rune)}
    elif unit == granary.SHARE:
        what, more = SAVINGS, {'worth': plain(worth[unit](one.sats)[COIN])}
    elif unit.startswith('~'):
        what, more = unit[1:], {'worth': {name: plain(sats) for name, sats in worth[unit](one.sats).items()}}
    else:
        what, more = unit, {'amount': plain(one.sats)}
    return {'id': one.pk, 'player': one.settler_id, 'address': one.settler.home, 'is_mine': bool(turn.settler) and one.settler_id == turn.settler.pk, 'what': what, 'price': plain(one.price), 'money': one.money, **more}


def state(turn):
    found = [
        one for one in BoardOffer.objects.filter(land=turn.land, status=BoardOffer.OPEN).select_related(
            'certificate', 'bond', 'rune', 'settler')[:SHOWN * 3]
        if _holds(turn, one)
    ][:SHOWN]
    worth = {}
    if any(one.unit == granary.SHARE for one in found):
        books = granary.Books(turn)
        worth[granary.SHARE] = lambda some: {COIN: granary.coins_for(some, books.shares, books.worth)}
    for good in GOODS:
        worth[f'~stall:{good}'] = lambda some, good=good: market.worth_of(turn, good, some)
    return {'offers': [_show(turn, one, worth) for one in found], 'most': MOST_OFFERS, 'address': turn.settler.home if turn.settler else ''}
