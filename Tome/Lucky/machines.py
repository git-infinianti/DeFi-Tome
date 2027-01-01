"""Slot machines. Admins open, fill, pause and close them, and players only play.

Each has a pool of its own, in the one coin that it pays: the chips of the casino, any other coin that was made on
Evrmore, or a new one that is made for the machine. A win never comes from the bank or from another machine. When its pool can't pay the biggest win of its
smallest bet any more, it closes by itself (play._apply_machine) until it is refilled, which goes by itself too (refill.py).
What is left when an admin closes it goes back to where it came from: the bank for chips, the admin's wallet for others.
"""
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from Chain import ledger
from Chain.actions import perform, undo_for
from Chain.chain import EVR, AtomicTransaction, ChainError, coin_units, normalize_coin, parse_amount, to_sats
from Chain.models import ChainAction
from Chain.issuer import require_issuer, treasury_party
from Quibloom.coin import _read_new_coin, coin_title
from Settings import coin_supply

from . import bank, play
from .games import BY_SLUG, GAMES
from .games.base import SLOTS
from .models import House, Machine, Transfer
from .network import on_its_network
from .proof import coins, plain

SLOT_GAMES = tuple(game for game in GAMES if game.kind == SLOTS)
MOST_RATE = Decimal(1_000_000)


# ---------- Opening ----------

def open_first(house):
    """The machines that a new casino starts with, one of each kind. Called while the casino is being saved."""
    share = house.bank_sats * int(house.rules['machine_share'] * 100) // 10_000
    share -= share % 10 ** (8 - house.units)
    if not share:
        return
    terms = {'min_bet': house.options['min_bet'], 'max_bet': house.options['max_bet'], 'rate': '1'}
    for game in SLOT_GAMES:
        Machine.objects.create(
            house=house, title=game.name, game=game.slug, coin=house.coin, coin_name=house.coin_name, units=house.units,
            pool_sats=share, target_sats=share, terms=terms, open_action=house.open_action,
        )
    house.bank_sats -= share * len(SLOT_GAMES)
    house.save(update_fields=['bank_sats'])


@on_its_network
def open_machine(user, house, *, title, game, coin='', amount=None, min_bet=None, max_bet=None, rate='1', follows_price=False, new_coin=None):
    """Open a machine and fill its pool: with chips from the bank, with another coin from the admin's wallet. Returns the Machine.

    follows_price: whether the rate then goes by what the bets bring in when they are traded.
    new_coin: {'name', 'supply', 'units', 'details'} makes a coin for this machine, all of it for the pool, instead of coin and amount.
    details: its metadata, as fields of the specification. default_details() is used without them.
    """
    bank._require_ready(house)
    title = ' '.join(str(title or '').split())
    if not 1 <= len(title) <= 40:
        raise ChainError('Give the machine a name of at most 40 characters.')
    if BY_SLUG.get(game) not in SLOT_GAMES:
        raise ChainError('Choose one of the slot machines.')
    if new_coin:
        issuer = require_issuer()
        coin, units, amount = read_new_coin(issuer, new_coin['name'], new_coin['supply'], new_coin.get('units') or 0)
    else:
        coin = normalize_coin(coin or house.coin)
        if coin == EVR:
            raise ChainError('Machines pay coins that were made on Evrmore, not EVR.')
        units, amount = house.units if coin == house.coin else coin_units(coin), parse_amount(amount, coin, 'The pool')
    machine = Machine(
        house=house, title=title, game=game, coin=coin, units=units,
        coin_name=house.coin_name if coin == house.coin else coin_title(coin), pool_sats=to_sats(amount), target_sats=to_sats(amount),
        follows_price=bool(follows_price) and coin != house.coin,
        terms=read_terms(house, coin, min_bet or house.options['min_bet'], max_bet or house.options['max_bet'], rate),
    )
    _check_enough(machine)
    if machine.pays_chips:
        with transaction.atomic():
            _take_from_bank(play.lock(house), to_sats(amount))
            machine.status = Machine.STATUS_OPEN
            machine.save()
        return machine
    machine.owner = user

    minted = None

    def record(action):
        machine.pk, machine.open_action = None, action
        machine.save()
        if minted:
            minted.place = f'lucky:{house.pk}:machine:{machine.pk}'
            minted.write(action)
    if new_coin:
        summary, build = f'Opened the slot machine {title} with the new coin {coin}', AtomicTransaction(bank._payer(user))
        details = new_coin.get('details')
        reissuable = coin_supply.new_coins_reissuable()
        cid = bank._publish(coin, default_details(title, house.title, coin) if details is None else details, _economy(machine, reissuable))
        build.issue_asset(
            'sub', coin, house.pot.address, quantity=int(amount), units=units, metadata_cid=cid, owner=treasury_party(issuer),
            reissuable=reissuable,
        )
        minted = ledger.prepare(
            ledger.MINT, coin=coin, amount=amount, place=f'lucky:{house.pk}', what=summary, by=ledger.ADMIN,
            facts={'metadata': cid, 'to': 'the casino'},
        )
    else:
        summary, build = f'Opened the slot machine {title} with {plain(amount)} {coin}', _moving(user, house, coin, amount)
    perform(user, 'lucky_machine', summary, build, record=record)
    return machine


def read_new_coin(issuer, name, supply, units):
    """Returns the full name, the decimal places and the supply of a coin that does not exist yet."""
    try:
        return _read_new_coin(issuer, name, supply, units)
    except ChainError as exc:
        raise ChainError(str(exc).replace('open the game with that coin', 'pick "Another coin" if you have some of it')) from exc


def default_details(title, casino, coin):
    """The metadata of a new coin, for an admin to change."""
    return {
        'name': coin_title(coin), 'type': 'Tokens',
        'description': f'The prizes of {title}, a slot machine in the casino {casino}. Players win it there. The casino promises no value.',
    }


def _economy(machine, reissuable=False):
    """The rules of a new coin, for its metadata."""
    house = machine.house
    return {
        'agreement': 'slot machine prizes', 'casino': house.title, 'machine': machine.title, 'game': machine.game,
        'supply': plain(coins(machine.pool_sats)), 'more_can_be_made': bool(reissuable),
        'making_more': coin_supply.more_can_be_made_text(reissuable), 'bank': house.pot.address,
        'start': 'The whole supply starts in the pool of this slot machine. Nobody received any beforehand.',
        'prizes': f'Bets are made in {house.coin}. The admins can change the bets and what a win pays, for new spins only.',
        'terms_at_the_start': machine.terms,
        'refilling': 'The bets on the machine buy the coin back, from a swap pool or from players. Up to half of the pool can be offered to '
                     'players for chips.',
        'closing': 'The admins can close the machine. What is left in its pool then goes to the wallet of the admin who opened it.',
    }


@undo_for('lucky_machine')
def _undo_open(action):
    Machine.objects.filter(open_action=action).update(status=Machine.STATUS_FAILED, pool_sats=0)


def refresh(house):
    """Open machines whose first filling is in a block."""
    house.machines.filter(
        status=Machine.STATUS_SETTING_UP, open_action__status=ChainAction.STATUS_CONFIRMED,
    ).update(status=Machine.STATUS_OPEN)


def read_terms(house, coin, min_bet, max_bet, rate):
    """Checked terms as they are stored. Bets are always in chips."""
    least, most = (parse_amount(value, house.coin, name) for value, name in ((min_bet, 'The smallest bet'), (max_bet, 'The highest bet')))
    if most < least:
        raise ChainError('The highest bet can\'t be lower than the smallest one.')
    try:
        rate = Decimal(1) if coin == house.coin else Decimal(str(rate).strip())
    except InvalidOperation as exc:
        raise ChainError('Say how much a win of one chip pays, as a number.') from exc
    if not rate.is_finite() or not Decimal('0.00000001') <= rate <= MOST_RATE or rate != rate.quantize(Decimal('0.00000001')):
        raise ChainError(f'What a win of one chip pays has to be more than 0 and at most {MOST_RATE:,}, with at most 8 decimal places.')
    return {'min_bet': plain(least), 'max_bet': plain(most), 'rate': plain(rate)}


def needed_for(machine):
    """What a pool has to hold so that the machine takes its smallest bet."""
    return coins(-(-to_sats(machine.term('min_bet')) * play.biggest_win(machine) // 1))


def _check_enough(machine):
    if not play.highest_at(machine):
        raise ChainError(
            f'The pool has to be able to pay the biggest win. With this smallest bet that takes at least {plain(needed_for(machine))} '
            f'{machine.coin_name}.'
        )


def _take_from_bank(house, sats):
    free = house.bank_sats - play.at_risk(house)
    if free < sats:
        raise ChainError(f'The bank has {plain(coins(free))} {house.coin_name} that nobody is playing for.')
    house.bank_sats -= sats
    play.save(house, 'bank_sats')


def _moving(user, house, coin, amount):
    player = bank._payer(user, coin, amount)
    build = AtomicTransaction(player)
    build.move(player, house.pot.address, coin, amount)
    return build


# ---------- Looking after them ----------

def _locked(machine):
    """The machine and its casino as they are now. Call inside a transaction."""
    house = play.lock(machine.house)
    return house, Machine.objects.select_related('house', 'owner').get(pk=machine.pk)


@on_its_network
def fill(user, house, machine, amount):
    """Add to the pool by hand, from where it was filled before. A closed machine opens again with its old settings.

    Returns the ChainAction, or None when it came from the bank and is there already.
    """
    bank._require_ready(house)
    amount = parse_amount(amount, machine.coin)
    if machine.status not in (Machine.STATUS_OPEN, Machine.STATUS_PAUSED, Machine.STATUS_CLOSED):
        raise ChainError('This machine is being set up. Try again in about a minute.')
    if machine.owner_id is not None and machine.owner_id != user.pk:
        raise ChainError('What is left in this machine goes back to the admin who opened it, so only they can fill it.')
    if machine.status == Machine.STATUS_CLOSED:
        _check_enough(Machine(house=house, game=machine.game, coin=machine.coin, terms=machine.terms, pool_sats=machine.pool_sats + to_sats(amount)))
    if machine.owner_id is None:
        with transaction.atomic():
            locked, now = _locked(machine)
            _take_from_bank(locked, to_sats(amount))
            _wait_for_prizes(now)
            add(machine.pk, to_sats(amount))
        return None

    def record(action):
        _house, now = _locked(machine)
        if _wait_for_prizes(now):
            action.details = {**action.details, 'was_closed': True}
            action.save(update_fields=['details'])
        Transfer.objects.create(house=house, machine=machine, kind=Transfer.KIND_FILL, coin=machine.coin, amount=amount, action=action)
    return perform(
        user, 'lucky_fill', f'Added {plain(amount)} {machine.coin} to the slot machine {machine.title}',
        _moving(user, house, machine.coin, amount), record=record,
    )


def _wait_for_prizes(machine):
    """A locked machine that an admin closed opens again as soon as it is filled. Returns whether it was one."""
    return bool(Machine.objects.filter(pk=machine.pk, status=Machine.STATUS_CLOSED, ran_empty=False).update(ran_empty=True))


@undo_for('lucky_fill')
def _undo_fill(action):
    """A machine that was closed for good stays closed, and what is left in it can go back."""
    if action.details.get('was_closed'):
        machine = Transfer.objects.select_related('machine__house').get(action=action).machine
        _locked(machine)
        Machine.objects.filter(pk=machine.pk, status=Machine.STATUS_CLOSED).update(ran_empty=False)


def add(machine_id, sats):
    """Coins that arrived for a machine. The casino has to be locked."""
    machine = Machine.objects.select_related('house').get(pk=machine_id)
    machine.pool_sats += sats
    settle_status(machine)
    play.save(machine, 'pool_sats', 'status', 'ran_empty')


def settle_status(machine):
    """Open a machine that ran empty as soon as it can pay the biggest win again."""
    if machine.status == Machine.STATUS_CLOSED and machine.ran_empty and play.highest_at(machine):
        machine.status, machine.ran_empty = Machine.STATUS_OPEN, False


def set_terms(machine, *, min_bet, max_bet, rate='1'):
    """New settings, for spins from now on. The old ones stay readable."""
    terms = read_terms(machine.house, machine.coin, min_bet, max_bet, rate)
    with transaction.atomic():
        _house, machine = _locked(machine)
        if terms == machine.terms:
            return machine
        machine.past_terms = [*machine.past_terms, {'terms': machine.terms, 'until': timezone.now().isoformat(timespec='seconds')}]
        machine.terms = terms
        if machine.status in (Machine.STATUS_OPEN, Machine.STATUS_PAUSED):
            _check_enough(machine)
        play.save(machine, 'terms', 'past_terms')
        return machine


def set_paused(machine, paused):
    change = {True: (Machine.STATUS_OPEN, Machine.STATUS_PAUSED), False: (Machine.STATUS_PAUSED, Machine.STATUS_OPEN)}[bool(paused)]
    Machine.objects.filter(pk=machine.pk, status=change[0]).update(status=change[1], updated_at=timezone.now())


def close(machine):
    """Take a machine off the floor. Send back what is left with return_rest()."""
    with transaction.atomic():
        house, machine = _locked(machine)
        if machine.status in (Machine.STATUS_OPEN, Machine.STATUS_PAUSED, Machine.STATUS_CLOSED):
            house.bank_sats += machine.trade_sats
            machine.trade_sats = 0
            machine.pool_sats += machine.sale_sats
            machine.sale_sats = 0
            if machine.pays_chips:
                house.bank_sats += machine.pool_sats
                machine.pool_sats = 0
            play.save(house, 'bank_sats')
            play.close_machine(machine)
    return machine


# ---------- What is left ----------

def rest_of(machine):
    """What a closed machine still has for the admin who filled it."""
    return coins(machine.pool_sats - machine.pool_sats % 10 ** (8 - machine.units)) if machine.owner_id else Decimal(0)


@on_its_network
def return_rest(house, machine):
    """Send what is left in a closed machine back to the wallet that filled it, which pays the network fee. Returns the ChainAction or None.

    What doesn't fit in one payment stays for the next time.
    """
    rest = rest_of(machine)
    amount = min(rest, bank.fits_at_once(house.pot.address, machine.coin, machine.units) or rest) if rest else rest
    if machine.status != Machine.STATUS_CLOSED or machine.ran_empty or not amount:
        return None
    # Something is still on its way in, and may open the machine again.
    if machine.transfers.filter(kind__in=(Transfer.KIND_FILL, Transfer.KIND_TRADE), settled_at=None, action__status__in=(
            *ChainAction.OPEN_STATUSES, ChainAction.STATUS_CONFIRMED)).exists():
        return None
    owner = machine.owner
    player = bank._payer(owner)
    build = AtomicTransaction(player)
    build.move(bank._pot(house), player.change, machine.coin, amount)

    def record(action):
        _house, locked = _locked(machine)
        if locked.status != Machine.STATUS_CLOSED or locked.ran_empty or rest_of(locked) != rest:
            raise ChainError('The machine changed in the meantime. Try again.')
        locked.pool_sats -= to_sats(amount)
        play.save(locked, 'pool_sats')
        Transfer.objects.create(house=house, machine=machine, kind=Transfer.KIND_EMPTY, coin=machine.coin, amount=amount, action=action)
    return bank._twice(lambda: perform(
        owner, 'lucky_empty', f'Got back {plain(amount)} {machine.coin} from the closed slot machine {machine.title}', build, record=record,
    ))


@undo_for('lucky_empty')
def _undo_return(action):
    transfer = Transfer.objects.select_related('house', 'machine').get(action=action)
    play.lock(transfer.house)
    add(transfer.machine_id, to_sats(transfer.amount))


def return_all(house=None):
    """Send back what is left in machines that an admin closed, of one casino or of the network in use. For the regular job.

    Yields each machine with the problem, or ''.
    """
    waiting = Machine.objects.filter(
        house__in=House.objects.filter(pk=house.pk) if house else House.objects.here(), status=Machine.STATUS_CLOSED, ran_empty=False, owner__isnull=False, pool_sats__gt=0,
    ).select_related('house__pot', 'owner')
    for machine in waiting:
        if rest_of(machine):
            try:
                return_rest(machine.house, machine)
                yield machine, ''
            except ChainError as exc:
                yield machine, str(exc)
