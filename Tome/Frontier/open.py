"""Opening a town on the Evrmore network, and running it.

The coin and the three goods each come in a transaction of their own, because Evrmore allows one new asset in each. The admin
who opens the town pays for all of them. Which are sent is kept in Ware.action, so what went wrong halfway can go on
later without anything being paid twice. The town opens once all four are in a block.

All that a town holds of its coin and goods lies at one address, the pot. An admin can add to it and never take out: what
belongs to nobody yet is there for the players.
"""
import hashlib
import json
import logging
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from Chain import asset_guide
from Media.asset_metadata import build_asset_metadata, fetch_metadata_json, store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Chain import ledger
from Chain.actions import perform, undo_for
from Chain.chain import (
    CHANGE_COST, EVR, ISSUE_COSTS, AtomicTransaction, ChainError, balance, coin_data, coin_units, new_vault, normalize_coin, parse_amount, to_amount, to_sats,
    user_addresses, user_party,
)
from Chain.issuer import METADATA_VERSION, get_issuer, require_issuer, treasury_party
from Chain.models import ChainAction, MainAsset
from Quibloom import coin as quibloom, quibs, uptime
from Quibloom.proof import plain
from Settings import coin_supply
from Tome.rpc_client import get_current_network_mode
from Wallet.rpc import tolls_work

from . import clock, deeds, options as town_options, play, specialty
from .models import BERRY, COIN, CRYSTAL, TIMBER, UNITS, Account, Land, Shipment, Ware
from .network import on_its_network
from .turn import TownError, lock, take_turn, totals

logger = logging.getLogger(__name__)

NEW, EXISTING = 'new', 'existing'
VERSION = 1
SUPPLY = {COIN: 1_000_000, BERRY: 10_000_000, TIMBER: 10_000_000, CRYSTAL: 10_000_000}
NAMES = {COIN: 'QUIBCOIN', BERRY: 'BERRY', TIMBER: 'TIMBER', CRYSTAL: 'CRYSTAL'}
UNIT_NAMES = {COIN: 'The coin', BERRY: 'Berries', TIMBER: 'Timber', CRYSTAL: 'Crystal'}
DECIMALS = 2
# What a transaction that makes a coin gives, and what one that moves a coin gives, in bytes.
ISSUE_BYTES, MOVE_BYTES = 360, 260
WHAT_FOR = {
    COIN: 'The coin of {town}, a trading town run by grown quibs. Players earn it by work, trade and lending, and pay with it.',
    BERRY: 'Berries from {town}, a trading town run by grown quibs. Players gather them, trade them and give them as security for loans.',
    TIMBER: 'Timber from {town}, a trading town run by grown quibs. Players gather it, trade it and build with it.',
    CRYSTAL: 'Crystal from {town}, a trading town run by grown quibs. Players gather it, trade it and build with it.',
}


class PlanError(ChainError):
    """Something in the form is not right. field: which one."""

    def __init__(self, message, field=''):
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class PlannedWare:
    unit: str
    asset: str
    name: str
    units: int
    amount: Decimal
    is_new: bool
    details: dict = field(default_factory=dict)
    previous_metadata_cid: str = ''


@dataclass(frozen=True)
class Plan:
    """A town that was checked and not made."""

    title: str
    wares: list
    options: dict


# ---------- Checking what an admin chose ----------

def read_title(value):
    title = ' '.join(str(value or '').split())
    if not 1 <= len(title) <= 60:
        raise PlanError('Give the town a name of at most 60 characters.', 'title')
    if Land.objects.here().filter(title__iexact=title).exists():
        raise PlanError('There already is a town with that name.', 'title')
    return title


def read_ware(user, unit, values, title=''):
    """One of the four, checked. values: from (NEW or EXISTING), then name, supply, units and about, or coin and deposit."""
    values = values or {}
    if values.get('from', NEW) == EXISTING:
        return _read_existing(user, unit, values)
    if values.get('from', NEW) != NEW:
        raise PlanError('Choose a new one or a coin you have.', 'from')
    try:
        issuer = require_issuer()
        asset, units, amount = quibloom._read_new_coin(
            issuer, values.get('name') or NAMES[unit], SUPPLY[unit] if values.get('supply') in (None, '') else values['supply'],
            DECIMALS if values.get('units') in (None, '') else values['units'],
        )
    except ChainError as exc:
        text = str(exc)
        where = 'supply' if text.startswith('The number of coins') else 'units' if 'decimal places' in text else 'name'
        raise PlanError(text.replace('open the game with that coin', 'use the one that exists'), where) from exc
    if asset in taken_names():
        raise PlanError(f'{asset} already belongs to a town. Choose another name.', 'name')
    name = quibloom.coin_title(asset)
    details = {'name': name, 'type': 'Tokens', 'description': str(values.get('about') or '').strip() or about(unit, title), 'keywords': f'quib frontier, {name.lower()}, game'}
    try:
        build_asset_metadata(asset, details)
    except ValueError as exc:
        raise PlanError(str(exc), 'about') from exc
    return PlannedWare(unit, asset, name, units, amount, True, details)


def taken_names():
    """The assets of the towns on this network."""
    found = Ware.objects.filter(land__network_mode=get_current_network_mode()).exclude(land__status=Land.STATUS_FAILED)
    return set(found.values_list('asset', flat=True))


def about(unit, title):
    """What people read about a new asset when the admin writes nothing."""
    return WHAT_FOR[unit].format(town=title or 'Quib Frontier')


def _read_existing(user, unit, values):
    try:
        asset = normalize_coin(values.get('coin'))
    except ChainError as exc:
        raise PlanError(str(exc), 'coin') from exc
    if asset == EVR:
        raise PlanError('A town needs a coin that was made on Evrmore. EVR can\'t be used here.', 'coin')
    issuer = get_issuer()
    if issuer and asset.startswith((f'{issuer.root_name}/POOL_', f'{issuer.root_name}/LEND_')):
        raise PlanError('This stands for a share or a loan somewhere else on this site. Choose an ordinary coin.', 'coin')
    before = ''
    if unit == COIN:
        require_local_coin(user, asset)
        before = coin_data(asset).get('ipfs_hash') or ''
    try:
        amount = parse_amount(values.get('deposit') or 0, asset, 'This')
        held = quibloom._spendable(user_addresses(user), asset)
        if amount > held:
            raise ChainError(f'You can put in at most {plain(held)} at once.')
    except ChainError as exc:
        raise PlanError(str(exc), 'deposit') from exc
    return PlannedWare(unit, asset, quibloom.coin_title(asset).rpartition('/')[2], coin_units(asset), amount, False, previous_metadata_cid=before)


def local_coins_in_use():
    """A company currency cannot belong to two live or opening towns on the same network."""
    return set(Ware.objects.filter(unit=COIN, land__network_mode=get_current_network_mode())
               .exclude(land__status=Land.STATUS_FAILED).values_list('asset', flat=True))


def require_local_coin(user, asset):
    """A town's existing currency must be eligible for a separately founded company."""
    from Exchange import companies
    issuer = get_issuer()
    if issuer and asset == issuer.root_name:
        raise PlanError('The Counting House main asset is not a local town currency. Choose a coin of this town.', 'coin')
    if asset in local_coins_in_use():
        raise PlanError('That coin already belongs to another town. Choose a separate currency.', 'coin')
    if any(mark in asset for mark in '#~$') or asset.endswith('!'):
        raise PlanError('Choose an ordinary asset that can become a company.', 'coin')
    try:
        if not quibloom.is_reissuable(asset):
            raise PlanError('The coin must be reissuable so this town can have its own company.', 'coin')
        if not companies.may_found(user, asset):
            raise PlanError('You or the site must control the administrator token of this coin so a company can be founded.', 'coin')
    except ChainError as exc:
        raise PlanError(str(exc), 'coin') from exc


def read_plan(user, title, wares, options):
    """Check everything without sending anything. Raises PlanError. wares: unit -> values of read_ware."""
    title = read_title(title)
    found = [read_ware(user, unit, (wares or {}).get(unit), title) for unit in UNITS]
    check_apart(found)
    try:
        values = town_options.to_json(town_options.read(options or {}))
    except town_options.OptionError as exc:
        raise PlanError(str(exc), 'options') from exc
    check_issuance_cap(found, values)
    return Plan(title, found, settled(values, title, found))


def check_issuance_cap(wares, values):
    local = next(ware for ware in wares if ware.unit == COIN)
    try:
        issued = local.amount if local.is_new else Decimal(str(coin_data(local.asset)['amount']))
    except (ChainError, KeyError, ArithmeticError) as exc:
        raise PlanError('Could not check the existing currency supply.', 'options') from exc
    if Decimal(values['mint_cap']) < issued:
        raise PlanError('The town issuance cap cannot be below the initial or already issued supply.', 'options')


def settled(values, title, wares):
    """The options with what is left to the site chosen, once and for good: which goods the town is rich in and short of."""
    return specialty.settle(values, specialty.seed_of(title, [ware.asset for ware in wares]))


def check_apart(wares):
    """Four that players can tell apart. Raises PlanError, whose field is the unit of the second one."""
    seen = {}
    for ware in wares:
        for what in (ware.asset, ware.name.lower()):
            if seen.setdefault(what, ware.unit) != ware.unit:
                raise PlanError(f'{ware.name} is chosen twice. Each of the four has to be another one.', ware.unit)


@on_its_network
def cost(user, wares):
    """What opening asks for in EVR in all, before anything is sent. wares: PlannedWare or Ware, only those not sent yet."""
    new = sum(ware.is_new for ware in wares)
    issue = to_amount(ISSUE_COSTS['sub'][1]) * new
    fee = quibloom.fee_for(ISSUE_BYTES + 3 * quibloom.INPUT_BYTES) * new + quibloom.fee_for(MOVE_BYTES + 4 * quibloom.INPUT_BYTES) * (len(wares) - new)
    # A planned import, or an unfinished new-style import with its published CID.
    # Old pending imports have no CID and keep their original transfer-only path.
    imports = sum(ware.unit == COIN and not ware.is_new and
                  (isinstance(ware, PlannedWare) or bool(ware.metadata_cid)) for ware in wares)
    metadata = to_amount(CHANGE_COST if tolls_work() else ISSUE_COSTS['reissue'][1]) * imports if imports else Decimal(0)
    fee += quibloom.fee_for(ISSUE_BYTES + 3 * quibloom.INPUT_BYTES) * imports
    wallet = quibloom._spendable(user_addresses(user), EVR)
    return {'new': new, 'issue': issue, 'metadata': metadata, 'fee': fee, 'total': issue + metadata + fee, 'wallet': wallet, 'enough': wallet >= issue + metadata + fee, 'payments': len(wares)}


def _check_can_pay(price):
    if not price['enough']:
        raise ChainError(
            f'Opening this town takes about {plain(price["total"])} EVR in all, and you have {plain(price["wallet"])} in your wallet. Nothing was sent.'
        )


def rules_hash(options_json, coins):
    """The options and the assets as one fingerprint. coins: unit -> full name."""
    text = json.dumps({'version': VERSION, 'coins': coins, 'options': options_json}, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(text.encode()).hexdigest()


def rehearse(user, plan):
    """Open the town in the database only and take it back, to find out if its options and amounts work together.

    Returns {owner: {unit: sats}}: where everything will be on the first day.
    """
    uptime.ensure()
    try:
        with transaction.atomic():
            land = _save(user, plan, new_vault())
            _fill(land)
            found = {}
            for owner, unit, sats in Account.objects.filter(land=land, unit__in=UNITS, sats__gt=0).order_by('id').values_list('owner', 'unit', 'sats'):
                found.setdefault(owner, {})[unit] = sats
            transaction.set_rollback(True)
            return found
    except TownError as exc:
        raise PlanError(f'The town can\'t start like this: {exc}', 'options') from exc


# ---------- Opening ----------

def create_land(user, title, wares, options=None):
    """Open a town, paid by user. Returns the Land, whose .problem says what is still to be done, or ''."""
    plan = read_plan(user, title, wares, options)
    _check_can_pay(cost(user, plan.wares))
    rehearse(user, plan)
    pot = new_vault()
    # Decided once, so that the metadata and what is issued agree even if an admin changes the setting meanwhile.
    reissuable = coin_supply.new_coins_reissuable()
    # Slow, and it can fail, so it comes before anything is saved.
    cids = {ware.unit: _publish(plan, ware, pot, True if ware.unit == COIN else reissuable) for ware in plan.wares if ware.is_new or ware.unit == COIN}
    with transaction.atomic():
        # Serialize new currency reservations for this network on the issuer row.
        # Recheck after the possibly slow IPFS work, before saving or paying.
        MainAsset.objects.select_for_update().filter(network_mode=get_current_network_mode()).first()
        local = next(ware for ware in plan.wares if ware.unit == COIN)
        if local.asset in local_coins_in_use():
            raise PlanError('That coin already belongs to another town. Choose another currency.', 'coin')
        land = _save(user, plan, pot, cids, reissuable)
    land.problem = ''
    try:
        continue_opening(land, user)
    except ChainError as exc:
        if give_up(land):
            raise
        land.problem = str(exc)
    return land


def _save(user, plan, pot, cids=None, reissuable=True):
    land = Land.objects.create(
        title=plan.title, options=plan.options, rules_hash=rules_hash(plan.options, {ware.unit: ware.asset for ware in plan.wares}),
        pot=pot, created_by=user,
    )
    Ware.objects.bulk_create(
        Ware(land=land, unit=ware.unit, asset=ware.asset, name=ware.name, units=ware.units, is_new=ware.is_new, amount_sats=to_sats(ware.amount),
             metadata_cid=(cids or {}).get(ware.unit, ''), previous_metadata_cid=ware.previous_metadata_cid, reissuable=True if ware.unit == COIN else reissuable)
        for ware in plan.wares
    )
    return land


def _publish(plan, ware, pot, reissuable):
    """Store the new or merged metadata of a town asset on IPFS. Returns the CID."""
    is_coin = ware.unit == COIN
    terms = {
        'agreement': 'town coin' if is_coin else 'town good', 'town': plan.title, 'supply': plain(ware.amount), 'more_can_be_made': reissuable,
        'making_more': coin_supply.more_can_be_made_text(reissuable), 'pot': pot.address,
        'start': 'The whole supply starts in the town. Nobody received any beforehand, and the admins can\'t take any out through the site.',
        'where_rewards_come_from': (
            'Wages, bonuses and prizes are a share of what the town still holds, and of what players pay in fees or lose. '
            'The town makes no new coins for them.' if is_coin else
            'What quibs gather is a share of what nobody has found yet. What players use goes back there. The town makes no more for it.'
        ),
        'counting': 'Who owns what inside the town is counted by the site. Only shipments into and out of the town are on the network.',
        'coins': {one.unit: one.asset for one in plan.wares}, 'options': plan.options,
        'rules_hash': rules_hash(plan.options, {one.unit: one.asset for one in plan.wares}),
        'money': ledger.policy_terms(None, making=ware.amount),
        'changing_rules': (
            'The admins of the site can change the options later, like a central bank changes its rates. Each change is a deed '
            'of the town record, which every guard does again, and a line of the money record before it takes effect.'
        ),
    }
    burned = Decimal(str(plan.options.get('fee_burn_percent', 0)))
    if is_coin and burned:
        terms['destroying'] = (
            f'{plain(burned)} percent of the fees for the town chest are destroyed. They stay in the town address under '
            '"burned", where no rule of the game moves them, and the town record shows each one.'
        )
    if ware.is_new:
        original = build_asset_metadata(ware.asset, ware.details)
    else:
        before = ware.previous_metadata_cid
        try:
            original = fetch_metadata_json(before) if before else build_asset_metadata(
                ware.asset, {'name': ware.name, 'type': 'Tokens', 'description': about(COIN, plan.title)})
            if not isinstance(original, dict):
                raise ValueError('Not a JSON object')
        except ValueError as exc:
            raise ChainError(f'The existing metadata of {ware.asset} could not be read. Nothing was sent.') from exc
        # The original exact metadata remains recoverable from its CID. Preserve
        # all non-conflicting fields and the old practice terms in the merged object.
        terms['start'] = 'Existing coins were deposited from the creator wallet. No new units were issued.'
        terms['deposit'] = plain(ware.amount)
        terms['supply'] = plain(Decimal(str(coin_data(ware.asset)['amount'])))
        terms['money'] = ledger.policy_terms(ware.asset)
        terms['previous_metadata'] = before
    prior_terms = original.get('practice') if isinstance(original.get('practice'), dict) else {}
    metadata = asset_guide.finish(
        {**original, 'practice': {**prior_terms, 'version': METADATA_VERSION, 'network': get_current_network_mode(), **terms}},
        'sub' if '/' in ware.asset else 'main', (
            'The independent currency of a town in Quib Frontier. Quibs earn wages in it and players pay local prices in it.' if is_coin else
            f'One of the goods of a town in Quib Frontier. Quibs gather and make it, players trade and spend it in town, and only '
            'shipments into and out of the town are on the network.'
        ), game=asset_guide.FRONTIER,
        proof='"practice" holds the options of the town and their hash (rules_hash). The guards of the town repeat its record by them.',
        strict=ware.is_new,
    )
    try:
        return store_asset_metadata(metadata)
    except StorageUnavailable as exc:
        raise ChainError(
            f'The details of {ware.name} could not be stored, because file storage (IPFS) is off. Nothing was sent. Try again later.'
        ) from exc


@on_its_network
def continue_opening(land, user=None):
    """Send what was not sent yet, one after the other. Safe to call again after anything that went wrong.

    user: who pays, and whose coins are put in. The one who opened it without that.
    """
    user = user or land.created_by
    left = list(land.ware_set.filter(action=None))
    if land.status != Land.STATUS_SETTING_UP or not left:
        return refresh_land(land)
    unsure = land.ware_set.filter(action__status=ChainAction.STATUS_SENDING).first()
    if unsure:
        raise ChainError(f'The network has not answered yet about {unsure.name}. Look again in a few minutes. Nothing more was sent.')
    _check_can_pay(cost(user, left))
    for ware in left:
        action = quibs._in_turn(lambda: _send(land, ware, user))
        if action.status == ChainAction.STATUS_SENDING and ware != left[-1]:
            # What follows would spend the change of this one.
            raise ChainError(f'The network has not answered yet about {ware.name}, so the rest was not sent. Look again in a few minutes, and go on then.')
    return refresh_land(land)


def _send(land, ware, user):
    payer = user_party(user)
    build = AtomicTransaction(payer)
    amount = to_amount(ware.amount_sats)
    previous_supply = None
    if ware.is_new:
        build.issue_asset(
            'sub', ware.asset, land.pot.address, quantity=int(amount), units=ware.units, metadata_cid=ware.metadata_cid,
            owner=treasury_party(require_issuer()), reissuable=ware.reissuable,
        )
        summary = f'Made {plain(amount)} {ware.asset} for the town {land.title}'
    else:
        build.move(payer, land.pot.address, ware.asset, amount)
        summary = f'Put {plain(amount)} {ware.asset} in the town {land.title}'
        if ware.unit == COIN and ware.metadata_cid:
            from Exchange import companies, founding
            data = coin_data(ware.asset)
            previous_supply = Decimal(str(data['amount']))
            if previous_supply > Decimal(land.rules['mint_cap']):
                raise ChainError('The imported supply now exceeds the town issuance cap. Nothing was sent.')
            if (data.get('ipfs_hash') or '') != ware.previous_metadata_cid or not int(data.get('reissuable') or 0):
                raise ChainError('The currency metadata or control changed after planning. Nothing was sent.')
            if not companies.may_found(user, ware.asset):
                raise ChainError('The currency administrator token is no longer controlled by this wallet or the site. Nothing was sent.')
            owner = founding._owner(payer, ware.asset)
            build.reissue_asset(ware.asset, owner.change, 0, owner=owner, metadata_cid=ware.metadata_cid, reissuable=True)
            summary += ' and published the town identity without minting new coins'
    minted = ledger.prepare(
        ledger.MINT, coin=ware.asset, amount=amount, place=f'frontier:{land.pk}', what=summary, by=ledger.ADMIN,
        facts={'rules_hash': land.rules_hash, 'metadata': ware.metadata_cid, 'to': 'the town'},
    ) if ware.is_new else None
    adopted = ledger.prepare(ledger.RULE, coin=ware.asset, place=f'frontier:{land.pk}', by=ledger.ADMIN,
        what=f'Adopted existing {ware.asset} as the currency of {land.title}', rule='town_currency_adoption',
        before='', after=land.title, facts={'previous_supply': plain(previous_supply), 'new_units': '0',
        'metadata': ware.metadata_cid, 'rules_hash': land.rules_hash}) if previous_supply is not None else None

    def record(action):
        # Writing first takes the lock, so of two at once only one gets further.
        if lock(land).status != Land.STATUS_SETTING_UP or not Ware.objects.filter(pk=ware.pk, action=None).update(action=action):
            raise ChainError(f'{ware.name} was already sent.')
        if minted:
            minted.write(action)
        if adopted:
            adopted.write(action)
    return perform(user, 'frontier_open', summary, build, record=record, details={
        'town': land.pk, 'asset': ware.asset, 'metadata': ware.metadata_cid,
        'previous_metadata': ware.previous_metadata_cid,
        **({'previous_supply': plain(previous_supply)} if previous_supply is not None else {}),
    })


@undo_for('frontier_open')
def _undo_send(action):
    """It is to be sent again, and was not paid for."""
    Ware.objects.filter(action=action).update(action=None)


def give_up(land):
    """Forget a town of which nothing was sent, so that its name is free again. Returns whether it could be."""
    with transaction.atomic():
        now = lock(land)
        if now.status != Land.STATUS_SETTING_UP or now.ware_set.exclude(action=None).exists():
            return False
        suffix = f' (failed {land.pk})'
        Land.objects.filter(pk=land.pk).update(status=Land.STATUS_FAILED, title=now.title[:60 - len(suffix)] + suffix)
    land.refresh_from_db(fields=['status', 'title'])
    return True


def refresh_land(land):
    """Open a town once everything that it starts with is in a block. Safe to run at any time, and by several at once."""
    if land.status == Land.STATUS_SETTING_UP and not _missing(land):
        uptime.ensure()
        try:
            with transaction.atomic():
                now = lock(land)
                if now.status == Land.STATUS_SETTING_UP and not _missing(now):
                    Land.objects.filter(pk=land.pk).update(status=Land.STATUS_OPEN)
                    _fill(now)
        except TownError:
            # It was rehearsed before anything was paid, so this only happens when the game was changed since.
            logger.exception('The town %s could not be opened.', land.pk)
    land.refresh_from_db(fields=['status'])
    return land


def _missing(land):
    return land.ware_set.count() != len(UNITS) or land.ware_set.exclude(action__status=ChainAction.STATUS_CONFIRMED).exists()


def _fill(land):
    wares = {ware.unit: ware for ware in land.ware_set.select_related('action')}
    data = {'wares': {unit: ware.amount_sats for unit, ware in wares.items()}, 'txids': {unit: ware.action.txid for unit, ware in wares.items() if ware.action}}
    with take_turn(land, deed=('opened', data)) as turn:
        deeds.opened(turn, data)
    play.begin(land)


# ---------- Running a town ----------

def require_ready(land):
    """A town whose coins are there, also while it is paused."""
    if refresh_land(land).status == Land.STATUS_SETTING_UP:
        raise ChainError('This town is being set up. Try again in about a minute.')
    if land.status == Land.STATUS_FAILED:
        raise ChainError('This town could not be set up.')
    return land


def require_open(land):
    if require_ready(land).status == Land.STATUS_PAUSED:
        raise ChainError('This town is paused. You can still move everything to your wallet.')
    return land


def pause(land):
    """Time stands still in the town from now on. Players can still move out what they have."""
    require_ready(land)
    uptime.ensure()
    with transaction.atomic():
        if lock(land).status == Land.STATUS_OPEN:
            _record_status(land, Land.STATUS_PAUSED)
            Land.objects.filter(pk=land.pk).update(paused_at=timezone.now())
    land.refresh_from_db()


def _record_status(land, status):
    data = {'status': status}
    with take_turn(land, deed=('status', data)) as turn:
        deeds.set_status(turn, data)


def reopen(land):
    """Time goes on from where it stood."""
    require_ready(land)
    uptime.ensure()
    with transaction.atomic():
        now = lock(land)
        if now.status == Land.STATUS_PAUSED:
            stood = clock.now(now)
            now.paused_at = None
            # The clock already leaves out outages, so the pause is only what it would show too much now.
            now.paused_seconds += max(0, clock.now(now) - stood)
            now.save(update_fields=['paused_at', 'paused_seconds', 'updated_at'])
            _record_status(land, Land.STATUS_OPEN)
    land.refresh_from_db()


def change_rules(land, typed, reason=''):
    """Change options of a town, the way a central bank changes its rates. typed: key -> what was typed, of those to change.

    The change is a deed of the town's record, so every guard does it again, and each changed option is a line of the money
    record, with its value before and after and why, before it takes effect. Returns {key: (before, after)}. Raises
    ChainError, and changes nothing, when a value is wrong, when the options don't fit together, or when the change could
    not be made public.
    """
    require_ready(land)
    known = town_options.by_key()
    current = town_options.from_json(land.options)
    changed = {}
    for key, text in typed.items():
        option = known.get(key)
        if option is None or option.fixed:
            raise ChainError('That rule can\'t be changed.')
        try:
            value = town_options._read_one(option, text, 8)
        except town_options.OptionError as exc:
            raise ChainError(str(exc)) from exc
        if value != current[key]:
            changed[key] = value
    if not changed:
        raise ChainError('Nothing changed: each rule already has that value.')
    values = {**current, **changed}
    if (not current['follows_reference'] and values['follows_reference']) or (current['local_policy'] and not values['local_policy']):
        raise ChainError('An independent town cannot return to the shared rate.')
    if current['reserve_policy'] and not values['reserve_policy']:
        raise ChainError('Essential reserve protection cannot be disabled after adoption.')
    try:
        town_options.check(values)
    except town_options.OptionError as exc:
        raise ChainError(str(exc)) from exc
    stored, before = town_options.to_json(values), town_options.to_json(current)
    new_hash = rules_hash(stored, {ware.unit: ware.asset for ware in land.ware_set.all()})
    statements = [
        ledger.prepare(
            ledger.RULE, coin=land.wares[COIN].asset, place=f'frontier:{land.pk}', by=ledger.ADMIN, reason=reason, required=True,
            what=f'{known[key].label} in {land.title}', rule=key, before=before[key], after=stored[key],
            facts={'town': land.title, 'rules_before': land.rules_hash, 'rules_after': new_hash},
        )
        for key in changed
    ]
    data = {'options': stored, 'before': land.rules_hash, 'rules_hash': new_hash, 'changed': sorted(changed)}
    with transaction.atomic():
        with take_turn(land, deed=('rules', data)) as turn:
            if current['follows_reference'] and values['local_policy']:
                from . import granary
                if granary.followed_rate(turn.land) != values['bond_base_rate']:
                    raise ChainError('The shared rate changed just now. Review the independent rate and retry.')
            deeds.change_rules(turn, data)
        for statement in statements:
            statement.write()
    land.refresh_from_db()
    land.__dict__.pop('rules', None)
    return {key: (before[key], stored[key]) for key in changed}


def detach_rate(land, reason=''):
    """Keep today's recorded benchmark, then make future choices local."""
    from . import granary
    require_ready(land)
    if not land.rules.get('follows_reference'):
        raise ChainError('This town already sets its own rates.')
    recorded = granary.followed_rate(land)
    if recorded is None:
        raise ChainError('The recorded shared rate is unavailable. Reopen the town or let its record catch up first.')
    return change_rules(land, {'follows_reference': False, 'local_policy': True, 'bond_base_rate': recorded, 'reserve_policy': True},
                        reason or 'Adopt the current rate as this town’s independent policy rate.')


def rules_hashes(land):
    """Every fingerprint that the rules of a town have had, the first one first."""
    from .models import Deed
    found = []
    for body in Deed.objects.filter(land=land, body__contains='"what":"rules"').order_by('number').values_list('body', flat=True):
        found.append(json.loads(body)['data']['before'])
    return [*found, land.rules_hash]


@on_its_network
def supply(land, user, unit, amount, to_quibery=False):
    """Give coins to the chest, or goods to the wild, from an admin's wallet. Returns the Shipment. It can't be taken out again.

    to_quibery: coins for the reserve of the Quibery in this town instead, from which it trades town bonds (bonds.py)."""
    ware = require_ready(land).wares.get(unit)
    if ware is None:
        raise ChainError('Choose the coin or one of the goods of this town.')
    if to_quibery and (unit != COIN or not land.rules['quibery_band'] or not land.rules['bond_limit_weeks']):
        raise ChainError('Only coins go to the reserve of the Quibery, and only in a town where it trades bonds.')
    amount = parse_amount(amount, ware.asset)
    held = quibloom._spendable(user_addresses(user), ware.asset)
    if held < amount:
        raise ChainError(f'You have {plain(held)} {ware.name} in your wallet.')
    payer = user_party(user)
    quibloom._check_can_pay(payer)
    build = AtomicTransaction(payer)
    build.move(payer, land.pot.address, ware.asset, amount)

    def record(action):
        from .wharf import same_pot
        same_pot(land)
        Shipment.objects.create(land=land, kind=Shipment.FUND if to_quibery else Shipment.SUPPLY, unit=unit, sats=to_sats(amount), action=action)
    # When it never happens nothing was counted, so there is nothing to undo.
    where = 'the reserve of the Quibery in' if to_quibery else 'the town'
    action = perform(user, 'frontier_supply', f'Gave {plain(amount)} {ware.asset} to {where} {land.title}', build, record=record)
    return Shipment.objects.select_related('action').get(action=action)


@on_its_network
def check_money(land):
    """For each unit what should lie in the pot, and what does. Shipments on their way can make a short difference.

    There can be more EVR than that: anybody can send some to an address, and it becomes nobody's."""
    should = totals(land)
    return [
        {'ware': ware, 'should': to_amount(should[unit]), 'pot': balance(land.pot.address, ware.asset)} for unit, ware in land.cargo.items()
    ]
