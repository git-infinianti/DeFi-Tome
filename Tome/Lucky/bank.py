"""The money of a casino, on the Evrmore network that it was opened on.

Its coins lie at one address, the pot. Chips move between a player's wallet and their seat in one transaction, for which
the player pays the network fee. Bets need none.

Players buy chips from the bank for EVR. A fifth of it goes to the admins of the site in the same transaction. The rest goes
to an address of its own, the till, and is the jackpot of all slot machines. The casino never buys chips back. All other
prizes are coins that were made on Evrmore, never EVR.
"""
from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_UP, Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from Casino.limits import SpendingLimitReached, check_player, check_spend, release_spend
from Chain import asset_guide
from Media.asset_metadata import build_asset_metadata, store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Chain import ledger
from Chain.actions import perform, undo_for
from Chain.chain import (
    EVR,
    AtomicTransaction,
    Party,
    ChainError,
    balance,
    coin_units,
    new_vault,
    normalize_coin,
    parse_amount,
    spendable_outputs,
    to_amount,
    to_sats,
    user_addresses,
    user_party,
)
from Chain.issuer import METADATA_VERSION, require_issuer, treasury_party
from Chain.models import ChainAction
from Quibloom import coin as quibloom
from Quibloom.models import Garden
from Settings import coin_supply
from Tome.rpc_client import get_current_network_mode

from . import daily, guests, holdem, machines, options as casino_options, play, proof
from .models import DailyPool, Entry, House, Machine, Purse, Transfer
from .network import on_its_network
from .proof import coins, plain

SUPPLY = 1_000_000_000
# The network refuses to send a tiny amount of EVR.
LEAST_EVR = casino_options.LEAST_EVR
# At most this part of the reward fund of a Quibloom game can start a casino, so that care is still paid.
MOST_OF_FUND = Decimal('0.25')


# ---------- Opening a casino ----------

def create_house(user, *, title, source, coin='', garden=None, new_name='CHIP', new_supply=SUPPLY, new_units=0, deposit=None,
                 options=None, details=None):
    """Open a casino, paid by user. Returns the House.

    source: House.FROM_NEW makes new_supply of a coin, all for the bank. FROM_WALLET puts a deposit of the user's own coins
    in the bank. FROM_GARDEN moves a deposit from the reward fund of a Quibloom game, whose coin is then used.
    garden: the Quibloom game to link, also without taking anything from it.
    """
    title = _read_title(title)
    if source not in dict(House.SOURCES):
        raise ChainError('Choose where the chips come from.')
    if source == House.FROM_NEW:
        issuer = require_issuer()
        coin, units, amount = quibloom._read_new_coin(issuer, new_name, new_supply, new_units)
    else:
        if source == House.FROM_GARDEN:
            coin = _require_garden(garden).coin
        coin = normalize_coin(coin)
        units, amount = coin_units(coin), parse_amount(deposit or 0, coin, 'The bank')
    if coin == EVR:
        raise ChainError('A casino needs a coin that was made on Evrmore. EVR can only be used to buy chips.')
    if garden is not None and garden.network_mode != get_current_network_mode():
        raise ChainError('This Quibloom game is on the other network.')
    try:
        values = casino_options.to_json(casino_options.read(options or {}, units))
    except casino_options.OptionError as exc:
        raise ChainError(str(exc)) from exc

    payer, pot = user_party(user), new_vault()
    till = new_vault() if Decimal(values['chip_price']) else None
    rules_hash, cid = proof.rules_hash(values, coin), ''
    build = AtomicTransaction(payer)
    if source == House.FROM_NEW:
        reissuable = coin_supply.new_coins_reissuable()
        cid = _publish(
            coin, default_details(title, coin) if details is None else details,
            _economy(title, pot, till, amount, values, rules_hash, reissuable),
        )
        build.issue_asset(
            'sub', coin, pot.address, quantity=int(amount), units=units, metadata_cid=cid, owner=treasury_party(issuer),
            reissuable=reissuable,
        )
        summary = f'Opened {title} with the new coin {coin}'
    elif source == House.FROM_GARDEN:
        most = most_from_garden(garden)
        if amount > most:
            raise ChainError(f'At most {plain(most)} {garden.coin_name} can come from the reward fund of {garden.title}.')
        build.move(Party(keys={garden.pot.address: garden.pot.wif}, change=garden.pot.address), pot.address, coin, amount)
        summary = f'Opened {title} with {plain(amount)} {coin} from the reward fund of {garden.title}'
    else:
        build.move(payer, pot.address, coin, amount)
        summary = f'Opened {title} with {plain(amount)} {coin}'

    minted = ledger.prepare(
        ledger.MINT, coin=coin, amount=amount, place='lucky', what=f'Made the first {plain(amount)} {coin} for the casino {title}',
        by=ledger.ADMIN, facts={'rules_hash': rules_hash, 'metadata': cid, 'to': 'the bank of the casino'},
    ) if source == House.FROM_NEW else None

    def record(action):
        house = House.objects.create(
            title=title, coin=coin, coin_name=quibloom.coin_title(coin), units=units, source=source, garden=garden, options=values,
            rules_hash=rules_hash, metadata_cid=cid, pot=pot, till=till, bank_sats=to_sats(amount), created_by=user,
            open_action=action,
        )
        machines.open_first(house)
        if minted:
            minted.place = f'lucky:{house.pk}'
            minted.write(action)
    action = perform(user, 'lucky_open', summary, build, record=record)
    return House.objects.select_related('pot', 'till', 'garden', 'open_action').get(open_action=action)


@undo_for('lucky_open')
def _undo_create(action):
    Machine.objects.filter(house__open_action=action).update(status=Machine.STATUS_FAILED, pool_sats=0)
    for house in House.objects.filter(open_action=action):
        suffix = f' (failed {house.pk})'
        # So that the title can be used again.
        House.objects.filter(pk=house.pk).update(
            status=House.STATUS_FAILED, bank_sats=0, title=house.title[:60 - len(suffix)] + suffix,
        )


def _read_title(value):
    title = ' '.join(str(value or '').split())
    if not 1 <= len(title) <= 60:
        raise ChainError('Give the casino a name of at most 60 characters.')
    if House.objects.here().filter(title__iexact=title).exists():
        raise ChainError('There already is a casino with that name.')
    return title


def _require_garden(garden):
    if garden is None or garden.status not in (Garden.STATUS_OPEN, Garden.STATUS_PAUSED):
        raise ChainError('Choose a Quibloom game that is open.')
    return garden


def most_from_garden(garden):
    """What a casino can take from a reward fund: a quarter, and never what players have earned already."""
    held = balance(garden.pot.address, garden.coin)
    earned = sum(coins(keeper.earned_sats + keeper.care_sats) for keeper in garden.keepers.all())
    return quibloom._round_down(max(Decimal(0), min(held * MOST_OF_FUND, held - earned)), garden.units)


def default_details(title, coin):
    """The metadata of a new coin, for an admin to change."""
    return {
        'name': quibloom.coin_title(coin), 'type': 'Tokens',
        'description': (
            f'The chips of {title}, a casino with slot machines and card games. Every payout carries a proof with which anyone can '
            'play its rounds again. Players can lose what they bet.'
        ),
    }


def _publish(coin, details, terms):
    try:
        metadata = build_asset_metadata(coin, details)
    except ValueError as exc:
        raise ChainError(str(exc)) from exc
    try:
        metadata = asset_guide.finish(
            {**metadata, 'practice': {'version': METADATA_VERSION, 'network': get_current_network_mode(), **terms}}, 'sub',
            'The chips of a casino in the night district of Quib Frontier. Players bet them, and every payout carries a proof of its rounds.',
            game=asset_guide.FRONTIER, proof='"practice" holds the rules of the casino. Each payout sends its proof as the message of its transfer.',
        )
    except ValueError as exc:
        raise ChainError(str(exc)) from exc
    try:
        return store_asset_metadata(metadata)
    except StorageUnavailable as exc:
        raise ChainError(
            'The details of the coin could not be stored, because file storage (IPFS) is off. Nothing was sent. Try again later.'
        ) from exc


def _economy(title, pot, till, supply, values, rules_hash, reissuable=False):
    """The rules of a new coin, for its metadata."""
    sales = {
        'chip_price_evr': values['chip_price'],
        'selling': 'The casino never buys chips back and promises no value. Players can sell them to others.',
        'evr_of_sales': '20% goes to the admins of the site and 80% into the jackpot, which players can win on the slot machines.',
        'jackpot': till.address if till else '',
    }
    return {
        'agreement': 'casino chips', 'casino': title, 'supply': plain(supply), 'more_can_be_made': bool(reissuable),
        'making_more': coin_supply.more_can_be_made_text(reissuable),
        'bank': pot.address, 'start': 'The whole supply starts in the bank of the casino. Nobody received any beforehand.',
        'betting': 'Every game says how much of all bets comes back in the long run. It is less than was bet. A bet is only taken when the '
                   'biggest win can be paid.',
        **(sales if Decimal(values['chip_price']) else {}), 'options': values, 'rules_hash': rules_hash,
    }


# ---------- Running a casino ----------

def refresh_house(house):
    """A casino is ready once what paid for it is in a block. It waits, paused, until an admin joins it to a town (district.py)."""
    House.objects.filter(
        pk=house.pk, status=House.STATUS_SETTING_UP, open_action__status=ChainAction.STATUS_CONFIRMED,
    ).update(status=House.STATUS_PAUSED)
    machines.refresh(house)
    house.refresh_from_db(fields=['status'])
    return house


def _require_ready(house):
    """A casino whose coins are on the network, also while it is paused."""
    if refresh_house(house).status == House.STATUS_SETTING_UP:
        raise ChainError('This casino is being set up. Try again in about a minute.')
    if house.status == House.STATUS_FAILED:
        raise ChainError('This casino could not be set up.')
    return house


def _require_open(house):
    if _require_ready(house).status == House.STATUS_PAUSED:
        from . import district
        raise ChainError(district.closed_text(house) or 'This casino is paused. You can still cash out.')
    return house


def set_paused(house, paused):
    _require_ready(house)
    if not paused:
        from . import district
        if district.of_house(house) is None:
            raise ChainError('A casino only opens as the night district of a town. Join it to a town of Quib Frontier first.')
    House.objects.filter(pk=house.pk).update(status=House.STATUS_PAUSED if paused else House.STATUS_OPEN)
    house.refresh_from_db(fields=['status'])


@on_its_network
def deposit(user, house, amount):
    """Add more of the coin to the bank."""
    _require_ready(house)
    amount = parse_amount(amount, house.coin)
    player = _payer(user, house.coin, amount)
    build = AtomicTransaction(player)
    build.move(player, house.pot.address, house.coin, amount)

    def record(action):
        Transfer.objects.create(house=house, kind=Transfer.KIND_DEPOSIT, coin=house.coin, amount=amount, action=action)
    return perform(user, 'lucky_deposit', f'Added {plain(amount)} {house.coin} to the bank of {house.title}', build, record=record)


def can_withdraw(house):
    """A bank that holds the whole supply of a coin, or came from a reward fund, is there for the players."""
    return house.source == House.FROM_WALLET


@on_its_network
def withdraw(user, house, amount):
    """Take coins out of the bank. Never what belongs to players, and only while nobody can bet against it."""
    _require_ready(house)
    if not can_withdraw(house):
        raise ChainError('The bank of this casino can\'t be taken out. It is only there to pay players.')
    if house.status != House.STATUS_PAUSED:
        raise ChainError('Pause the casino first, so that nobody bets against a bank that is leaving.')
    amount = parse_amount(amount, house.coin)
    _check_bank_has(house, amount)
    player = _payer(user)
    build = AtomicTransaction(player)
    build.move(_pot(house), player.change, house.coin, amount)

    def record(action):
        locked = play.lock(house)
        if locked.status != House.STATUS_PAUSED:
            raise ChainError('Pause the casino first.')
        _check_bank_has(locked, amount)
        locked.bank_sats -= to_sats(amount)
        play.save(locked, 'bank_sats')
        Transfer.objects.create(house=house, kind=Transfer.KIND_WITHDRAW, coin=house.coin, amount=amount, action=action)
    return _twice(lambda: perform(
        user, 'lucky_withdraw', f'Took {plain(amount)} {house.coin} from the bank of {house.title}', build, record=record,
    ))


def _check_bank_has(house, amount):
    free = house.bank_sats - play.at_risk(house)
    if free < to_sats(amount):
        raise ChainError(f'The bank has {plain(coins(free))} {house.coin_name} that nobody is playing for.')


@undo_for('lucky_withdraw')
def _undo_withdraw(action):
    transfer = Transfer.objects.select_related('house').get(action=action)
    house = play.lock(transfer.house)
    house.bank_sats += to_sats(transfer.amount)
    play.save(house, 'bank_sats')


@on_its_network
def check_money(house):
    """What should be at the addresses of a casino, and what is. Payments that are on their way can make a short difference."""
    house.refresh_from_db()
    chip, tables = house.coin, on_tables(house)
    seats = sum(house.seats.values_list('balance_sats', flat=True))
    pools, wheel, purses = defaultdict(int), defaultdict(int), defaultdict(int)
    for coin, sats, for_sale in house.machines.values_list('coin', 'pool_sats', 'sale_sats'):
        pools[coin] += sats + for_sale
    for coin, sats in DailyPool.objects.filter(wheel__house=house).values_list('coin', 'pool_sats'):
        wheel[coin] += sats
    for coin, sats in Purse.objects.filter(seat__house=house).values_list('coin', 'balance_sats'):
        purses[coin] += sats
    # Won jackpots lie at the address of the jackpot until they are collected.
    in_pot = {*pools, *wheel, *purses, chip} - {EVR}
    owed = {coin: pools[coin] + wheel[coin] + purses[coin] for coin in in_pot}
    owed[chip] += house.bank_sats + seats + tables + sum(house.machines.values_list('trade_sats', flat=True))
    return {
        'bank': coins(house.bank_sats), 'players': coins(seats + tables),
        # Of every coin that the casino holds: what should be there, and what is.
        'coins': [
            {'coin': coin, 'machines': coins(pools[coin]), 'wheel': coins(wheel[coin]), 'purses': coins(purses[coin]), 'should': coins(owed[coin]),
             'pot': balance(house.pot.address, coin)}
            for coin in sorted(owed, key=lambda one: (one != chip, one)) if owed[coin] or coin == chip
        ],
        'jackpot': coins(house.till_sats), 'till_should': coins(house.till_sats + purses.get(EVR, 0)), 'till': balance(house.till.address, EVR) if house.till else Decimal(0),
    }


def on_tables(house):
    """Chips that lie on Hold'em tables, which belong to their players. In satoshis."""
    return holdem.on_tables(house)


# ---------- What all payments need ----------

def _pot(house):
    # Not a vault_party: that would spend the whole pot each time, so only one player at once could.
    return Party(keys={house.pot.address: house.pot.wif}, change=house.pot.address)


def fits_at_once(address, coin, units):
    """How much of a coin one payment can take from an address. Many small payments lie there in many pieces, and only so many fit."""
    return quibloom._round_down(quibloom._spendable([address], coin), units)


def _twice(send):
    return quibloom._twice(send)


def _payer(user, coin=None, amount=0):
    """The wallet of someone who has enough of a coin, and some EVR for the network fee."""
    if coin:
        held = quibloom._spendable(user_addresses(user), coin)
        if held < amount:
            raise ChainError(f'This takes {plain(amount)} {coin}, and you have {plain(held)} in your wallet.')
    player = user_party(user)
    quibloom._check_can_pay(player)
    return player


def _check_may_bet(user):
    try:
        check_player(user)
    except SpendingLimitReached as exc:
        raise ChainError(str(exc)) from exc


def _check_no_loan(house, user):
    """In a night district, nobody brings coins while a loan of theirs runs in its town (district.py)."""
    from .district import loan_problem
    problem = loan_problem(house, user)
    if problem:
        raise ChainError(problem)


def _spending(user, evr, send):
    """Send EVR of a player into the casino, unless their own daily limit or break forbids it."""
    try:
        reservation = check_spend(user, evr)
    except SpendingLimitReached as exc:
        raise ChainError(str(exc)) from exc
    try:
        return send()
    finally:
        release_spend(reservation)


@on_its_network
def fees(house, user):
    """About what the network asks for each thing, in EVR, and what the player has in their wallet."""
    addresses = user_addresses(user)
    evr = spendable_outputs(addresses, EVR)
    def about(inputs, more=0):
        return quibloom.fee_for(quibloom.INPUT_BYTES * inputs + 260 + more).quantize(Decimal('0.0001'), ROUND_UP)
    return {
        'buy': about(2), 'bring': about(3), 'cash_out': about(3),
        'wallet_evr': to_amount(sum(output.sats for output in evr)), 'wallet_coin': balance(addresses, house.coin),
    }


# ---------- Chips in ----------

def evr_for(house, amount):
    """What chips cost."""
    return (house.rules['chip_price'] * amount).quantize(Decimal('0.00000001'), ROUND_UP)


ADMIN_PART = Decimal('0.2')


def admins():
    """Everyone who runs this site at the moment. The account of the site itself, which holds the pots and tills, is nobody."""
    return get_user_model().objects.filter(Q(is_staff=True) | Q(is_superuser=True), is_active=True).exclude(username='system').order_by('pk')


def split_sale(evr):
    """The part of the admins in what is paid for chips: {address: EVR}, the same for each."""
    addresses = [address for address in map(_address_of, admins()) if address]
    if not addresses:
        return {}
    share = (evr * ADMIN_PART / len(addresses)).quantize(Decimal('0.00000001'), ROUND_DOWN)
    if share < LEAST_EVR:
        raise ChainError(f'Buy chips for at least {plain(LEAST_EVR / ADMIN_PART * len(addresses))} EVR.')
    return dict.fromkeys(addresses, share)


def _address_of(user):
    try:
        return user_party(user).change
    except ChainError:
        # Someone without a wallet can't be paid.
        return None


@on_its_network
def buy(house, user, amount):
    """Buy chips from the bank for EVR. They are at the seat once the payment is in a block. Returns the Transfer."""
    _require_open(house)
    if not house.sells_chips:
        raise ChainError('This casino doesn\'t sell chips.')
    amount = parse_amount(amount, house.coin)
    evr = evr_for(house, amount)
    seat = play.seat_of(house, user)
    shares = split_sale(evr)

    def record(action):
        locked = play.lock(house)
        if locked.bank_sats - play.at_risk(locked) < to_sats(amount):
            raise ChainError('The bank doesn\'t have so many chips to sell right now.')
        # Set aside, so that the bank doesn't promise them to anybody else.
        locked.bank_sats -= to_sats(amount)
        play.save(locked, 'bank_sats')
        Transfer.objects.create(house=house, seat=seat, kind=Transfer.KIND_BUY, coin=house.coin, amount=amount, evr=evr, action=action,
                                to_admins_sats=to_sats(sum(shares.values())))

    def send():
        player = _payer(user, EVR, evr)
        build = AtomicTransaction(player)
        for address, share in shares.items():
            build.move(player, address, EVR, share)
        build.move(player, house.till.address, EVR, evr - sum(shares.values()))
        return perform(
            user, 'lucky_buy', f'Bought {plain(amount)} {house.coin_name} for {plain(evr)} EVR at {house.title}', build, record=record,
        )
    return Transfer.objects.select_related('action').get(action=_spending(user, evr, send))


@undo_for('lucky_buy')
def _undo_buy(action):
    transfer = Transfer.objects.select_related('house').get(action=action)
    house = play.lock(transfer.house)
    house.bank_sats += to_sats(transfer.amount)
    play.save(house, 'bank_sats')


@on_its_network
def bring(house, user, amount):
    """Bring coins from a wallet to the seat. Returns the Transfer."""
    _require_open(house)
    amount = parse_amount(amount, house.coin)
    _check_may_bet(user)
    _check_no_loan(house, user)
    seat = play.seat_of(house, user)

    def record(action):
        Transfer.objects.create(house=house, seat=seat, kind=Transfer.KIND_BRING, coin=house.coin, amount=amount, action=action)

    player = _payer(user, house.coin, amount)
    build = AtomicTransaction(player)
    build.move(player, house.pot.address, house.coin, amount)
    action = perform(user, 'lucky_bring', f'Brought {plain(amount)} {house.coin_name} to {house.title}', build, record=record)
    return Transfer.objects.select_related('action').get(action=action)


def settle(house=None, user=None):
    """Count what came in and is in a block. Each once, and safe to run at any time."""
    waiting = Transfer.objects.filter(
        settled_at=None, kind__in=Transfer.INCOMING, action__status=ChainAction.STATUS_CONFIRMED,
    ).select_related('house', 'seat', 'action')
    if house is not None:
        waiting = waiting.filter(house=house)
    if user is not None:
        waiting = waiting.filter(seat__user=user)
    for transfer in waiting.order_by('id'):
        _settle(transfer)


def _settle(transfer):
    with transaction.atomic():
        house = play.lock(transfer.house)
        if not guests.can_settle(house, transfer):
            return
        # Someone else may have settled it before the lock.
        if not Transfer.objects.filter(pk=transfer.pk, settled_at=None).update(settled_at=timezone.now()):
            return
        sats = to_sats(transfer.amount)
        if transfer.kind == Transfer.KIND_DEPOSIT:
            house.bank_sats += sats
            play.save(house, 'bank_sats')
            return
        if transfer.kind == Transfer.KIND_FILL and transfer.daily_pool_id:
            daily.add(transfer.daily_pool_id, sats)
            return
        if transfer.kind == Transfer.KIND_FILL:
            machines.add(transfer.machine_id, sats)
            return
        if transfer.kind == Transfer.KIND_TRADE:
            machines.add(transfer.machine_id, to_sats(transfer.got))
            return
        seat = play.fresh(transfer.seat)
        play.close_empty(seat)
        if guests.is_from_guest(transfer):
            guests.settle(house, seat, transfer)
        if transfer.kind == Transfer.KIND_FEES:
            return
        play.add_entry(seat, Entry.KIND_BUY if transfer.evr else Entry.KIND_BRING, sats, txid=transfer.action.txid)
        if transfer.evr:
            # Only chips bought with EVR can win the jackpot. Brought in, they may have been farmed (bought.py).
            seat.bought_sats += sats
            play.save(seat, 'bought_sats')
        if transfer.evr and house.till:
            house.till_sats += to_sats(transfer.evr) - transfer.to_admins_sats
            play.save(house, 'till_sats')


# ---------- Out to the wallet ----------

@on_its_network
def cash_out(house, user, amount=None, coin=None):
    """Move chips, or another coin that was won here, to the player's wallet, all of it without an amount. Returns the Transfer."""
    _require_ready(house)
    return _twice(lambda: _pay_out(house, user, coin or house.coin, amount))


@dataclass(frozen=True)
class Proven:
    """What is about to be paid out, and the state that it was worked out from."""

    amount: Decimal
    document: dict
    entries: list
    books: list


def _held(seat, coin):
    """Where a coin of a player is kept: the seat itself for chips, or a purse. None for a coin they never won."""
    return seat if coin == seat.house.coin else seat.purses.filter(coin=coin).first()


def most_out(seat, coin=None):
    """The most that can leave, in what the coin can be divided into."""
    held = _held(seat, coin or seat.house.coin)
    if not held:
        return Decimal(0)
    most = coins(held.balance_sats)
    if coin == EVR and guests.guest_of(seat.user):
        # The network fee comes out of the same EVR.
        most = max(most - guests.fee_for(seat.house, EVR), Decimal(0))
    return quibloom._round_down(most, _units(seat, held))


def _units(seat, held):
    return seat.house.units if held is seat else held.units


def _pay_out(house, user, coin, typed, elsewhere=None):
    """elsewhere: (address, then) to send it to another address of this site for the player, the pot of the town of a night district
    (district.py). then(action, amount) writes down there what is coming, in the same transaction as the payment."""
    typed = None if typed in (None, '') else parse_amount(typed, coin)
    seat = play.seat_of(house, user)
    _check_out(seat, coin, typed)
    guest = guests.require_here(user)
    # A guest has no wallet here. The till pays the network fee for them, out of what they set aside.
    player, to_address = (guests.payer(house), guest.address) if guest else ((party := _payer(user)), party.change)
    if elsewhere:
        if guest or coin == EVR:
            raise ChainError('This only goes to your wallet.')
        to_address = elsewhere[0]
    fits = fits_at_once(house.till.address if coin == EVR else house.pot.address, coin, _units(seat, _held(seat, coin)))
    if guest and coin == EVR:
        fits -= guests.fee_for(house, EVR)
    proven = _prove(house, seat, coin, typed, to_address, fits)
    is_right, _findings = proof.check_proof(proven.document)
    if not is_right:
        raise ChainError('Your rounds don\'t add up when they are played again, so nothing was sent. Please tell the site admin.')
    # Slow, so not while anything is locked. record() checks that it still holds.
    try:
        cid = store_asset_metadata(proven.document)
    except StorageUnavailable as exc:
        raise ChainError(
            'The proof of your rounds could not be saved, because file storage (IPFS) is off. Nothing was sent, and what you have is '
            'still at your seat. Try again later.'
        ) from exc
    name = house.coin_name if coin == house.coin else quibloom.coin_title(coin)
    if coin == EVR:
        # Only assets can carry a message, so with a jackpot the same 32 bytes go in an output of their own.
        build = quibloom.GameTransaction(player, quibloom.cid_digest(cid))
        till = player if guest else Party(keys={house.till.address: house.till.wif}, change=house.till.address)
        build.move(till, to_address, EVR, proven.amount)
    else:
        build = AtomicTransaction(player)
        build.move(_pot(house), to_address, coin, proven.amount, message=cid)

    def record(action):
        play.lock(house)
        now = play.fresh(seat)
        _check_out(now, coin, typed)
        if _unproven(now) != (proven.entries, proven.books) or proof.ends(now) != proven.document['end']:
            raise ChainError('You played on in the meantime. Try again.')
        held = _held(now, coin)
        held.balance_sats -= to_sats(proven.amount)
        play.save(held, 'balance_sats')
        if guest:
            guests.charge(now, action.fee_evr)
        # The next proof starts from here, for every coin.
        now.refresh_from_db()
        now.carried_sats, now.carried_bought_sats = now.balance_sats, now.bought_sats
        play.save(now, 'carried_sats', 'carried_bought_sats')
        now.purses.update(carried_sats=F('balance_sats'))
        transfer = Transfer.objects.create(
            house=house, seat=seat, kind=Transfer.KIND_CASH_OUT, coin=coin, amount=proven.amount, action=action, proof_cid=cid,
            proof=proven.document,
        )
        now.entries.filter(pk__in=proven.entries).update(transfer=transfer)
        now.books.filter(pk__in=proven.books).update(transfer=transfer)
        if elsewhere:
            elsewhere[1](action, proven.amount)
    where = 'into town' if elsewhere else 'to the wallet'
    action = perform(user, 'lucky_cash_out', f'Moved {plain(proven.amount)} {name} from {house.title} {where}', build, record=record)
    return Transfer.objects.select_related('action').get(action=action)


def _check_out(seat, coin, typed):
    # One at a time, so that a payment that fails after all can always be taken back.
    if seat.transfers.filter(kind=Transfer.KIND_CASH_OUT, action__status__in=ChainAction.OPEN_STATUSES).exists():
        raise ChainError('Your last payment is still on its way. Try again in about a minute.')
    if seat.rounds.filter(is_done=False).exists():
        raise ChainError('Finish your round first.')
    most = most_out(seat, coin)
    if not most:
        raise ChainError('You have nothing of that here that can be moved to your wallet.')
    if typed is not None and typed > most:
        raise ChainError(f'You can move at most {plain(most)} to your wallet.')


def _unproven(seat):
    return (
        list(proof.open_entries(seat).values_list('pk', flat=True)), list(proof.open_books(seat).values_list('pk', flat=True)),
    )


def _prove(house, seat, coin, typed, to_address, fits):
    with transaction.atomic():
        play.lock(house)
        seat = play.fresh(seat)
        _check_out(seat, coin, typed)
        play.end_book(seat)
        amount = most_out(seat, coin) if typed is None else typed
        if 0 < fits < amount:
            if typed is not None:
                raise ChainError(f'At most {plain(fits)} fits in one payment. Move that first, and the rest after it.')
            # The rest stays at the seat for the next time.
            amount = fits
        entries, books = _unproven(seat)
        if coin == EVR and amount < LEAST_EVR:
            raise ChainError(f'The network does not send less than {LEAST_EVR} EVR.')
        document = proof.build_proof(seat, coin, to_sats(amount), to_address)
        return Proven(amount=amount, document=document, entries=entries, books=books)


@undo_for('lucky_cash_out')
def _undo_cash_out(action):
    """What was paid is back at the seat, and the next proof tells again of all that this one did."""
    transfer = Transfer.objects.select_related('house', 'seat').get(action=action)
    play.lock(transfer.house)
    seat = play.fresh(transfer.seat)
    started = transfer.proof['start']
    seat.carried_sats = to_sats(started.get(transfer.house.coin, 0))
    play.save(seat, 'carried_sats')
    for purse in seat.purses.all():
        purse.carried_sats = to_sats(started.get(purse.coin, 0))
        play.save(purse, 'carried_sats')
    held = _held(seat, transfer.coin)
    held.balance_sats += to_sats(transfer.amount)
    play.save(held, 'balance_sats')
    if 'bought' in transfer.proof:
        seat.refresh_from_db()
        seat.carried_bought_sats = to_sats(transfer.proof['bought']['start'])
        # The bought chips that the payment took come back with it.
        seat.bought_sats += proof.bought_taken(transfer.proof)
        play.save(seat, 'carried_bought_sats', 'bought_sats')
    if guests.guest_of(seat.user):
        guests.give_back(seat, action.fee_evr)
    transfer.entries.update(transfer=None)
    transfer.books.update(transfer=None)
