"""The money of a casino, on the Evrmore network that it was opened on.

Its coins lie at one address, the pot. What players paid for chips is EVR at another, the reserve. Chips move between
a player's wallet and their seat in one transaction, for which the player pays the network fee. Bets need none.

The reserve can always pay for every chip that can be sold back: that is only ever a chip that somebody bought, at the
price that they paid, and only as far as they did not lose it since. Chips that were won or earned have no claim on it.
"""
from dataclasses import dataclass
from decimal import ROUND_UP, Decimal

from django.db import transaction
from django.utils import timezone

from Casino.limits import SpendingLimitReached, check_spend, release_spend
from Media.asset_metadata import build_asset_metadata, store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Practice.actions import perform, undo_for
from Practice.chain import (
    EVR,
    AtomicTransaction,
    Party,
    PracticeError,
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
from Practice.issuer import METADATA_VERSION, require_issuer, treasury_party
from Practice.models import ChainAction
from Quibloom import coin as quibloom
from Quibloom.models import Garden
from Tome.rpc_client import get_current_network_mode

from . import options as casino_options, play, proof
from .models import Entry, House, Transfer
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
        raise PracticeError('Choose where the chips come from.')
    if source == House.FROM_NEW:
        issuer = require_issuer()
        coin, units, amount = quibloom._read_new_coin(issuer, new_name, new_supply, new_units)
    else:
        if source == House.FROM_GARDEN:
            coin = _require_garden(garden).coin
        coin = normalize_coin(coin)
        units, amount = coin_units(coin), parse_amount(deposit or 0, coin, 'The bank')
    if garden is not None and garden.network_mode != get_current_network_mode():
        raise PracticeError('This Quibloom game is on the other network.')
    try:
        values = casino_options.to_json(casino_options.read(options or {}, units))
    except casino_options.OptionError as exc:
        raise PracticeError(str(exc)) from exc

    payer, pot = user_party(user), new_vault()
    reserve = new_vault() if coin != EVR and Decimal(values['chip_price']) else None
    rules_hash, cid = proof.rules_hash(values, coin), ''
    build = AtomicTransaction(payer)
    if source == House.FROM_NEW:
        cid = _publish(coin, default_details(title, coin) if details is None else details, _economy(title, pot, reserve, amount, values, rules_hash))
        build.issue_asset(
            'sub', coin, pot.address, quantity=int(amount), units=units, metadata_cid=cid, owner=treasury_party(issuer),
        )
        summary = f'Opened {title} with the new coin {coin}'
    elif source == House.FROM_GARDEN:
        most = most_from_garden(garden)
        if amount > most:
            raise PracticeError(f'At most {plain(most)} {garden.coin_name} can come from the reward fund of {garden.title}.')
        build.move(Party(keys={garden.pot.address: garden.pot.wif}, change=garden.pot.address), pot.address, coin, amount)
        summary = f'Opened {title} with {plain(amount)} {coin} from the reward fund of {garden.title}'
    else:
        build.move(payer, pot.address, coin, amount)
        summary = f'Opened {title} with {plain(amount)} {coin}'

    def record(action):
        House.objects.create(
            title=title, coin=coin, coin_name=quibloom.coin_title(coin), units=units, source=source, garden=garden, options=values,
            rules_hash=rules_hash, metadata_cid=cid, pot=pot, reserve=reserve, bank_sats=to_sats(amount), created_by=user,
            open_action=action,
        )
    action = perform(user, 'lucky_open', summary, build, record=record)
    return House.objects.select_related('pot', 'reserve', 'garden', 'open_action').get(open_action=action)


@undo_for('lucky_open')
def _undo_create(action):
    for house in House.objects.filter(open_action=action):
        suffix = f' (failed {house.pk})'
        # So that the title can be used again.
        House.objects.filter(pk=house.pk).update(
            status=House.STATUS_FAILED, bank_sats=0, title=house.title[:60 - len(suffix)] + suffix,
        )


def _read_title(value):
    title = ' '.join(str(value or '').split())
    if not 1 <= len(title) <= 60:
        raise PracticeError('Give the casino a name of at most 60 characters.')
    if House.objects.here().filter(title__iexact=title).exists():
        raise PracticeError('There already is a casino with that name.')
    return title


def _require_garden(garden):
    if garden is None or garden.status not in (Garden.STATUS_OPEN, Garden.STATUS_PAUSED):
        raise PracticeError('Choose a Quibloom game that is open.')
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
        raise PracticeError(str(exc)) from exc
    try:
        return store_asset_metadata({**metadata, 'practice': {'version': METADATA_VERSION, 'network': get_current_network_mode(), **terms}})
    except StorageUnavailable as exc:
        raise PracticeError(
            'The details of the coin could not be stored, because file storage (IPFS) is off. Nothing was sent. Try again later.'
        ) from exc


def _economy(title, pot, reserve, supply, values, rules_hash):
    """The rules of a new coin, for its metadata."""
    return {
        'agreement': 'casino chips', 'casino': title, 'supply': plain(supply), 'more_can_be_made': False,
        'bank': pot.address, 'start': 'The whole supply starts in the bank of the casino. Nobody received any beforehand.',
        'betting': 'Every game says how much of all bets comes back in the long run. It is less than was bet. A bet is only taken when the '
                   'bank can pay the biggest win.',
        **({
            'chip_price_evr': values['chip_price'], 'reserve': reserve.address,
            'selling_back': 'Players can sell back what they bought and did not lose, at the price they paid. The EVR for that lies at the '
                            'reserve address. Chips that were won can not be sold back.',
            'dividends': 'The EVR of chips that were bought and lost goes to the holders of this coin, each by how much they hold.',
        } if reserve else {}),
        'options': values, 'rules_hash': rules_hash,
    }


# ---------- Running a casino ----------

def refresh_house(house):
    """Open a casino once what paid for it is in a block."""
    House.objects.filter(
        pk=house.pk, status=House.STATUS_SETTING_UP, open_action__status=ChainAction.STATUS_CONFIRMED,
    ).update(status=House.STATUS_OPEN)
    house.refresh_from_db(fields=['status'])
    return house


def _require_ready(house):
    """A casino whose coins are on the network, also while it is paused."""
    if refresh_house(house).status == House.STATUS_SETTING_UP:
        raise PracticeError('This casino is being set up. Try again in about a minute.')
    if house.status == House.STATUS_FAILED:
        raise PracticeError('This casino could not be set up.')
    return house


def _require_open(house):
    if _require_ready(house).status == House.STATUS_PAUSED:
        raise PracticeError('This casino is paused. You can still cash out.')
    return house


def set_paused(house, paused):
    _require_ready(house)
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
        Transfer.objects.create(house=house, kind=Transfer.KIND_DEPOSIT, amount=amount, action=action)
    return perform(user, 'lucky_deposit', f'Added {plain(amount)} {house.coin} to the bank of {house.title}', build, record=record)


def can_withdraw(house):
    """A bank that holds the whole supply of a coin, or came from a reward fund, is there for the players."""
    return house.source == House.FROM_WALLET


@on_its_network
def withdraw(user, house, amount):
    """Take coins out of the bank. Never what belongs to players, and only while nobody can bet against it."""
    _require_ready(house)
    if not can_withdraw(house):
        raise PracticeError('The bank of this casino can\'t be taken out. It is only there to pay players.')
    if house.status != House.STATUS_PAUSED:
        raise PracticeError('Pause the casino first, so that nobody bets against a bank that is leaving.')
    amount = parse_amount(amount, house.coin)
    _check_bank_has(house, amount)
    player = _payer(user)
    build = AtomicTransaction(player)
    build.move(_pot(house), player.change, house.coin, amount)

    def record(action):
        locked = play.lock(house)
        if locked.status != House.STATUS_PAUSED:
            raise PracticeError('Pause the casino first.')
        _check_bank_has(locked, amount)
        locked.bank_sats -= to_sats(amount)
        play.save(locked, 'bank_sats')
        Transfer.objects.create(house=house, kind=Transfer.KIND_WITHDRAW, amount=amount, action=action)
    return _twice(lambda: perform(
        user, 'lucky_withdraw', f'Took {plain(amount)} {house.coin} from the bank of {house.title}', build, record=record,
    ))


def _check_bank_has(house, amount):
    free = house.bank_sats - play.at_risk(house)
    if free < to_sats(amount):
        raise PracticeError(f'The bank has {plain(coins(free))} {house.coin_name} that nobody is playing for.')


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
    seats, tables = sum(house.seats.values_list('balance_sats', flat=True)), on_tables(house)
    # Sold back and not in a block yet: nobody's for a moment.
    sold = sum(house.transfers.filter(
        kind=Transfer.KIND_SELL, settled_at=None, action__status__in=ChainAction.OPEN_STATUSES,
    ).values_list('amount', flat=True))
    return {
        'bank': coins(house.bank_sats), 'players': coins(seats + tables), 'should': coins(house.bank_sats + seats + tables) + sold,
        'pot': balance(house.pot.address, house.coin),
        'reserve_should': coins(house.reserve_sats), 'reserve': balance(house.reserve.address, EVR) if house.reserve else Decimal(0),
        'refundable': refundable_evr(house),
    }


def on_tables(house):
    """Chips that lie on Hold'em tables, which belong to their players."""
    return 0


def refundable_evr(house):
    """The EVR that is needed if everyone sells back all that they can."""
    seats = house.seats.filter(bought_sats__gt=0)
    return sum((evr_for(house, coins(seat.refundable_sats)) for seat in seats), Decimal(0))


# ---------- What all payments need ----------

def _pot(house):
    # Not a vault_party: that would spend the whole pot each time, so only one player at once could.
    return Party(keys={house.pot.address: house.pot.wif}, change=house.pot.address)


def _twice(send):
    return quibloom._twice(send)


def _payer(user, coin=None, amount=0):
    """The wallet of someone who has enough of a coin, and some EVR for the network fee."""
    if coin:
        held = quibloom._spendable(user_addresses(user), coin)
        if held < amount:
            raise PracticeError(f'This takes {plain(amount)} {coin}, and you have {plain(held)} in your wallet.')
    player = user_party(user)
    quibloom._check_can_pay(player)
    return player


def _spending(user, evr, send):
    """Send EVR of a player into the casino, unless their own daily limit or break forbids it."""
    try:
        reservation = check_spend(user, evr)
    except SpendingLimitReached as exc:
        raise PracticeError(str(exc)) from exc
    try:
        return send()
    finally:
        release_spend(reservation)


@on_its_network
def fees(house, user):
    """About what the network asks for each thing, in EVR, and what the player has in their wallet."""
    addresses = user_addresses(user)
    evr = spendable_outputs(addresses, EVR)
    held = balance(addresses, house.coin) if house.coin != EVR else to_amount(sum(output.sats for output in evr))
    def about(inputs, more=0):
        return quibloom.fee_for(quibloom.INPUT_BYTES * inputs + 260 + more).quantize(Decimal('0.0001'), ROUND_UP)
    return {
        'buy': about(2), 'bring': about(3), 'cash_out': about(3), 'sell': about(3),
        'wallet_evr': to_amount(sum(output.sats for output in evr)), 'wallet_coin': held,
    }


# ---------- Chips in ----------

def evr_for(house, amount, rounding=None):
    """What chips cost, or bring when they are sold back."""
    price = house.rules['chip_price'] * amount
    return price.quantize(Decimal('0.00000001'), rounding) if rounding else to_amount(to_sats(price))


@on_its_network
def buy(house, user, amount):
    """Buy chips from the bank for EVR. They are at the seat once the payment is in a block. Returns the Transfer."""
    _require_open(house)
    if not house.sells_chips:
        raise PracticeError('This casino doesn\'t sell chips.')
    amount = parse_amount(amount, house.coin)
    evr = evr_for(house, amount, ROUND_UP)
    if evr < LEAST_EVR:
        raise PracticeError(f'Buy chips for at least {LEAST_EVR} EVR.')
    seat = play.seat_of(house, user)

    def record(action):
        locked = play.lock(house)
        if locked.bank_sats - play.at_risk(locked) < to_sats(amount):
            raise PracticeError('The bank doesn\'t have so many chips to sell right now.')
        # Set aside, so that the bank doesn't promise them to anybody else.
        locked.bank_sats -= to_sats(amount)
        play.save(locked, 'bank_sats')
        Transfer.objects.create(house=house, seat=seat, kind=Transfer.KIND_BUY, amount=amount, evr=evr, action=action)

    def send():
        player = _payer(user, EVR, evr)
        build = AtomicTransaction(player)
        build.move(player, house.reserve.address, EVR, evr)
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
    if house.coin == EVR and amount < LEAST_EVR:
        raise PracticeError(f'Bring at least {LEAST_EVR} EVR.')
    seat = play.seat_of(house, user)

    def record(action):
        Transfer.objects.create(house=house, seat=seat, kind=Transfer.KIND_BRING, amount=amount, action=action)

    def send():
        player = _payer(user, house.coin, amount)
        build = AtomicTransaction(player)
        build.move(player, house.pot.address, house.coin, amount)
        return perform(user, 'lucky_bring', f'Brought {plain(amount)} {house.coin_name} to {house.title}', build, record=record)
    evr = amount if house.coin == EVR else 0
    return Transfer.objects.select_related('action').get(action=_spending(user, evr, send))


def settle(house=None, user=None):
    """Count what came in and is in a block. Each once, and safe to run at any time."""
    waiting = Transfer.objects.filter(
        settled_at=None, kind__in=(*Transfer.INCOMING, Transfer.KIND_SELL), action__status=ChainAction.STATUS_CONFIRMED,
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
        # Someone else may have settled it before the lock.
        if not Transfer.objects.filter(pk=transfer.pk, settled_at=None).update(settled_at=timezone.now()):
            return
        sats = to_sats(transfer.amount)
        if transfer.kind in (Transfer.KIND_DEPOSIT, Transfer.KIND_SELL):
            house.bank_sats += sats
            play.save(house, 'bank_sats')
            return
        seat = play.fresh(transfer.seat)
        play.close_empty(seat)
        play.add_entry(seat, Entry.KIND_BUY if transfer.evr else Entry.KIND_BRING, sats, txid=transfer.action.txid)
        if transfer.evr:
            # Earlier losses are not held against new chips.
            if seat.lost_sats > 0:
                seat.bought_sats, seat.lost_sats = seat.refundable_sats, 0
            seat.bought_sats += sats
            play.save(seat, 'bought_sats', 'lost_sats')
            house.reserve_sats += to_sats(transfer.evr)
            play.save(house, 'reserve_sats')


# ---------- Chips out ----------

@on_its_network
def cash_out(house, user, amount=None):
    """Send chips from the seat to the player's wallet, all of them without an amount. Returns the Transfer."""
    _require_ready(house)
    return _twice(lambda: _pay_out(house, user, Transfer.KIND_CASH_OUT, amount))


@on_its_network
def sell(house, user, amount=None):
    """Sell chips back for the EVR that was paid for them. Returns the Transfer."""
    _require_ready(house)
    if not house.sells_chips:
        raise PracticeError('This casino doesn\'t buy chips back.')
    return _twice(lambda: _pay_out(house, user, Transfer.KIND_SELL, amount))


@dataclass(frozen=True)
class Proven:
    """What is about to be paid out, and the state that it was worked out from."""

    amount: Decimal
    evr: Decimal
    document: dict
    entries: list
    books: list


def most_out(seat, kind):
    """The most chips that can leave a seat this way, in what the coin can be divided into."""
    sats = seat.balance_sats if kind == Transfer.KIND_CASH_OUT else min(seat.balance_sats, seat.refundable_sats)
    return quibloom._round_down(coins(sats), seat.house.units)


def _pay_out(house, user, kind, typed):
    is_sale = kind == Transfer.KIND_SELL
    typed = None if typed in (None, '') else parse_amount(typed, house.coin)
    seat = play.seat_of(house, user)
    _check_out(seat, kind, typed)
    player = _payer(user)
    proven = _prove(house, seat, kind, typed, player.change)
    is_right, findings = proof.check_proof(proven.document)
    if not is_right:
        raise PracticeError('Your rounds don\'t add up when they are played again, so nothing was sent. Please tell the site admin.')
    # Slow, so not while anything is locked. record() checks that it still holds.
    try:
        cid = store_asset_metadata(proven.document)
    except StorageUnavailable as exc:
        raise PracticeError(
            'The proof of your rounds could not be saved, because file storage (IPFS) is off. Nothing was sent, and your chips are '
            'still at your seat. Try again later.'
        ) from exc
    in_evr = is_sale or house.coin == EVR
    # Only assets can carry a message, so with EVR the same 32 bytes go in an output of their own.
    build = quibloom.GameTransaction(player, quibloom.cid_digest(cid) if in_evr else '')
    if is_sale:
        reserve = Party(keys={house.reserve.address: house.reserve.wif}, change=house.reserve.address)
        build.move(reserve, player.change, EVR, proven.evr)
        summary = f'Sold {plain(proven.amount)} {house.coin_name} back to {house.title} for {plain(proven.evr)} EVR'
    else:
        build.move(_pot(house), player.change, house.coin, proven.amount, message='' if in_evr else cid)
        summary = f'Cashed out {plain(proven.amount)} {house.coin_name} from {house.title}'

    def record(action):
        locked, now = play.lock(house), play.fresh(seat)
        _check_out(now, kind, typed)
        if _unproven(now) != (proven.entries, proven.books) or plain(coins(now.balance_sats)) != proven.document['end']:
            raise PracticeError('You played on in the meantime. Try again.')
        sats = to_sats(proven.amount)
        if is_sale:
            if now.refundable_sats < sats:
                raise PracticeError('You played on in the meantime. Try again.')
            now.bought_sats -= sats
            # The bank gets the chips once the payment is in a block, so that it can't lose them before.
            locked.reserve_sats -= to_sats(proven.evr)
            play.save(locked, 'reserve_sats')
        now.balance_sats -= sats
        now.carried_sats = now.balance_sats
        play.save(now, 'balance_sats', 'carried_sats', 'bought_sats')
        transfer = Transfer.objects.create(
            house=house, seat=seat, kind=kind, amount=proven.amount, evr=proven.evr, action=action, proof_cid=cid, proof=proven.document,
        )
        now.entries.filter(pk__in=proven.entries).update(transfer=transfer)
        now.books.filter(pk__in=proven.books).update(transfer=transfer)
    action = perform(user, f'lucky_{kind}', summary, build, record=record)
    return Transfer.objects.select_related('action').get(action=action)


def _check_out(seat, kind, typed):
    # One at a time, so that a payment that fails after all can always be taken back.
    if seat.transfers.filter(kind__in=Transfer.PROVEN, action__status__in=ChainAction.OPEN_STATUSES).exists():
        raise PracticeError('Your last payment is still on its way. Try again in about a minute.')
    if seat.rounds.filter(is_done=False).exists():
        raise PracticeError('Finish your round first.')
    most = most_out(seat, kind)
    if not most:
        raise PracticeError('You have no chips at this casino to cash out.' if kind == Transfer.KIND_CASH_OUT else (
            'You have no chips that can be sold back. That works for chips you bought here and did not lose.'))
    if typed is not None and typed > most:
        raise PracticeError(f'You can {"cash out" if kind == Transfer.KIND_CASH_OUT else "sell back"} at most {plain(most)} {seat.house.coin_name}.')


def _unproven(seat):
    return (
        list(proof.open_entries(seat).values_list('pk', flat=True)), list(proof.open_books(seat).values_list('pk', flat=True)),
    )


def _prove(house, seat, kind, typed, to_address):
    with transaction.atomic():
        play.lock(house)
        seat = play.fresh(seat)
        _check_out(seat, kind, typed)
        play.end_book(seat)
        amount = most_out(seat, kind) if typed is None else typed
        evr = evr_for(house, amount) if kind == Transfer.KIND_SELL else Decimal(0)
        if kind == Transfer.KIND_SELL and evr < LEAST_EVR or house.coin == EVR and amount < LEAST_EVR:
            raise PracticeError(f'That is less than {LEAST_EVR} EVR, which the network does not send.')
        entries, books = _unproven(seat)
        document = proof.build_proof(seat, to_sats(amount), to_address, evr=evr if kind == Transfer.KIND_SELL else None)
        return Proven(amount=amount, evr=evr, document=document, entries=entries, books=books)


def _undo_pay_out(action):
    """The chips are back at the seat, and the next proof tells again of all that this one did."""
    transfer = Transfer.objects.select_related('house', 'seat').get(action=action)
    house, seat = play.lock(transfer.house), play.fresh(transfer.seat)
    sats = to_sats(transfer.amount)
    if transfer.kind == Transfer.KIND_SELL:
        house.reserve_sats += to_sats(transfer.evr)
        play.save(house, 'reserve_sats')
        seat.bought_sats += sats
    seat.balance_sats += sats
    seat.carried_sats = to_sats(transfer.proof['start'])
    play.save(seat, 'balance_sats', 'carried_sats', 'bought_sats')
    transfer.entries.update(transfer=None)
    transfer.books.update(transfer=None)


undo_for('lucky_cash_out')(_undo_pay_out)
undo_for('lucky_sell')(_undo_pay_out)
