"""The money of Quibloom, on the Evrmore network that the game was opened on.

Each game has one coin and one address, the fund. Collecting moves earned coins from the fund
to a player, and that payment carries the proof of what they were earned with. Buying burns
part of the price and returns the rest to the fund. Upkeep in the coin goes to the fund too, and upkeep in EVR to an
address of its own, from which quibs earn interest (see interest.py).
The player pays the network fee of each: the fund is for rewards only. Balances are always read
from the network.
"""
import re
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from base58 import b58decode
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from Chain import asset_guide
from Media.asset_metadata import build_asset_metadata, fetch_metadata_json, store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Chain import ledger
from Chain.actions import perform, undo_for
from Chain.chain import (
    EVR,
    ISSUE_COSTS,
    MAX_INPUTS_PER_COIN,
    AtomicTransaction,
    Party,
    ChainError,
    balance,
    call,
    coin_data,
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
from Chain.issuer import METADATA_VERSION, get_issuer, require_issuer, treasury_party
from Chain.models import ChainAction
from Tome.rpc_client import get_current_network_mode
from Settings import coin_supply
from Wallet.rpc import _resolve_burn_address, _resolve_fee_satoshis

from . import game, options as game_options, proof, rules, upkeep
from .models import Garden, InterestPayout, Order, Payout, Upkeep
from .network import on_its_network

# Together with the main asset this stays within the 30 characters of an Evrmore name.
COIN_NAME = re.compile(r'[A-Z][A-Z0-9_]{1,12}')
MAX_SUPPLY = 21_000_000_000
# Someone who collects often gets many small payments. This many are joined into one while
# collecting, because one purchase can only use MAX_INPUTS_PER_COIN of them.
JOIN_PIECES = 20
# What each piece of EVR or of an asset adds to a transaction that spends it.
INPUT_BYTES = 148
# What a transaction that makes more of a coin gives.
REISSUE_BYTES = 360


class GameTransaction(AtomicTransaction):
    """A transaction of a game, paid by the player. note: 32 bytes as hex, stored with it for everyone to read."""

    def __init__(self, payer, note=''):
        super().__init__(payer)
        self.note = note

    def _outputs(self, transfers):
        return super()._outputs(transfers) + ([{'data': self.note}] if self.note else [])

    def _verify(self, raw, spent, transfers):
        if self.note:
            scripts = [output['scriptPubKey'] for output in call('decoderawtransaction', raw)['vout']]
            # 6a is OP_RETURN and 20 the length: an output that only says something.
            if [script['hex'] for script in scripts if script['type'] == 'nulldata'] != [f'6a20{self.note}']:
                raise ChainError('The transaction did not match what you asked for, so it was not signed.')
            transfers = [*transfers, (None, EVR, 0)]
        super()._verify(raw, spent, transfers)


def _round_down(amount, units):
    return amount.quantize(Decimal(1).scaleb(-units), rounding=ROUND_DOWN)


# ---------- Creating a game ----------

def create_garden(
    user, *, title, coin_choice, coin='', new_name='SPARK', new_supply=rules.SUPPLY, new_units=0, deposit=None,
    options=None, reissuable=None, details=None,
):
    """Open a game with a new coin or an existing one, paid by user. Returns the Garden.

    coin_choice: 'new' makes new_supply of a coin and puts all of it in the fund. 'existing'
    puts a deposit of the user's own coins in the fund.
    options: key -> what was typed for it. See options.py.
    reissuable: whether more of a new coin can be made later. None follows the site's setting for new coins. details: the metadata of a new coin,
    as fields of the specification. default_details() is used without them.
    """
    title = _read_title(title)
    if coin_choice not in ('new', 'existing'):
        raise ChainError('Choose a new coin or an existing one.')
    is_new = coin_choice == 'new'
    if is_new:
        issuer = require_issuer()
        coin, units, amount = _read_new_coin(issuer, new_name, new_supply, new_units)
        if reissuable is None:
            reissuable = coin_supply.new_coins_reissuable()
    else:
        coin = normalize_coin(coin)
        units, amount = coin_units(coin), parse_amount(deposit or 0, coin, 'The deposit')
    try:
        values = game_options.read(options or {}, units)
        values = game_options.to_json(game_options.for_evr(values) if coin == EVR else values)
    except game_options.OptionError as exc:
        raise ChainError(str(exc)) from exc

    payer, pot = user_party(user), new_vault()
    # What upkeep in EVR goes to, and interest in EVR comes from.
    upkeep_vault = new_vault()
    rules_hash, cid = proof.rules_hash(values, coin), ''
    build = AtomicTransaction(payer)
    if is_new:
        details = default_details(title, coin) if details is None else details
        cid = _publish(coin, details, _economy(title, pot.address, upkeep_vault.address, amount, values, rules_hash, reissuable))
        build.issue_asset(
            'sub', coin, pot.address, quantity=int(amount), units=units, metadata_cid=cid, owner=treasury_party(issuer),
            reissuable=reissuable,
        )
        summary = f'Opened {title} with the new coin {coin}'
    else:
        build.move(payer, pot.address, coin, amount)
        summary = f'Opened {title} with {proof.plain(amount)} {coin}'

    minted = ledger.prepare(
        ledger.MINT, coin=coin, amount=amount, place='quibloom', what=f'Made the first {proof.plain(amount)} {coin} for {title}',
        by=ledger.ADMIN, facts={'rules_hash': rules_hash, 'metadata': cid, 'to': 'the reward fund'},
    ) if is_new else None

    def record(action):
        garden = Garden.objects.create(
            title=title, coin=coin, coin_name=coin_title(coin), units=units, is_new_coin=is_new, options=values,
            rules_hash=rules_hash, metadata_cid=cid, pot=pot, upkeep_vault=upkeep_vault, created_by=user, open_action=action,
        )
        if minted:
            minted.place = f'quibloom:{garden.pk}'
            minted.write(action)
    action = perform(user, 'quibloom_open', summary, build, record=record)
    return Garden.objects.select_related('pot', 'upkeep_vault', 'open_action').get(open_action=action)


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
        raise ChainError('Give the game a title of at most 60 characters.')
    if Garden.objects.here().filter(title__iexact=title).exists():
        raise ChainError('There already is a game with that title.')
    return title


def _read_new_coin(issuer, name, supply, units):
    """Returns the full name, the decimal places and the supply of a coin that does not exist yet."""
    name = str(name or '').strip().upper()
    if not COIN_NAME.fullmatch(name) or name.endswith('_') or '__' in name:
        raise ChainError(
            'For the name of the coin, use 2 to 13 letters, numbers and single underscores, starting with a letter.'
        )
    supply = _whole(supply, 'The number of coins', 1, MAX_SUPPLY)
    units = _whole(units, 'The number of decimal places', 0, 8)
    coin = f'{issuer.root_name}/{name}'
    if call('getassetdata', coin):
        raise ChainError(f'{coin} already exists. Choose another name, or open the game with that coin.')
    return coin, units, Decimal(supply)


def _whole(value, label, low, high):
    text = str(value).strip()
    if not re.fullmatch(r'[0-9]{1,11}', text) or not low <= int(text) <= high:
        raise ChainError(f'{label} must be a whole number from {low} to {high:,}.')
    return int(text)


def coin_title(coin):
    """What players read: Spark for a coin made here, such as PRACTICE/SPARK, and the plain name otherwise."""
    issuer = get_issuer()
    if issuer and coin.startswith(f'{issuer.root_name}/'):
        return coin.partition('/')[2].replace('_', ' ').capitalize()
    return coin


COIN_USE = ('The coin of a Quibloom game. Players earn it by looking after their quib well, which the site plays again before it '
            'pays, and pay upkeep and items with it.')
COIN_PROOF = ('"practice" holds the rules of the game and their SHA256 hash (rules_hash). Every payout carries a proof of game as '
              'the message of its transfer, and that proof names the same hash.')


def default_details(title, coin):
    """The metadata of a new coin, for an admin to change."""
    return {
        'name': coin_title(coin),
        'type': 'Tokens',
        'description': (
            f'The coin of {title}, a game about looking after a pet. Players earn it by looking after '
            'their pet well and by playing, and pay for items in the game with it.'
        ),
    }


def _publish(coin, details, terms):
    """Store the metadata of a coin on IPFS, with the rules of its game. Returns the CID."""
    try:
        metadata = build_asset_metadata(coin, details)
        metadata = asset_guide.finish(
            {**metadata, 'practice': {'version': METADATA_VERSION, 'network': get_current_network_mode(), **terms}}, 'sub', COIN_USE,
            game=asset_guide.QUIBLOOM, proof=COIN_PROOF,
        )
    except ValueError as exc:
        raise ChainError(str(exc)) from exc
    return _store_metadata(metadata)


def _store_metadata(metadata):
    try:
        return store_asset_metadata(metadata)
    except StorageUnavailable as exc:
        raise ChainError(
            'The details of the coin could not be stored, because file storage (IPFS) is off. '
            'Nothing was sent. Try again later.'
        ) from exc


def _economy(title, pot_address, upkeep_address, supply, values, rules_hash, reissuable):
    """The rules of a new coin, for its metadata."""
    burned, upkeep_burned = values['burn_percent'], values['upkeep_burn_percent']
    burning = {'spending': 'Everything that players pay for items goes back to the fund.'}
    if Decimal(burned):
        burning['spending'] = (
            f'{burned} percent of every purchase goes to the burn address, where nobody can spend it.'
            + ('' if Decimal(burned) == 100 else ' The rest goes back to the fund.')
        )
    if Decimal(upkeep_burned):
        burning['upkeep_burned'] = (
            f'{upkeep_burned} percent of the upkeep paid in this coin goes to the burn address too.'
        )
    if Decimal(burned) or Decimal(upkeep_burned):
        burning['burn_address'] = _resolve_burn_address('global_burn_address')
        burning['burn_record'] = 'Every burn carries its statement of the money record (see money) in its transfer.'
    return {
        'agreement': 'game coin',
        'game': title,
        **_supply_terms(supply, reissuable),
        'fund': pot_address,
        'start': 'The whole first supply starts in the fund. Nobody received any beforehand.',
        'earning': (
            'Paid from the fund, each time with a proof of game. When the fund is empty, nothing is paid '
            'until coins come back to it. What was earned stays earned until then. A pet earns only in the game, with its '
            'upkeep paid, while it is well, and for '
            f'{values["care_hours"]} hours after its player last fed it, cleaned it or played with it.'
        ),
        'earning_power': (
            'Each pet has its own part of the rewards, fixed for life by its public draw, in the range of its level of '
            'rarity (power_low and power_high in the options, in percent). The rarer, the more likely near the top.'
        ),
        'damping': (
            f'Each time that a player earned {proof.plain(values["damp_after"])} on a day (UTC), before the power of their '
            f'pet, further rewards of that day pay {values["damp_percent"]} percent less. All rewards shrink together when the '
            f'fund could not pay everyone for {values["fund_days"]} more days.'
        ),
        **burning,
        'upkeep': (
            'Players pay EVR to keep their pet, and this coin on top where the options say so. The coin goes to the fund, and '
            'the EVR to an address of the game that is only for interest.'
        ),
        'interest': INTEREST_TERMS,
        **_family_terms(values),
        'upkeep_address': upkeep_address,
        'options': values,
        'rules_hash': rules_hash,
        'money': ledger.policy_terms(None, making=supply),
        'changing_rules': (
            'The admins of the site can change the options later, like a central bank changes its rates. Each change is '
            'a line of the money record before it takes effect, and every proof of game checks each reward with the '
            'rules it was earned under.'
        ),
    }


INTEREST_TERMS = (
    'While a pet is looked after well, its player earns interest on what was paid into it: its making and its upkeep, '
    'at the yearly rates in the options. In EVR it comes from what players paid as upkeep, and in this coin from the '
    'fund, once that covers the rewards. None is earned while there is nothing to pay it from.'
)


def _family_terms(values):
    """What families and retirement cost and pay, for the metadata of a new coin. See families.py and retirement.py."""
    terms = {}
    if values.get('families'):
        terms['families'] = (
            f'Two grown quibs can have an egg, for {proof.plain(values["family_evr"])} EVR to the interest fund and '
            f'{proof.plain(values["family_coin"])} of this coin, of which {values["family_burn_percent"]} percent is destroyed '
            'and the rest goes to the fund. Each egg that the parents already had doubles the price. A parent rests '
            f'{values["family_rest_days"]} days between eggs and has at most {values["family_eggs_most"]}.'
        )
    if values.get('retire_days'):
        terms['retirement'] = (
            f'A grown quib can retire {values["retire_days"]} days after it was made: as a keepsake that earns nothing, or '
            f'destroyed for {proof.plain(values["retire_reward"])} of this coin from the fund, less while rewards are slowed.'
        )
    return terms


def _supply_terms(supply, reissuable):
    return {
        'supply': proof.plain(supply),
        'more_can_be_made': reissuable,
        'making_more': (
            'Whoever holds the owner token of this coin can make more of it. What is made in the game all goes to the '
            'fund. They can also give this up for good.' if reissuable else 'No more can ever be made.'
        ),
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
        raise ChainError('This game is being set up. Try again in about a minute.')
    if garden.status == Garden.STATUS_FAILED:
        raise ChainError('This game could not be set up.')
    return garden


def require_open(garden):
    if _require_ready(garden).status == Garden.STATUS_PAUSED:
        raise ChainError('This game is paused.')
    return garden


def set_paused(garden, paused):
    _require_ready(garden)
    (game.pause if paused else game.reopen)(garden)


@on_its_network
def deposit(user, garden, amount):
    """Put more of the coin in the fund."""
    _require_ready(garden)
    amount = parse_amount(amount, garden.coin)
    payer = user_party(user)
    build = AtomicTransaction(payer)
    build.move(payer, garden.pot.address, garden.coin, amount)
    summary = f'Gave {proof.plain(amount)} {garden.coin} to the reward fund of {garden.title}'
    return perform(user, 'quibloom_deposit', summary, build)


@on_its_network
def wallet_amount(garden, user):
    """How much of the game's coin someone can spend now."""
    return balance(user_addresses(user), garden.coin)


@on_its_network
def garden_stats(garden):
    """Where the coins of a game are. What it burned and paid out is counted once it is in a block."""
    confirmed = {'keeper__garden': garden, 'action__status': ChainAction.STATUS_CONFIRMED}
    return {
        'supply': None if garden.coin == EVR else Decimal(str(coin_data(garden.coin)['amount'])),
        'pot': balance(garden.pot.address, garden.coin),
        'burned': Order.objects.filter(**confirmed).aggregate(sum=Sum('burned'))['sum'] or Decimal(0),
        'paid_out': Payout.objects.filter(**confirmed).aggregate(sum=Sum('amount'))['sum'] or Decimal(0),
        # From wallets, in what upkeep.coin_of says. What was paid from earned coins never left the fund.
        'upkeep': Upkeep.objects.filter(**confirmed).aggregate(sum=Sum('amount'))['sum'] or Decimal(0),
        'upkeep_held': balance(garden.upkeep_vault.address, EVR) if garden.upkeep_vault else Decimal(0),
        'players': garden.keepers.count(),
    }


# ---------- Making more of a coin ----------

def is_reissuable(coin):
    """Whether the network allows that more of a coin is made."""
    return coin != EVR and bool(int(coin_data(coin).get('reissuable') or 0))


@on_its_network
def supply_info(garden, user=None):
    """Whether more of a game's coin can be made, by user when given, and what that costs in EVR."""
    data = coin_data(garden.coin)
    supply, reissuable = Decimal(str(data['amount'])), is_reissuable(garden.coin)
    why_not = '' if user is None else _why_not_more(garden, user, supply, reissuable)
    return {
        'supply': None if garden.coin == EVR else supply, 'reissuable': reissuable,
        'can_make_more': reissuable and supply < MAX_SUPPLY and not why_not, 'why_not': why_not,
        'cost': to_amount(ISSUE_COSTS['reissue'][1]), 'fee': fee_for(REISSUE_BYTES + 3 * INPUT_BYTES),
        'added': _coins_added(garden),
    }


def _coins_added(garden):
    """When more was made for this game and is in a block: [{"at", "amount", "final"}], oldest first."""
    made = ChainAction.objects.filter(
        kind='quibloom_reissue', status=ChainAction.STATUS_CONFIRMED, details__garden=garden.pk,
    ).order_by('created_at')
    return [
        {'at': action.created_at, 'amount': Decimal(action.details['amount']), 'final': action.details['final']}
        for action in made
    ]


def _why_not_more(garden, user, supply, reissuable):
    from Frontier.policy import town_for
    if town_for(garden.coin, garden.network_mode):
        return 'This is a town currency. Only its town issuance form can make new units here. Fund this garden with existing units.'
    if garden.coin == EVR:
        return 'EVR belongs to the network. Nobody can make more of it here.'
    if not reissuable:
        return f'No more {garden.coin_name} can ever be made.'
    if _is_making_more(garden.coin):
        return f'More {garden.coin_name} is being made right now. Try again in about a minute.'
    if _owner_party(garden, user) is None:
        home = Garden.objects.here().filter(coin=garden.coin, is_new_coin=True).exclude(status=Garden.STATUS_FAILED).first()
        if home and home != garden and balance(home.pot.address, f'{garden.coin}!'):
            return f'{garden.coin_name} was made for the game {home.title}. More of it can only be made there.'
        return f'Only someone who has {garden.coin}! in their wallet can make more {garden.coin_name}.'
    return ''


def _is_making_more(coin):
    return ChainAction.objects.here().filter(
        kind='quibloom_reissue', status__in=ChainAction.OPEN_STATUSES, details__coin=coin,
    ).exists()


def _owner_party(garden, user):
    """Who holds the owner token: the fund, for a coin that was made for this game, or else the user. Or None."""
    token = f'{garden.coin}!'
    if balance(garden.pot.address, token):
        return Party(keys={garden.pot.address: garden.pot.wif}, change=garden.pot.address)
    player = user_party(user)
    return player if balance(player.addresses, token) else None


@on_its_network
def make_more(user, garden, amount, final=False):
    """Make more of a game's coin, all for the fund, paid by user. Returns the ChainAction.

    final: nobody can ever make more again. The amount can then also be 0.
    """
    _require_ready(garden)
    data = coin_data(garden.coin)
    supply = Decimal(str(data['amount']))
    why_not = _why_not_more(garden, user, supply, is_reissuable(garden.coin))
    if why_not:
        raise ChainError(why_not)
    is_none = final and str(amount or 0).strip() in ('0', '')
    amount = Decimal(0) if is_none else parse_amount(amount, garden.coin)
    if supply + amount > MAX_SUPPLY:
        raise ChainError(
            f'There can be at most {MAX_SUPPLY:,} of a coin, so you can make at most '
            f'{proof.plain(MAX_SUPPLY - supply)} more.'
        )
    payer = user_party(user)
    _check_can_pay(payer)
    cid = _with_new_supply(data, supply + amount, not final, making=amount)
    minted = ledger.prepare(
        ledger.MINT, coin=garden.coin, amount=amount, place=f'quibloom:{garden.pk}',
        what=f'Made {proof.plain(amount)} more {garden.coin} for the reward fund of {garden.title}', by=ledger.ADMIN,
        facts={'supply_after': proof.plain(supply + amount), 'final': final, 'metadata': cid},
    ) if amount else None
    build = AtomicTransaction(payer)
    build.reissue_asset(
        garden.coin, garden.pot.address, amount, owner=_owner_party(garden, user), metadata_cid=cid,
        reissuable=not final,
    )
    made = f'Fixed the supply of {garden.coin}'
    if amount:
        made = f'Made {proof.plain(amount)} more {garden.coin} for {garden.title}{", the last ever" if final else ""}'
    games = Garden.objects.here().filter(coin=garden.coin).exclude(metadata_cid='')

    def record(action):
        # The first write takes the lock, so of two at once only one gets here.
        if _is_making_more_besides(action):
            raise ChainError('Someone was just ahead of you. Look again and retry.')
        if cid:
            games.update(metadata_cid=cid)
        if minted:
            minted.write(action)
    return perform(
        user, 'quibloom_reissue', made, build, record=record,
        details={
            'garden': garden.pk, 'coin': garden.coin, 'amount': proof.plain(amount), 'final': final,
            'metadata_cid': cid, 'metadata_before': data.get('ipfs_hash') or '',
        },
    )


def _is_making_more_besides(action):
    return ChainAction.objects.here().filter(
        kind='quibloom_reissue', status__in=ChainAction.OPEN_STATUSES, details__coin=action.details['coin'],
    ).exclude(pk=action.pk).exists()


@undo_for('quibloom_reissue')
def _undo_make_more(action):
    if action.details['metadata_cid']:
        Garden.objects.filter(
            network_mode=action.network_mode, coin=action.details['coin'], metadata_cid=action.details['metadata_cid'],
        ).update(metadata_cid=action.details['metadata_before'])


def _with_new_supply(data, supply, reissuable, making=Decimal(0)):
    """Publish the metadata of a coin that was made here again, with everything else as it was. Returns the CID.

    It also says what the money record knows of the coin: all that was made and destroyed, and the record's last line.
    making: what the reissue makes. That of any other coin says nothing about its supply that this site knows of, so it
    stays: ''.
    """
    cid = data.get('ipfs_hash')
    if not cid or not Garden.objects.here().filter(coin=data['name'], is_new_coin=True).exists():
        return ''
    try:
        metadata = fetch_metadata_json(cid)
        terms = metadata['practice']
    except (ValueError, KeyError) as exc:
        raise ChainError(
            'The details of the coin could not be read from file storage (IPFS). They say how many coins there are, '
            'so they have to change too. Nothing was sent. Try again later.'
        ) from exc
    terms = {
        'first_supply': terms['supply'], **terms, **_supply_terms(supply, reissuable),
        'money': ledger.policy_terms(data['name'], making=making),
    }
    if terms.pop('dividends', None):
        # From before upkeep paid interest.
        terms['interest'] = INTEREST_TERMS
    return _store_metadata(asset_guide.finish(
        {**metadata, 'practice': terms}, 'sub', COIN_USE, game=asset_guide.QUIBLOOM, proof=COIN_PROOF, strict=False,
    ))


# ---------- Sending ----------

def _send(garden, user, player, kind, summary, prepare, record, note=''):
    """Send coins between the fund and a player, who pays the network fee.

    prepare: puts the transfers in a transaction, given the party of the fund.
    """
    # Not a vault_party: that would spend the whole fund each time, so only one player at once could.
    pot = Party(keys={garden.pot.address: garden.pot.wif}, change=garden.pot.address)
    build = GameTransaction(player, note)
    prepare(build, pot)
    return perform(user, kind, summary, build, record=record)


def _twice(send):
    """Try once more when someone else was just ahead and used the same coins of the fund."""
    try:
        return send()
    except ChainError as exc:
        if 'ahead of you' not in str(exc):
            raise
    return send()


def _spendable(addresses, coin):
    """What fits in one transaction from these addresses."""
    outputs = spendable_outputs(addresses, coin)[:MAX_INPUTS_PER_COIN]
    return to_amount(sum(output.sats for output in outputs))


# ---------- Network fees ----------

@on_its_network
def fee_estimates(garden, user):
    """About what the network asks of a player for each thing, in EVR, and what they have. Nothing is sent."""
    addresses = user_addresses(user)
    evr = spendable_outputs(addresses, EVR)
    coins = [] if garden.coin == EVR else spendable_outputs(addresses, garden.coin)
    joined = min(len(coins), MAX_INPUTS_PER_COIN) if len(coins) >= JOIN_PIECES else 0
    per_kb = fee_for(1000)
    # Paying with a few pieces is normal.
    paying = 1 + max(1, min(len(coins), 3))
    keeping = (paying, 195)
    if upkeep.coin_of(garden) == EVR and garden.coin != EVR:
        # Only EVR moves then, the largest pieces first.
        price = min((to_sats(offer['price']) for offer in upkeep.offered(garden.rules)), default=0)
        total = pieces = 0
        for output in evr[:MAX_INPUTS_PER_COIN]:
            if total > price:
                break
            total, pieces = total + output.sats, pieces + 1
        keeping = max(1, pieces), 90
        if any(offer['coin_price'] for offer in upkeep.offered(garden.rules)):
            # And the coin next to it.
            keeping = max(1, pieces) + max(1, min(len(coins), 3)), 260

    def about(inputs, output_bytes):
        return to_amount(to_sats(per_kb) * (INPUT_BYTES * inputs + output_bytes) // 1000)
    return {
        # EVR for the fee, and the coins that move.
        'collect': about(2 + joined, 260), 'buy': about(paying, 260), 'upkeep': about(*keeping),
        'interest': about(3, 300),
        'take_out': about(2, 175), 'bring_in': about(2, 200), 'swap': about(4, 380),
        'wallet_evr': to_amount(sum(output.sats for output in evr)),
    }


def fee_for(size):
    """At most about what a transaction of so many bytes costs in EVR."""
    fee = _resolve_fee_satoshis(None, 1, 1, tx_size_bytes=size)
    # The network can ask for a little more by the time the player pays. What is not needed stays theirs.
    return to_amount(fee + fee // 4)


def _check_can_pay(player):
    """Say early that someone has no EVR at all, before anything is prepared for them."""
    if not spendable_outputs(player.addresses, EVR):
        raise ChainError(
            f'You need about {proof.plain(fee_for(600))} EVR in your wallet for the network fee, and you have none. '
            'Nothing was sent, and everything stays yours.'
        )


# ---------- Collecting ----------

@on_its_network
def collect(garden, user):
    """Send a player what they earned, with the proof of it. Returns the Payout."""
    _require_ready(garden)
    return _twice(lambda: _collect(garden, user))


def _collect(garden, user):
    _check_enough(garden, Decimal(game.state(garden, user)['earned']))
    player = user_party(user)
    _check_can_pay(player)
    fund = _round_down(_spendable([garden.pot.address], garden.coin), garden.units)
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

    def record(action):
        keeper = game.locked_keeper(garden, user)
        entries = proof.open_entries(keeper).filter(pk__in=proven.entries)
        if entries.count() != len(proven.entries) or _carried(keeper) != proven.carried:
            raise ChainError(f'This {garden.coin_name} was already collected.')
        if keeper.earned_sats < proof.sats(proven.amount):
            raise ChainError(f'Some of this {garden.coin_name} was just used for upkeep. Try again.')
        payout = Payout.objects.create(
            keeper=keeper, amount=proven.amount, action=action, proof_cid=cid, proof=proven.document,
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
            raise ChainError(f'The fund is empty right now. Your {garden.coin_name} stays yours, so try again later.')
        return Proven(
            amount=amount, document=proof.build_proof(keeper, amount, to_address),
            entries=list(proof.open_entries(keeper).values_list('pk', flat=True)), carried=_carried(keeper),
        )


def _check_enough(garden, earned):
    least = garden.rules['min_collect']
    if earned < least or not earned:
        raise ChainError(
            f'You can collect from {proof.plain(least)} {garden.coin_name} on. You have earned {proof.plain(earned)} so far.'
        )


def _carried(keeper):
    """Satoshis earned that no open entry stands for: the rest of an earlier payout."""
    return keeper.earned_sats - proof.open_sats(keeper)


def _store_proof(garden, document):
    try:
        return store_asset_metadata(document)
    except StorageUnavailable as exc:
        raise ChainError(
            'The proof of your game could not be saved, because file storage (IPFS) is off. '
            f'Nothing was sent. Your {garden.coin_name} stays yours, so try again later.'
        ) from exc


def cid_digest(cid):
    """The SHA-256 hash inside a version 0 CID, as hex."""
    return b58decode(cid)[2:].hex()


# ---------- Interest ----------

@on_its_network
def collect_interest(garden, user):
    """Send a player the interest that their quibs earned, in EVR and in the coin at once. Returns the InterestPayout."""
    _require_ready(garden)
    game.visit(garden, user)
    return _twice(lambda: _collect_interest(garden, user))


def _collect_interest(garden, user):
    player, keeper = user_party(user), game.keeper_for(garden, user)
    if not garden.upkeep_vault or not (keeper.interest_evr or keeper.interest_coin):
        raise ChainError('You have no interest to collect yet.')
    _check_can_pay(player)
    in_coin = _round_down(min(proof.coins(keeper.interest_coin), _spendable([garden.pot.address], garden.coin)), garden.units)
    evr = min(proof.coins(keeper.interest_evr), _spendable([garden.upkeep_vault.address], EVR))
    if evr < game_options.LEAST_EVR:
        # The network refuses to send so little.
        evr = Decimal(0)
    fee = fee_for(700)
    if not in_coin and evr <= fee:
        raise ChainError(
            f'The network fee is about {proof.plain(fee)} EVR, which is more than your interest so far. '
            'It stays yours, so collect it once there is more.'
        )

    def prepare(build, pot):
        if evr:
            vault = garden.upkeep_vault
            build.move(Party(keys={vault.address: vault.wif}, change=vault.address), player.change, EVR, evr)
        if in_coin:
            build.move(pot, player.change, garden.coin, in_coin)

    def record(action):
        locked = game.locked_keeper(garden, user)
        locked.interest_evr -= to_sats(evr)
        locked.interest_coin -= to_sats(in_coin)
        if locked.interest_evr < 0 or locked.interest_coin < 0:
            raise ChainError('This interest was already collected.')
        locked.save(update_fields=['interest_evr', 'interest_coin', 'updated_at'])
        InterestPayout.objects.create(keeper=locked, evr=evr, coin=in_coin, action=action)
    amounts = ' and '.join(
        f'{proof.plain(amount)} {name}' for amount, name in ((evr, 'EVR'), (in_coin, garden.coin_name)) if amount)
    action = _send(garden, user, player, 'quibloom_interest', f'Collected {amounts} of interest from {garden.title}', prepare, record)
    return InterestPayout.objects.select_related('action').get(action=action)


@undo_for('quibloom_interest')
def _undo_collect_interest(action):
    payout = InterestPayout.objects.select_related('keeper__garden', 'keeper__user').get(action=action)
    keeper = game.locked_keeper(payout.keeper.garden, payout.keeper.user)
    keeper.interest_evr += to_sats(payout.evr)
    keeper.interest_coin += to_sats(payout.coin)
    keeper.save(update_fields=['interest_evr', 'interest_coin', 'updated_at'])


# ---------- Buying ----------

@on_its_network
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
        raise ChainError('That is not for sale here.')
    basket = {item: count for item, count in items.items() if count}
    if not basket:
        raise ChainError('Choose something to buy first.')
    return basket


def _buy(garden, user, items):
    _check_room(game.keeper_for(garden, user), items)
    total = sum(garden.price(item) * count for item, count in items.items())
    burned = _round_down(total * garden.rules['burn_percent'] / 100, garden.units)
    player = _payer_of(garden, user, total)
    burn = burn_statement(garden, player, burned, f'Destroyed {proof.plain(burned)} {garden.coin} of a purchase in {garden.title}', 'burn_percent')

    def prepare(build, pot):
        if burned:
            build.move(player, _resolve_burn_address('global_burn_address'), garden.coin, burned, message=burn_message(garden, burn))
        if total > burned:
            build.move(player, pot.change, garden.coin, total - burned)

    def record(action):
        keeper = game.locked_keeper(garden, user)
        _check_room(keeper, items)
        Order.objects.create(keeper=keeper, items=items, total=total, burned=burned, action=action)
        if burn:
            burn.write(action)
    names = ', '.join(f'{count} {rules.ITEMS[item][0]}' for item, count in items.items())
    summary = f'Bought {names} for {proof.plain(total)} {garden.coin_name}'
    action = _send(garden, user, player, 'quibloom_buy', summary, prepare, record)
    return Order.objects.select_related('action').get(action=action)


def burn_statement(garden, player, amount, what, rule):
    """The statement of the money record for coins of a game that a payment destroys, or None for none.

    rule: the option that says how much. The statement goes with the burn in its transfer, when file storage is on.
    """
    if not amount:
        return None
    return ledger.prepare(
        ledger.BURN, coin=garden.coin, amount=amount, place=f'quibloom:{garden.pk}', what=what, by=player.change,
        facts={'rule': rule, 'percent': proof.plain(garden.rules[rule]), 'rules_hash': garden.rules_hash},
    )


def burn_message(garden, statement):
    """What a burn carries in its transfer: the CID of its statement. EVR can carry nothing, and neither can a burn whose
    statement waits for file storage."""
    return statement.cid if statement and garden.coin != EVR else ''


def _payer_of(garden, user, total, coin=None, name=''):
    """The wallet of a player who has enough for a payment."""
    held = _spendable(user_addresses(user), coin or garden.coin)
    if held < total:
        raise ChainError(
            f'This costs {proof.plain(total)} {name or garden.coin_name}, and you have {proof.plain(held)} in your wallet.'
        )
    player = user_party(user)
    _check_can_pay(player)
    return player


def _check_room(keeper, items):
    """Items that were paid for and are not in the bag yet need room too."""
    waiting = keeper.orders.filter(delivered_at=None).exclude(action__status=ChainAction.STATUS_FAILED)
    waiting = [order.items for order in waiting]
    for item, count in items.items():
        room = max(0, game.bag_room(keeper, item) - sum(others.get(item, 0) for others in waiting))
        if count > room:
            name = rules.ITEMS[item][0]
            raise ChainError(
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
