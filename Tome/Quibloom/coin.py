"""The money of Quibloom, on the test network.

Each game has one coin and one address, the fund. Collecting moves earned coins from the fund
to a player, and that payment carries the proof of what they were earned with. Buying burns
part of the price and returns the rest to the fund. Balances are always read from the network.
"""
import re
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from base58 import b58decode
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from Media.asset_metadata import store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Practice.actions import perform, undo_for
from Practice.chain import (
    EVR,
    MAX_INPUTS_PER_COIN,
    AtomicTransaction,
    NodeUnavailable,
    Party,
    PracticeError,
    balance,
    call,
    coin_data,
    coin_units,
    new_vault,
    normalize_coin,
    parse_amount,
    practice_network,
    spendable_outputs,
    to_amount,
    user_addresses,
    user_party,
)
from Practice.issuer import get_issuer, publish_metadata, require_issuer, treasury_party
from Practice.models import ChainAction
from Wallet.rpc import _resolve_burn_address, _resolve_fee_satoshis

from . import game, options as game_options, proof, rules
from .models import Garden, Order, Payout

# Together with the main asset this stays within the 30 characters of an Evrmore name.
COIN_NAME = re.compile(r'[A-Z][A-Z0-9_]{1,12}')
MAX_SUPPLY = 21_000_000_000
# Someone who collects often gets many small payments. This many are joined into one while
# collecting, because one purchase can only use MAX_INPUTS_PER_COIN of them.
JOIN_PIECES = 20


class NoFee(PracticeError):
    """Whoever should pay the network fee cannot. The message says why the game does not."""


class GameTransaction(AtomicTransaction):
    """A transaction of a game. note: 32 bytes as hex, stored with it for everyone to read."""

    def __init__(self, payer, note=''):
        super().__init__(payer)
        self.note = note

    def _pick(self, party, coin, sats):
        try:
            return super()._pick(party, coin, sats)
        except NodeUnavailable:
            raise
        except PracticeError as exc:
            if coin == EVR and party is self.payer:
                raise NoFee('The game has no test EVR left to pay it.') from exc
            raise

    def _outputs(self, transfers):
        return super()._outputs(transfers) + ([{'data': self.note}] if self.note else [])

    def _verify(self, raw, spent, transfers):
        if self.note:
            scripts = [output['scriptPubKey'] for output in call('decoderawtransaction', raw)['vout']]
            # 6a is OP_RETURN and 20 the length: an output that only says something.
            if [script['hex'] for script in scripts if script['type'] == 'nulldata'] != [f'6a20{self.note}']:
                raise PracticeError('The transaction did not match what you asked for, so it was not signed.')
            transfers = [*transfers, (None, EVR, 0)]
        super()._verify(raw, spent, transfers)


def _round_down(amount, units):
    return amount.quantize(Decimal(1).scaleb(-units), rounding=ROUND_DOWN)


# ---------- Creating a game ----------

@practice_network()
def create_garden(
    user, *, title, coin_choice, coin='', new_name='SPARK', new_supply=rules.SUPPLY, new_units=0, deposit=None,
    options=None,
):
    """Open a game with a new coin or an existing one, paid by user. Returns the Garden.

    coin_choice: 'new' makes new_supply of a coin and puts all of it in the fund. 'existing'
    puts a deposit of the user's own coins in the fund.
    options: key -> what was typed for it. See options.py.
    """
    title = _read_title(title)
    if coin_choice not in ('new', 'existing'):
        raise PracticeError('Choose a new coin or an existing one.')
    is_new = coin_choice == 'new'
    if is_new:
        issuer = require_issuer()
        coin, units, amount = _read_new_coin(issuer, new_name, new_supply, new_units)
    else:
        coin = normalize_coin(coin)
        units, amount = coin_units(coin), parse_amount(deposit or 0, coin, 'The deposit')
    try:
        values = game_options.to_json(game_options.read(options or {}, units))
    except game_options.OptionError as exc:
        raise PracticeError(str(exc)) from exc

    payer, pot = user_party(user), new_vault()
    rules_hash, cid = proof.rules_hash(values, coin), ''
    build = AtomicTransaction(payer)
    if is_new:
        cid = publish_metadata(
            coin, name=coin_title(coin), type='Tokens',
            description=(
                f'The coin of {title}, a game about looking after a pet. Players earn it by looking after '
                'their pet well and by playing, and pay for items in the game with it.'
            ),
            terms=_economy(title, pot.address, amount, values, rules_hash),
        )
        build.issue_asset(
            'sub', coin, pot.address, quantity=int(amount), units=units, metadata_cid=cid, owner=treasury_party(issuer),
        )
        summary = f'Opened {title} with the new coin {coin}'
    else:
        build.move(payer, pot.address, coin, amount)
        summary = f'Opened {title} with {proof.plain(amount)} {coin}'

    def record(action):
        Garden.objects.create(
            title=title, coin=coin, coin_name=coin_title(coin), units=units, is_new_coin=is_new, options=values,
            rules_hash=rules_hash, metadata_cid=cid, pot=pot, created_by=user, open_action=action,
        )
    action = perform(user, 'quibloom_open', summary, build, record=record)
    return Garden.objects.select_related('pot', 'open_action').get(open_action=action)


@undo_for('quibloom_open')
def _undo_create(action):
    for garden in Garden.objects.filter(open_action=action):
        garden.status = Garden.STATUS_FAILED
        # So that the title can be used again.
        suffix = f' (failed {garden.pk})'
        garden.title = garden.title[:60 - len(suffix)] + suffix
        garden.save(update_fields=['status', 'title'])


def _read_title(value):
    title = ' '.join(str(value or '').split())
    if not 1 <= len(title) <= 60:
        raise PracticeError('Give the game a title of at most 60 characters.')
    if Garden.objects.filter(title__iexact=title).exists():
        raise PracticeError('There already is a game with that title.')
    return title


def _read_new_coin(issuer, name, supply, units):
    """Returns the full name, the decimal places and the supply of a coin that does not exist yet."""
    name = str(name or '').strip().upper()
    if not COIN_NAME.fullmatch(name) or name.endswith('_') or '__' in name:
        raise PracticeError(
            'For the name of the coin, use 2 to 13 letters, numbers and single underscores, starting with a letter.'
        )
    supply = _whole(supply, 'The number of coins', 1, MAX_SUPPLY)
    units = _whole(units, 'The number of decimal places', 0, 8)
    coin = f'{issuer.root_name}/{name}'
    if call('getassetdata', coin):
        raise PracticeError(f'{coin} already exists. Choose another name, or open the game with that coin.')
    return coin, units, Decimal(supply)


def _whole(value, label, low, high):
    text = str(value).strip()
    if not re.fullmatch(r'[0-9]{1,11}', text) or not low <= int(text) <= high:
        raise PracticeError(f'{label} must be a whole number from {low} to {high:,}.')
    return int(text)


def coin_title(coin):
    """What players read: Spark for a coin made here, such as PRACTICE/SPARK, and the plain name otherwise."""
    issuer = get_issuer()
    if issuer and coin.startswith(f'{issuer.root_name}/'):
        return coin.partition('/')[2].replace('_', ' ').capitalize()
    return coin


def _economy(title, pot_address, supply, values, rules_hash):
    """The rules of a new coin, for its metadata."""
    return {
        'agreement': 'game coin',
        'game': title,
        'supply': proof.plain(supply),
        'more_can_be_made': False,
        'fund': pot_address,
        'burn_address': _resolve_burn_address('global_burn_address'),
        'start': 'The whole supply starts in the fund. Nobody received any beforehand.',
        'earning': (
            'Paid from the fund, each time with a proof of game. When the fund is empty, nothing is paid '
            'until coins come back to it.'
        ),
        'spending': (
            f'{values["burn_percent"]} percent of every purchase goes to the burn address, where nobody can '
            'spend it. The rest goes back to the fund.'
        ),
        'options': values,
        'rules_hash': rules_hash,
    }


# ---------- Running a game ----------

def refresh_garden(garden):
    """Open a game once what paid for it is in a block."""
    Garden.objects.filter(
        pk=garden.pk, status=Garden.STATUS_SETTING_UP, open_action__status=ChainAction.STATUS_CONFIRMED,
    ).update(status=Garden.STATUS_OPEN)
    garden.refresh_from_db(fields=['status'])
    return garden


def _require_ready(garden):
    """A game whose fund is on the network, also while it is paused."""
    if refresh_garden(garden).status == Garden.STATUS_SETTING_UP:
        raise PracticeError('This game is being set up. Try again in about a minute.')
    if garden.status == Garden.STATUS_FAILED:
        raise PracticeError('This game could not be set up.')
    return garden


def require_open(garden):
    if _require_ready(garden).status == Garden.STATUS_PAUSED:
        raise PracticeError('This game is paused.')
    return garden


def set_paused(garden, paused):
    _require_ready(garden)
    (game.pause if paused else game.reopen)(garden)


@practice_network()
def deposit(user, garden, amount):
    """Put more of the coin in the fund."""
    return _give(user, garden, garden.coin, amount, 'quibloom_deposit', 'to the reward fund')


@practice_network()
def fund_fees(user, garden, amount):
    """Put EVR in the fund, from which the game pays network fees for its players."""
    return _give(user, garden, EVR, amount, 'quibloom_fees', 'for network fees')


def _give(user, garden, coin, amount, kind, purpose):
    _require_ready(garden)
    amount = parse_amount(amount, coin)
    payer = user_party(user)
    build = AtomicTransaction(payer)
    build.move(payer, garden.pot.address, coin, amount)
    return perform(user, kind, f'Gave {proof.plain(amount)} {coin} {purpose} of {garden.title}', build)


@practice_network()
def wallet_amount(garden, user):
    """How much of the game's coin someone can spend now."""
    return balance(user_addresses(user), garden.coin)


@practice_network()
def garden_stats(garden):
    """Where the coins of a game are. What it burned and paid out is counted once it is in a block."""
    confirmed = {'keeper__garden': garden, 'action__status': ChainAction.STATUS_CONFIRMED}
    return {
        'supply': None if garden.coin == EVR else Decimal(str(coin_data(garden.coin)['amount'])),
        'pot': balance(garden.pot.address, garden.coin),
        'burned': Order.objects.filter(**confirmed).aggregate(sum=Sum('burned'))['sum'] or Decimal(0),
        'paid_out': Payout.objects.filter(**confirmed).aggregate(sum=Sum('amount'))['sum'] or Decimal(0),
        'fee_evr': balance(garden.pot.address, EVR),
        'players': garden.keepers.count(),
    }


# ---------- Sending ----------

def _send(garden, user, player, kind, summary, prepare, record, note=''):
    """Send coins, with the fee paid by the game if it can and by the player otherwise.

    prepare: puts the transfers in a transaction, given the party of the fund.
    record: called with the action and whether the game pays the fee.
    """
    # Not a vault_party: that would spend the whole fund each time, so only one player at once could.
    pot = Party(keys={garden.pot.address: garden.pot.wif}, change=garden.pot.address)
    problem = ''
    for payer in (pot, player):
        by_game = payer is pot

        def save(action):
            record(action, by_game)
        build = GameTransaction(payer, note)
        prepare(build, pot)
        try:
            return perform(user, kind, summary, build, record=save)
        except NoFee as exc:
            problem = problem or str(exc)
    raise PracticeError(
        f'Every transfer has a tiny network fee. {problem} Your wallet has too little EVR for it too. '
        'Nothing was sent, so try again later or add a little test EVR to your wallet.'
    )


def _check_free_fee(keeper):
    """The game pays only so many fees a day for one player. Call with the keeper locked."""
    most = keeper.garden.rules['free_fees_per_day']
    if not most:
        raise NoFee('This game leaves it to its players.')
    today = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    used = sum(
        records.filter(fee_paid_by_game=True, created_at__gte=today)
        .exclude(action__status=ChainAction.STATUS_FAILED).count()
        for records in (keeper.payouts, keeper.orders)
    )
    if used >= most:
        raise NoFee(f'The game already paid it {used} times for you today, which is the most it does in a day.')


def _twice(send):
    """Try once more when someone else was just ahead and used the same coins of the fund."""
    try:
        return send()
    except PracticeError as exc:
        if 'ahead of you' not in str(exc):
            raise
    return send()


def _spendable(addresses, coin):
    """What fits in one transaction from these addresses."""
    outputs = spendable_outputs(addresses, coin)[:MAX_INPUTS_PER_COIN]
    return to_amount(sum(output.sats for output in outputs))


# ---------- Collecting ----------

@practice_network()
def collect(garden, user):
    """Send a player what they earned, with the proof of it. Returns the Payout."""
    _require_ready(garden)
    return _twice(lambda: _collect(garden, user))


def _collect(garden, user):
    _check_enough(garden, Decimal(game.state(garden, user)['earned']))
    player, fund = user_party(user), _fund_for_rewards(garden)
    proven = _prove(garden, user, player.change, fund)
    # Slow, so not while the player's row is locked. record() checks that it still holds.
    cid = _store_proof(garden, proven.document)
    is_evr = garden.coin == EVR

    def prepare(build, pot):
        # Only assets can carry a message, so with EVR the same 32 bytes go in an output of their own.
        build.move(pot, player.change, garden.coin, proven.amount, message='' if is_evr else cid)
        pieces = [] if is_evr else spendable_outputs(player.addresses, garden.coin)[:MAX_INPUTS_PER_COIN]
        if len(pieces) >= JOIN_PIECES:
            build.move(player, player.change, garden.coin, to_amount(sum(piece.sats for piece in pieces)))

    def record(action, by_game):
        keeper = game.locked_keeper(garden, user)
        entries = proof.open_entries(keeper).filter(pk__in=proven.entries)
        if entries.count() != len(proven.entries) or _carried(keeper) != proven.carried:
            raise PracticeError(f'This {garden.coin_name} was already collected.')
        if by_game:
            _check_free_fee(keeper)
        payout = Payout.objects.create(
            keeper=keeper, amount=proven.amount, action=action, proof_cid=cid, proof=proven.document,
            fee_paid_by_game=by_game,
        )
        entries.update(payout=payout)
        keeper.earned_sats -= proof.sats(proven.amount)
        keeper.save(update_fields=['earned_sats', 'updated_at'])
    action = _send(
        garden, user, player, 'quibloom_collect',
        f'Collected {proof.plain(proven.amount)} {garden.coin_name} from {garden.title}', prepare, record,
        note=cid_digest(cid) if is_evr else '',
    )
    return Payout.objects.select_related('action').get(action=action)


@undo_for('quibloom_collect')
def _undo_collect(action):
    payout = Payout.objects.select_related('keeper__garden', 'keeper__user').get(action=action)
    keeper = game.locked_keeper(payout.keeper.garden, payout.keeper.user)
    payout.entries.update(payout=None)
    keeper.earned_sats += proof.sats(payout.amount)
    keeper.save(update_fields=['earned_sats', 'updated_at'])


@dataclass(frozen=True)
class Proven:
    """What is about to be collected, and what it was worked out from."""

    amount: Decimal
    document: dict
    entries: list
    carried: int


def _prove(garden, user, to_address, fund):
    """Close the care up to now, and prove everything that was not collected yet."""
    with transaction.atomic():
        keeper = game.locked_keeper(garden, user)
        proof.seal_care(keeper)
        earned = game.earned(keeper)
        _check_enough(garden, earned)
        amount = min(earned, fund)
        if amount < garden.rules['min_collect']:
            raise PracticeError(f'The fund is empty right now. Your {garden.coin_name} stays yours, so try again later.')
        return Proven(
            amount=amount, document=proof.build_proof(keeper, amount, to_address),
            entries=list(proof.open_entries(keeper).values_list('pk', flat=True)), carried=_carried(keeper),
        )


def _check_enough(garden, earned):
    least = garden.rules['min_collect']
    if earned < least or not earned:
        raise PracticeError(
            f'You can collect from {proof.plain(least)} {garden.coin_name} on. You have earned {proof.plain(earned)} so far.'
        )


def _carried(keeper):
    """Satoshis earned that no open entry stands for: the rest of an earlier payout."""
    return keeper.earned_sats - sum(proof.open_entries(keeper).values_list('amount_sats', flat=True))


def _fund_for_rewards(garden):
    """What the fund can pay in one transaction. In an EVR game it keeps enough for the network fee."""
    fund = _spendable([garden.pot.address], garden.coin)
    if garden.coin == EVR:
        pieces = min(len(spendable_outputs([garden.pot.address], EVR)), MAX_INPUTS_PER_COIN)
        fund = max(fund - to_amount(_resolve_fee_satoshis(None, pieces + 1, 5)), Decimal(0))
    return _round_down(fund, garden.units)


def _store_proof(garden, document):
    try:
        return store_asset_metadata(document)
    except StorageUnavailable as exc:
        raise PracticeError(
            'The proof of your game could not be saved, because file storage (IPFS) is off. '
            f'Nothing was sent. Your {garden.coin_name} stays yours, so try again later.'
        ) from exc


def cid_digest(cid):
    """The SHA-256 hash inside a version 0 CID, as hex."""
    return b58decode(cid)[2:].hex()


# ---------- Buying ----------

@practice_network()
def buy(garden, user, items):
    """Pay for items, given as id -> how many, and put them in the bag. Returns the Order.

    delivered_at is empty when nobody knows yet whether the payment went through.
    """
    require_open(garden)
    items = _read_basket(items)
    order = _twice(lambda: _buy(garden, user, items))
    deliver_paid(garden, user)
    order.refresh_from_db()
    return order


def _read_basket(items):
    if not isinstance(items, dict) or any(
        item not in rules.PRICES or type(count) is not int or count < 0 for item, count in items.items()
    ):
        raise PracticeError('That is not for sale here.')
    basket = {item: count for item, count in items.items() if count}
    if not basket:
        raise PracticeError('Choose something to buy first.')
    return basket


def _buy(garden, user, items):
    _check_room(game.keeper_for(garden, user), items)
    total = sum(garden.price(item) * count for item, count in items.items())
    burned = _round_down(total * garden.rules['burn_percent'] / 100, garden.units)
    held = _spendable(user_addresses(user), garden.coin)
    if held < total:
        raise PracticeError(
            f'This costs {proof.plain(total)} {garden.coin_name}, and you have {proof.plain(held)} in your wallet.'
        )
    player = user_party(user)

    def prepare(build, pot):
        if burned:
            build.move(player, _resolve_burn_address('global_burn_address'), garden.coin, burned)
        if total > burned:
            build.move(player, pot.change, garden.coin, total - burned)

    def record(action, by_game):
        keeper = game.locked_keeper(garden, user)
        _check_room(keeper, items)
        if by_game:
            _check_free_fee(keeper)
        Order.objects.create(
            keeper=keeper, items=items, total=total, burned=burned, action=action, fee_paid_by_game=by_game,
        )
    names = ', '.join(f'{count} {rules.ITEMS[item][0]}' for item, count in items.items())
    summary = f'Bought {names} for {proof.plain(total)} {garden.coin_name}'
    action = _send(garden, user, player, 'quibloom_buy', summary, prepare, record)
    return Order.objects.select_related('action').get(action=action)


def _check_room(keeper, items):
    """Items that were paid for and are not in the bag yet need room too."""
    waiting = keeper.orders.filter(delivered_at=None).exclude(action__status=ChainAction.STATUS_FAILED)
    waiting = [order.items for order in waiting]
    for item, count in items.items():
        room = max(0, game.bag_room(keeper, item) - sum(others.get(item, 0) for others in waiting))
        if count > room:
            name = rules.ITEMS[item][0]
            raise PracticeError(
                f'Your bag has room for {room} more of {name}.' if room else f'Your bag has no room for another {name}.'
            )


def deliver_paid(garden=None, user=None):
    """Put items in the bag whose payment the network has. Safe to run at any time."""
    orders = Order.objects.filter(
        delivered_at=None, action__status__in=(ChainAction.STATUS_SENT, ChainAction.STATUS_CONFIRMED),
    ).select_related('keeper__garden', 'keeper__user')
    if garden is not None:
        orders = orders.filter(keeper__garden=garden)
    if user is not None:
        orders = orders.filter(keeper__user=user)
    for order in orders.order_by('id'):
        _deliver(order)


def _deliver(order):
    with transaction.atomic():
        keeper = game.locked_keeper(order.keeper.garden, order.keeper.user)
        # Someone else may have delivered it, or the payment may have failed, before the lock.
        current = Order.objects.filter(pk=order.pk, delivered_at=None).exclude(action__status=ChainAction.STATUS_FAILED)
        # A gift can have filled the bag in the meantime. The items then wait until they fit.
        if current.exists() and all(game.bag_room(keeper, item) >= count for item, count in order.items.items()):
            game.add_items(keeper, order.items)
            Order.objects.filter(pk=order.pk).update(delivered_at=timezone.now())


@undo_for('quibloom_buy')
def _undo_buy(action):
    order = Order.objects.select_related('keeper__garden', 'keeper__user').get(action=action)
    keeper = game.locked_keeper(order.keeper.garden, order.keeper.user)
    order.refresh_from_db(fields=['delivered_at'])
    if order.delivered_at:
        game.remove_items(keeper, order.items)
        Order.objects.filter(pk=order.pk).update(delivered_at=None)
