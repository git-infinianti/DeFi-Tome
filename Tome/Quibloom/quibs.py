"""Quibs as assets: each pet is one of a kind on the Evrmore network.

A player pays for the asset, and what it looks like is drawn as draw.py describes. While a
quib plays, its asset is at an address of its own, its vault, with a little EVR that the player
set aside for the day it leaves. When it leaves for good the asset is burned, together with the
proof of how that came. That EVR pays the network fee, and the rest of it goes back to the
player. Taking a quib out to a wallet, which carries a record of its stats, and bringing one in
are separate from both. A player can also burn a quib for a new one, in one transaction (reroll). So is paying its upkeep from a wallet, from which the interest of quibs is paid (see interest.py).

Every transaction is a QuibMove or an Upkeep, saved before it is sent. settle() puts it into effect
in the game once the network has it, and the undo functions take it back when it never happened.
"""
import base64
import logging
import secrets
from decimal import Decimal

import httpx

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from Frontier.models import Resident
from Chain import asset_guide
from Media.asset_metadata import build_asset_metadata, store_asset_metadata
from Media.kubo_api import KuboAPIUploader, StorageUnavailable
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
    new_vault,
    spendable_outputs,
    to_amount,
    to_sats,
    user_addresses,
    user_party,
)
from Chain.issuer import holds, require_issuer, treasury_party
from Chain.models import ChainAction, MainAsset
from Settings.networks import site_network
from Tome.rpc_client import BroadcastBlockedError, assert_broadcast_allowed, using_network_mode
from Wallet.rpc import _resolve_burn_address

from . import art, coin, draw, game, interest, places, proof, trait_stats, upkeep, uptime
from .care import DAY, EGG
from .models import Garden, Keeper, Quib, QuibMove, Upkeep
from .network import on_its_network
from .rules import RARITIES

logger = logging.getLogger(__name__)

METADATA_VERSION = 1
WORD_LENGTH = 64
# EVR in the vault of a quib for the network fee of its burn. That took 0.013 to 0.022 when measured.
BURN_RESERVE = Decimal('0.04')
# A piece of EVR below this hardly pays for being spent. Anyone could send some to a vault.
CRUMB = Decimal('0.01')
# What a transaction that makes a quib gives, in bytes. The name of the main asset comes on top, twice.
MAKING_BYTES = 270
# What burning another quib for it adds, besides two more pieces to take in.
REROLL_BYTES = 200
# How many draws are tried until one gives a look that is not taken.
MAX_TURNS = 1000
# Everyone who gets a quib at the same moment needs the same owner token, one after the other.
TRIES = 5


class NoReserve(ChainError):
    """The EVR in a vault is too little for the network fee."""


class VaultTransaction(AtomicTransaction):
    """Empties the vault of a quib, which pays the fee. What is left of its EVR goes to the player."""

    def __init__(self, quib, player_address):
        vault = quib.vault
        super().__init__(Party(keys={vault.address: vault.wif}, change=player_address, spend_all=True))

    def _pick(self, party, coin, sats):
        outputs = spendable_outputs(party.addresses, coin)
        if coin == EVR:
            outputs = [output for output in outputs if output.sats >= to_sats(CRUMB)]
        outputs = outputs[:MAX_INPUTS_PER_COIN]
        if sum(output.sats for output in outputs) < sats:
            raise NoReserve(f'The vault has too little {coin}.')
        return outputs


# ---------- Getting a quib ----------

@on_its_network
def offer(garden, user):
    """The quib that a player can pay for: the same one again until they do. Shows its commitment."""
    coin.require_open(garden)
    # Notices a quib that has left by now.
    game.visit(garden, user)
    with transaction.atomic():
        keeper = game.locked_keeper(garden, user)
        _check_moves_done(keeper)
        quib = game.current_quib(keeper)
        if quib is None and game.needs_quib(keeper):
            quib = _next_quib(keeper)
            _set(quib, status=Quib.STATUS_OFFERED)
            return quib
        if quib is None or quib.status != Quib.STATUS_OFFERED:
            raise ChainError('You already look after a quib in this game.')
        return quib


def _next_quib(keeper):
    """The quib that a player gets next. It stays the same until it is paid for, so nobody can try for a better draw."""
    quib = keeper.quibs.filter(status=Quib.STATUS_NEXT).first()
    if quib is None:
        quib = Quib.objects.create(
            garden=keeper.garden, keeper=keeper, status=Quib.STATUS_NEXT, **new_draw_fields(keeper.garden),
        )
    return quib


def new_draw_fields(garden):
    """Fix a v2 offer's secret and confirmed block before the player adds a word."""
    with using_network_mode(garden.network_mode):
        tip = call('getblockcount')
        if type(tip) is not int or tip < draw.BLOCK_CONFIRMATIONS - 1:
            raise ChainError('The network has not provided a confirmed block for your quib. Try again later.')
        height = tip - draw.BLOCK_CONFIRMATIONS + 1
        fingerprint = call('getblockhash', height)
    block = {'network': garden.network_mode, 'tip_height': tip, 'height': height, 'hash': fingerprint}
    if not draw.valid_block(block):
        raise ChainError('The network has not provided a valid confirmed block for your quib. Try again later.')
    secret = draw.new_secret()
    return {'secret': secret, 'commitment': draw.commitment(secret, block=block), 'draw_block': block}


def _block_of(quib):
    if quib.catalogue_version == 1:
        return None
    block = quib.draw_block
    if (not draw.valid_block(block) or block['network'] != quib.home.network_mode
            or draw.commitment(quib.secret, block=block) != quib.commitment):
        raise ChainError('The confirmed block for your quib cannot be read. Please tell the site admin.')
    return block


@on_its_network
def cost(garden, user, old=None):
    """What a new quib costs in EVR at most. Nothing is sent.

    reserve is set aside for its leaving, and what that does not use comes back.
    old: the quib that is burned for it. What was set aside for that one is used again, which is `moved`.
    """
    moved = min(coin._spendable([old.vault.address], EVR), BURN_RESERVE) if old else Decimal(0)
    issue, reserve = to_amount(ISSUE_COSTS['unique'][1]), BURN_RESERVE - moved
    addresses = user_addresses(user)
    # Pays with the largest pieces first, as the transaction will.
    pieces, covered = 0, Decimal(0)
    outputs = spendable_outputs(addresses, EVR)
    for output in outputs[:MAX_INPUTS_PER_COIN]:
        if covered > issue + 1:
            break
        pieces, covered = pieces + 1, covered + to_amount(output.sats)
    if covered <= issue + 1:
        # What the player still has to add comes as another piece.
        pieces += 1
    # Besides those pieces it takes in the owner token, and an old quib with what was set aside for it.
    size = MAKING_BYTES + 2 * len(require_issuer().root_name) + coin.INPUT_BYTES * (pieces + 1)
    fee = coin.fee_for(size + (REROLL_BYTES + 2 * coin.INPUT_BYTES if old else 0))
    total, wallet = issue + fee + reserve, to_amount(sum(output.sats for output in outputs))
    return {'issue': issue, 'fee': fee, 'reserve': reserve, 'moved': moved, 'total': total, 'wallet': wallet, 'enough': wallet >= total}


@on_its_network
def adopt(garden, user, word=''):
    """Pay for the offered quib, whose draw the player completes with a word. Returns the Quib."""
    issuer = require_issuer()
    quib = _fix_draw(_without_parents(offer(garden, user)), issuer, word)
    _publish(quib)
    _give_vault(quib, issuer)
    player = user_party(user)

    def record(action):
        keeper = game.locked_keeper(garden, user)
        if not Quib.objects.filter(pk=quib.pk, status=Quib.STATUS_OFFERED).update(status=Quib.STATUS_MAKING):
            raise ChainError('Your quib is already being made.')
        QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_MAKE, keeper=keeper, action=action)

    def send():
        build = AtomicTransaction(player)
        build.issue_asset(
            'unique', quib.asset, quib.vault.address, metadata_cid=quib.metadata_cid, owner=treasury_party(issuer),
        )
        build.move(player, quib.vault.address, EVR, BURN_RESERVE)
        # Says nothing about the draw: the egg is still a surprise.
        return perform(user, 'quibloom_adopt', f'Got a new quib in {garden.title}', build, record=record)
    _in_turn(send)
    settle(garden, user)
    _look_at_fund(garden)
    quib.refresh_from_db()
    return quib


@undo_for('quibloom_adopt')
def _undo_adopt(action):
    """The quib is on offer again, with the same draw."""
    [move] = _moves_of(action)
    _not_made(move, game.locked_keeper(move.keeper.garden, action.user), Quib.STATUS_OFFERED)


def _not_made(move, keeper, status):
    move.quib.refresh_from_db()
    # It plays when the network had it at first, and lost it later.
    if move.quib.status == Quib.STATUS_MAKING or (move.quib.status == Quib.STATUS_PLAYING and _taken_back(keeper)):
        _set(move.quib, status=status)


# ---------- Burning one for a new one ----------

@on_its_network
def offer_reroll(garden, user):
    """(the quib that plays, the one that a player can burn it for). The second is the same again until it is paid for."""
    coin.require_open(garden)
    game.visit(garden, user)
    with transaction.atomic():
        keeper = game.locked_keeper(garden, user)
        _check_moves_done(keeper)
        old = game.current_quib(keeper)
        if old is None or old.status != Quib.STATUS_PLAYING:
            raise ChainError('You have no quib in this game that you could burn for a new one.')
        if keeper.pet['stage'] == EGG:
            raise ChainError('Your egg has not hatched yet. Hatch it first, so that you know what you burn.')
        return old, _next_quib(keeper)


@on_its_network
def reroll(garden, user, asset, word=''):
    """Burn the quib that plays and make a new one, in one transaction: both happen, or neither does. Returns the new Quib.

    asset: the quib that the player agreed to burn. It can be burned while it is about to leave. The new one is drawn and
    paid for like any other. What was set aside for the old one goes to the new one, and its upkeep is lost.
    """
    issuer = require_issuer()
    old, quib = offer_reroll(garden, user)
    if old.asset != asset:
        raise ChainError('This is not the quib that you play with now, so nothing was burned. Look again and retry.')
    price = cost(garden, user, old)
    if not price['enough']:
        # Before the draw, which can be read on IPFS from then on.
        raise ChainError(f'You need up to {proof.plain(price["total"])} EVR for this, and have {proof.plain(price["wallet"])}.')
    quib = _fix_draw(_without_parents(quib), issuer, word)
    _publish(quib)
    _give_vault(quib, issuer)
    player = user_party(user)

    def send():
        # Again for each try, because time went on for the old one.
        _old, stats = _stats_now(garden, user, even_leaving=True)
        document = {**stats, 'reason': Quib.LEFT_REROLL, 'replaced_by': quib.asset}
        try:
            cid = store_asset_metadata(document)
        except StorageUnavailable as exc:
            raise ChainError(
                'The record of your quib could not be saved, because file storage (IPFS) is off. Nothing was burned or paid.'
            ) from exc
        vault = Party(keys={old.vault.address: old.vault.wif}, change=player.change)
        build = AtomicTransaction(player)
        build.move(vault, _resolve_burn_address('global_burn_address'), old.asset, 1, message=cid)
        build.issue_asset(
            'unique', quib.asset, quib.vault.address, metadata_cid=quib.metadata_cid, owner=treasury_party(issuer),
        )
        rest = coin._spendable([old.vault.address], EVR)
        for sender, address, amount in (
            (vault, quib.vault.address, min(rest, BURN_RESERVE)), (vault, player.change, rest - BURN_RESERVE),
            (player, quib.vault.address, BURN_RESERVE - rest),
        ):
            if amount > 0:
                build.move(sender, address, EVR, amount)

        def record(action):
            keeper = game.locked_keeper(garden, user)
            _check_moves_done(keeper)
            current = game.current_quib(keeper)
            if current != old:
                raise ChainError('This quib is not in the game any more.')
            pet = _stop(keeper, at=stats['taken_out'], even_leaving=True)
            if proof.stats_record(current, pet, stats['taken_out']) != stats:
                raise ChainError('Something happened to your quib in the meantime. Please try again.')
            _set(
                current, pet=pet, status=Quib.STATUS_LEFT, left_reason=Quib.LEFT_REROLL,
                left_at=upkeep._moment(stats['taken_out']), burn_proof=document, burn_proof_cid=cid,
            )
            if not Quib.objects.filter(pk=quib.pk, status=Quib.STATUS_NEXT).update(status=Quib.STATUS_MAKING):
                raise ChainError('Your new quib is already being made.')
            QuibMove.objects.create(quib=current, kind=QuibMove.KIND_BURN, keeper=keeper, action=action)
            QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_MAKE, keeper=keeper, action=action)
        return perform(user, 'quibloom_reroll', f'Burned {old.asset} for a new quib in {garden.title}', build, record=record)
    _in_turn(send)
    settle(garden, user)
    _look_at_fund(garden)
    quib.refresh_from_db()
    return quib


@undo_for('quibloom_reroll')
def _undo_reroll(action):
    """The old quib is back in the game as it was, and the new one is on offer again, with the same draw."""
    made, burned = _moves_of(action)
    keeper = game.locked_keeper(made.keeper.garden, action.user)
    _not_made(made, keeper, Quib.STATUS_NEXT)
    old = burned.quib
    old.refresh_from_db()
    if old.status == Quib.STATUS_LEFT and old.left_reason == Quib.LEFT_REROLL:
        game.resume_quib(keeper, old)
        _set(old, left_reason='', left_at=None, burn_proof={}, burn_proof_cid='')


def _without_parents(quib):
    """A quib that is simply paid for has no parents. One that was drawn as the egg of two quibs is only had that way
    (families.py), because its chances were theirs."""
    if not quib.parent_a_id:
        return quib
    if quib.asset:
        raise ChainError(
            'Your next egg was already drawn as the egg of {} and {}. Have it with them under Families first.'.format(
                *(parent.asset for parent in quib.parents)
            )
        )
    _set(quib, parent_a=None, parent_b=None)
    return quib


def _fix_draw(quib, issuer, word):
    """Set the word, the asset and the draw. Later attempts to pay find them as they are."""
    if quib.asset:
        _block_of(quib)
        return quib
    word = ' '.join(str(word or '').split())[:WORD_LENGTH] or secrets.token_hex(8)
    asset = _asset_name(quib, issuer)
    # Read before the transaction, which has to begin with the lock.
    garden, user = quib.garden, quib.keeper.user
    with transaction.atomic():
        game.locked_keeper(garden, user)
        quib.refresh_from_db()
        if quib.asset:
            _block_of(quib)
            return quib
        chances = draw.chances_of(quib)
        block = _block_of(quib)
        for turn in range(MAX_TURNS):
            rarity, traits = draw.draw(quib.secret, word, asset, chances, turn, version=quib.catalogue_version, block=block)
            try:
                with transaction.atomic():
                    _set(
                        quib, word=word, asset=asset, rarity=rarity, traits=traits,
                        looks_key=draw.looks_key(traits, version=quib.catalogue_version),
                    )
                return quib
            except IntegrityError:
                continue  # Another quib looks like this already.
    raise ChainError('No look was found that is not taken yet. Try again later.')


def _asset_name(quib, issuer):
    """The name begins like the commitment that the player saw, so it cannot be picked for a better draw."""
    for start in range(0, len(quib.commitment), 8):
        name = f'{issuer.root_name}#QUIB-{quib.commitment[start:start + 8].upper()}'
        if not Quib.objects.filter(asset=name).exists() and not call('getassetdata', name):
            return name
    raise ChainError('No free name was found for your quib. Try again later.')


def _give_vault(quib, issuer):
    if quib.vault_id:
        return
    with transaction.atomic():
        # One at a time. Two players at once could get the same new address, and with it each other's EVR.
        MainAsset.objects.filter(pk=issuer.pk).update(root_name=issuer.root_name)
        quib.refresh_from_db()
        if quib.vault_id is None:
            _set(quib, vault=new_vault())


def _publish(quib):
    """Store the picture and the description of a drawn quib."""
    if quib.metadata_cid:
        return
    # First, because it fails when the picture cannot be made any more either.
    record, form = _record_of(quib), quib.traits['kind']
    title, rarity = art.title(quib.traits), RARITIES[quib.rarity]
    unpaid = ' or its upkeep is not paid' if upkeep.applies(quib.garden.rules) else ''
    try:
        image = KuboAPIUploader().upload_bytes(
            art.picture(quib.traits, form, render_version=quib.catalogue_version), file_name=f'{quib.asset.replace("#", " ")}.png', cid_version=0,
            show_in_files=True,
        ).cid
        metadata = build_asset_metadata(quib.asset, {
            'name': title,
            'description': (
                f'{title}. {rarity} quib from {quib.garden.title}, a game about looking after a pet. There is only '
                f'one like it.{_parents_line(quib)} If it is neglected{unpaid}, it leaves for good, and this asset is destroyed.'
            ),
            'type': 'Game pet',
            'keywords': f'quibloom, quib, pet, {rarity.lower()}',
            'image_url': f'ipfs://{image}',
            'icon': base64.b64encode(art.icon(quib.traits, form, render_version=quib.catalogue_version)).decode(),
        })
        metadata['quibloom'] = record
        metadata = asset_guide.finish(metadata, 'unique', (
            'A pet in Quibloom. It exists once, earns for whoever looks after it well, and can go to a wallet, be swapped or '
            'move to another game. Neglected, it leaves and is destroyed.'
        ), game=asset_guide.QUIBLOOM, proof='"quibloom" holds its draw: the block, the chances and the traits, so anyone can draw it again.')
        cid = store_asset_metadata(metadata)
    except (OSError, StorageUnavailable, httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ChainError(
            'Your quib could not be drawn, because file storage (IPFS) is off. Nothing was paid. Try again later.'
        ) from exc
    _set(quib, image_cid=image, metadata_cid=cid)


def _parents_line(quib):
    if not quib.parent_a_id:
        return ''
    return ' It hatched from an egg of {} and {}.'.format(*(parent.asset for parent in quib.parents))


def _record_of(quib):
    """All that is needed to repeat the draw. See draw.check_draw."""
    chances = draw.chances_of(quib)
    drawn = quib.rarity, quib.traits
    block = _block_of(quib)
    turn = next(
        (turn for turn in range(MAX_TURNS)
         if draw.draw(quib.secret, quib.word, quib.asset, chances, turn, version=quib.catalogue_version, block=block) == drawn), None,
    )
    if turn is None:
        # The lists of things to wear were changed after the draw. The player keeps what was drawn, so no new draw.
        logger.error('The draw of quib %s cannot be repeated any more.', quib.pk)
        raise ChainError('Your quib was drawn by an older version of this site and cannot be made. Please tell the site admin.')
    record = {
        'version': METADATA_VERSION, 'game': quib.home.title,
        'rarity': quib.rarity, 'rarity_name': RARITIES[quib.rarity], 'traits': quib.traits,
        'catalogue_hash': quib.catalogue_hash, 'chances': chances,
        'draw': {'commitment': quib.commitment, 'secret': quib.secret, 'word': quib.word, 'turn': turn},
    }
    if quib.catalogue_version > 1:
        record.update(
            catalogue_version=quib.catalogue_version, render_version=quib.catalogue_version, block=block,
            trait_stat_rule=trait_stats.RULE,
            trait_stats=trait_stats.profile(quib.traits, version=quib.catalogue_version),
        )
    if quib.parent_a_id:
        # An egg of two quibs (families.py): how its parents changed its chances, which draw.check_draw repeats.
        record['family'] = {
            'rule': draw.FAMILY_RULE, 'parents': [parent.asset for parent in quib.parents],
            'parent_levels': [parent.rarity for parent in quib.parents], 'base_chances': draw.chances(quib.home.rules),
        }
    return record


# ---------- Putting moves into effect ----------

def settle(garden=None, user=None):
    """Put into the game what the network has accepted. Each move once, and safe to run at any time."""
    def accepted(model):
        found = model.objects.filter(settled_at=None, action__status__in=_accepted()).select_related(
            'quib__garden', 'keeper__garden', 'keeper__user', 'action',
        )
        if garden is not None:
            found = found.filter(keeper__garden=garden)
        return found if user is None else found.filter(keeper__user=user)
    for move in accepted(QuibMove):
        # A burned quib is gone for good, so that is only said once it is certain.
        if move.kind != QuibMove.KIND_BURN or move.action.status == ChainAction.STATUS_CONFIRMED:
            try:
                _settle(move)
            except game.GameError:
                logger.exception('Quibloom move %s could not be put into effect.', move.pk)
    # After the moves, because one that brings a quib in can also pay for it.
    for payment in accepted(Upkeep):
        if not QuibMove.objects.filter(action=payment.action_id, settled_at=None).exists():
            _settle_upkeep(payment)


def _accepted():
    return ChainAction.STATUS_SENT, ChainAction.STATUS_CONFIRMED


def _settle(move):
    if move.kind == QuibMove.KIND_BRING_IN:
        uptime.ensure()
    with transaction.atomic():
        keeper = game.locked_keeper(move.keeper.garden, move.keeper.user)
        # Someone else may have settled it, or it may have failed, before the lock.
        if not QuibMove.objects.filter(pk=move.pk, settled_at=None, action__status__in=_accepted()).exists():
            return
        quib = Quib.objects.get(pk=move.quib_id)
        if move.kind == QuibMove.KIND_MAKE:
            game.start_quib(keeper, quib)
        elif move.kind == QuibMove.KIND_BRING_IN:
            if quib.garden_id != keeper.garden_id:
                QuibMove.objects.filter(pk=move.pk).update(before={
                    'garden': quib.garden_id, 'origin': quib.origin_id, 'log': quib.upkeep_log, 'kept': quib.upkeep_kept,
                })
            game.resume_quib(keeper, quib)
        elif move.kind == QuibMove.KIND_BURN:
            _set(quib, status=Quib.STATUS_BURNED)
        QuibMove.objects.filter(pk=move.pk).update(settled_at=timezone.now())


# ---------- Upkeep ----------

@on_its_network
def pay_upkeep(garden, user, period, count):
    """Pay from a wallet to keep a quib. Returns the Upkeep.

    settled_at is empty while nobody knows yet whether the payment went through.
    """
    coin.require_open(garden)
    game.visit(garden, user)
    quib = game.current_quib(game.keeper_for(garden, user))
    payment = coin._twice(lambda: _pay_upkeep(garden, user, quib, period, count))
    settle(garden, user)
    _look_at_fund(garden)
    payment.refresh_from_db()
    return payment


def _pay_upkeep(garden, user, quib, period, count):
    amount, in_coin = _quote(game.keeper_for(garden, user), quib, period, count)
    player = coin._payer_of(garden, user, amount, upkeep.coin_of(garden), upkeep.coin_name(garden))
    if in_coin:
        coin._payer_of(garden, user, in_coin)
    burned = coin._round_down(in_coin * garden.rules['upkeep_burn_percent'] / 100, garden.units) if in_coin else 0
    burn = coin.burn_statement(
        garden, player, burned, f'Destroyed {proof.plain(burned)} {garden.coin} of upkeep in {garden.title}', 'upkeep_burn_percent',
    )

    def prepare(build, pot):
        build.move(player, _upkeep_address(garden), upkeep.coin_of(garden), amount)
        if burned:
            build.move(player, _resolve_burn_address('global_burn_address'), garden.coin, burned, message=coin.burn_message(garden, burn))
        if in_coin > burned:
            build.move(player, pot.change, garden.coin, in_coin - burned)

    def record(action):
        keeper = game.locked_keeper(garden, user)
        _check_moves_done(keeper)
        if game.current_quib(keeper) != quib:
            raise ChainError('This quib is not in the game any more.')
        _quote(keeper, quib, period, count)
        Upkeep.objects.create(
            quib=quib, keeper=keeper, period=period, count=count, amount=amount, coin_amount=in_coin, coin_burned=burned,
            action=action,
        )
        if burn:
            burn.write(action)
    action = coin._send(
        garden, user, player, 'quibloom_upkeep',
        f'Paid {proof.plain(amount)} {upkeep.coin_name(garden)}{f" and {proof.plain(in_coin)} {garden.coin_name}" if in_coin else ""} to keep {quib.asset} in {garden.title}', prepare, record,
    )
    return Upkeep.objects.select_related('action').get(action=action)


def _quote(keeper, quib, period, count):
    """(the price of an upkeep payment that can be made now, that in the coin on top of it)"""
    try:
        return upkeep.quote(keeper, quib, period, count)[:2]
    except game.GameError as exc:
        raise ChainError(str(exc)) from exc


def _settle_upkeep(payment):
    with transaction.atomic():
        keeper = game.locked_keeper(payment.keeper.garden, payment.keeper.user)
        # Interest up to now is on what was paid before.
        game.bring_up_to_date(keeper)
        # As in _settle.
        if not Upkeep.objects.filter(pk=payment.pk, settled_at=None, action__status__in=_accepted()).exists():
            return
        # Also when it left from neglect in the meantime: then the time is of no use, but the record stays right.
        seconds = upkeep.PERIODS[payment.period] * DAY * payment.count
        upkeep.add_time(Quib.objects.get(pk=payment.quib_id), [
            keeper.pet['last_time'], 'paid', seconds, payment.period, payment.count, proof.plain(payment.amount),
            payment.action.txid, *([proof.plain(payment.coin_amount)] if payment.coin_amount else []),
        ])
        Upkeep.objects.filter(pk=payment.pk).update(settled_at=timezone.now())


@undo_for('quibloom_upkeep')
def _undo_upkeep(action):
    """Take the time out again. The quib may be overdue at once, but it still has its days to pay late."""
    payment = Upkeep.objects.select_related('keeper__garden').get(action=action)
    game.locked_keeper(payment.keeper.garden, action.user)
    quib = Quib.objects.get(pk=payment.quib_id)
    for line in list(quib.upkeep_log):
        if line[1] == 'paid' and line[6] == action.txid:
            upkeep.remove_time(quib, line)
    kept = quib.upkeep_kept.get(str(payment.keeper.garden_id))
    if kept:
        # It went to another game in the meantime.
        kept['log'] = [line for line in kept['log'] if line[1] != 'paid' or line[6] != action.txid]
        _set(quib, upkeep_kept=quib.upkeep_kept)
    Upkeep.objects.filter(pk=payment.pk).update(settled_at=None)


def leave_unpaid_quibs(garden=None, limit=20):
    """Let quibs leave whose upkeep is unpaid for too long. Returns how many did. burn_departed() does the rest.

    Only on the network that the site is on. Nobody loses a quib while the fund cannot pay what they earned, or
    while the network cannot be reached or used to pay: it then gets another day.
    """
    # Before anything else, so that time in which the site was off does not count.
    uptime.ensure()
    gardens = Garden.objects.filter(network_mode=site_network(), status=Garden.STATUS_OPEN).select_related('pot')
    if garden is not None:
        gardens = gardens.filter(pk=garden.pk)
    left = 0
    for one in gardens:
        latest = uptime.now(one.network_mode).timestamp() - one.rules['upkeep_grace_days'] * DAY
        due = one.quibs.filter(status=Quib.STATUS_PLAYING, paid_until__lte=latest).select_related('keeper__user')
        due = list(due.order_by('paid_until')[:limit - left])
        if not due:
            continue
        try:
            fund = _fund_that_can_be_used(one)
        except (ChainError, BroadcastBlockedError) as exc:
            logger.warning('Nobody can pay for a quib in Quibloom game %s now, so none leaves: %s', one.pk, exc)
            fund = None
        left += sum(_let_leave(one, quib, fund) for quib in due)
    return left


@on_its_network
def _fund_that_can_be_used(garden):
    """What is in the fund. Raises when the network cannot be reached, or nothing may be sent on it."""
    assert_broadcast_allowed('sendrawtransaction', garden.network_mode)
    return balance(garden.pot.address, garden.coin)


def _let_leave(garden, quib, fund):
    """fund: None while nobody can pay. Returns whether it left. What it depends on is looked at again under the lock."""
    user = quib.keeper.user
    with transaction.atomic():
        keeper = game.locked_keeper(garden, user)
        now = game.bring_up_to_date(keeper)
        if game.current_quib(keeper) != quib:
            return False
        quib = game.current_quib(keeper)
        earned = game.earned(keeper)
        cannot = fund is None or earned > max(fund, 0)
        if keeper.garden.status == Garden.STATUS_OPEN and cannot and now >= upkeep.leaves_at(quib):
            upkeep.hold(quib, now)
            return False
        return upkeep.leave_unpaid(keeper, quib, now)


# ---------- Leaving for good ----------

def visit_absent(garden, limit=None):
    """Bring the pets of players who are away up to now, so that a pet that left is noticed. Longest unseen first."""
    if garden.network_mode != site_network():
        return
    keepers = Keeper.objects.filter(garden=garden).exclude(care_from={}).select_related('user').order_by('updated_at')
    for keeper in list(keepers[:limit]):
        game.visit(garden, keeper.user)


def burn_departed(garden=None, limit=20):
    """Burn the assets of quibs that left for good. Returns how many were sent.

    On the network of each, also while the site is on the other one. Safe to run at any time and by several at once. What cannot be burned now waits, for example
    while the network asks for a higher fee than was set aside: nobody else pays for it.
    """
    # One that its player burned for another is burned already, or comes back.
    # One that retired is burned from its holder's wallet (retirement.py).
    waiting = Quib.objects.filter(status=Quib.STATUS_LEFT).exclude(left_reason__in=(Quib.LEFT_REROLL, Quib.LEFT_RETIRED)).exclude(
        pk__in=_live_moves().filter(kind=QuibMove.KIND_BURN).values('quib'),
    ).select_related('garden', 'vault', 'keeper__user', 'left_entry')
    if garden is not None:
        waiting = waiting.filter(garden=garden)
    sent = 0
    # In any order, so that those that have to wait do not keep the others waiting too.
    for quib in waiting.order_by('?')[:limit]:
        try:
            _burn(quib.garden, quib)
            sent += 1
        except (ChainError, StorageUnavailable) as exc:
            logger.warning('Quib %s left and could not be burned yet: %s', quib.asset, exc)
    return sent


@on_its_network
def _burn(garden, quib):
    document = proof.leaving_proof(quib)
    ok, findings = proof.check_leaving(document)
    if not ok:
        raise ChainError(f'the record does not show that it left: {findings}')
    user = quib.keeper.user
    build = VaultTransaction(quib, user_party(user).change)
    if balance(quib.vault.address, EVR) < CRUMB:
        # Without the fee there is no use for the proof yet.
        raise NoReserve('its vault has no EVR.')
    cid = store_asset_metadata(document)
    build.move(build.payer, _resolve_burn_address('global_burn_address'), quib.asset, 1, message=cid)

    def record(action):
        keeper = game.locked_keeper(garden, user)
        is_waiting = Quib.objects.filter(pk=quib.pk, status=Quib.STATUS_LEFT).exists()
        if not is_waiting or _live_moves().filter(quib=quib, kind=QuibMove.KIND_BURN).exists():
            raise ChainError('This quib was already burned.')
        _set(quib, burn_proof=document, burn_proof_cid=cid)
        QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_BURN, keeper=keeper, action=action)
    # When this never happens, only the move fails and the quib is still waiting: there is nothing to undo.
    perform(user, 'quibloom_burn', f'{quib.asset} left {garden.title} and was destroyed', build, record=record)


# ---------- Out to a wallet and back ----------

@on_its_network
def take_out(garden, user):
    """Send the asset of a player's quib to their wallet, with what was set aside for its leaving.

    That pays the network fee. The transfer carries a record of all stats of the quib, and time
    stands still for it from then on. Not possible while it is about to leave. Returns the Quib.
    """
    coin._require_ready(garden)
    game.visit(garden, user)
    quib, stats, cid = _stats_stored(garden, user)
    player = user_party(user)

    def record(action):
        _record_out(action, game.locked_keeper(garden, user), quib, stats, cid)

    def send(build, vault):
        build.move(vault, player.change, quib.asset, 1, message=cid)
        perform(user, 'quibloom_take_out', f'Took {quib.asset} out of {garden.title}', build, record=record)
    from_vault = VaultTransaction(quib, player.change)
    try:
        send(from_vault, from_vault.payer)
    except NoReserve:
        # Fees rose since. Nobody has to wait for their quib because of that: the wallet pays.
        from_wallet, rest = AtomicTransaction(player), coin._spendable([quib.vault.address], EVR)
        if rest:
            from_wallet.move(from_vault.payer, player.change, EVR, rest)
        send(from_wallet, from_vault.payer)
    settle(garden, user)
    return quib


def _record_out(action, keeper, quib, stats, cid):
    """Take a quib out of the game of a locked keeper, with the record of its stats."""
    _check_moves_done(keeper)
    if game.current_quib(keeper) != quib:
        raise ChainError('This quib is not in the game any more.')
    current = game.current_quib(keeper)
    # Refuses when it is about to leave.
    pet = _stop(keeper, at=stats['taken_out'])
    if proof.stats_record(current, pet, stats['taken_out']) != stats:
        raise ChainError('Something happened to your quib in the meantime. Please try again.')
    _set(quib, pet=pet, status=Quib.STATUS_OUT, saved=stats, saved_cid=cid)
    QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_TAKE_OUT, keeper=keeper, action=action)


def _stats_stored(garden, user):
    """What _stats_now gives, and the CID of the record."""
    quib, stats = _stats_now(garden, user)
    # Slow, so not while the player's row is locked. _record_out checks that it still holds.
    try:
        return quib, stats, store_asset_metadata(stats)
    except StorageUnavailable as exc:
        raise ChainError(
            'The stats of your quib could not be saved, because file storage (IPFS) is off. '
            'Nothing was sent, and your quib is still in the game. Try again later.'
        ) from exc


def _stats_now(garden, user, even_leaving=False):
    """The quib that a player can take out or burn, and its record. Its care is closed, so that the record is exact."""
    with transaction.atomic():
        keeper = game.locked_keeper(garden, user)
        _check_moves_done(keeper)
        at, quib = game.bring_up_to_date(keeper), game.current_quib(keeper)
        problem = '' if even_leaving and quib else game.why_not_out(keeper, quib)
        if problem:
            raise ChainError(problem)
        proof.seal_care(keeper)
        return quib, proof.stats_record(quib, keeper.pet, at)


@undo_for('quibloom_take_out')
def _undo_take_out(action):
    _back_in(_moves_of(action).get(kind=QuibMove.KIND_TAKE_OUT), action.user)


def _back_in(move, user):
    keeper = game.locked_keeper(move.keeper.garden, user)
    move.quib.refresh_from_db()
    if move.quib.status == Quib.STATUS_OUT and move.quib.garden_id == keeper.garden_id:
        game.resume_quib(keeper, move.quib)
        _set(move.quib, saved={}, saved_cid='')


def in_wallets():
    """The quibs that their owners have in a wallet. Not those that live in a town of Quib Frontier: their assets are at their vaults."""
    return Quib.objects.filter(status=Quib.STATUS_OUT).exclude(pk__in=Resident.objects.filter(
        quib__isnull=False, status__in=(Resident.ARRIVING, Resident.HERE, Resident.LEAVING),
    ).values('quib'))


@on_its_network
def movable(garden, user):
    """The quibs in someone's wallet that can come into a game: of any game on this site and its network, whoever took them out."""
    names = {
        name for address in user_addresses(user)
        for name in call('listassetbalancesbyaddress', address) or {} if '#QUIB-' in name
    }
    return list(in_wallets().filter(
        garden__network_mode=garden.network_mode, asset__in=names,
    ).select_related('garden', 'origin'))


@on_its_network
def bring_in(garden, user, asset):
    """Send a quib from a wallet into a game, where it lives on with this player. Returns the Quib.

    It can come from any game of this site. The player pays the network fee, sets EVR aside for the day it leaves,
    as for a new quib, and pays the shortest time of upkeep where it has not played before.
    """
    coin.require_open(garden)
    game.visit(garden, user)
    quib, player = _incoming(garden, user, asset)
    build = AtomicTransaction(player)
    arrival = _bring(build, player, garden, user, quib)

    def record(action):
        _record_in(action, game.locked_keeper(garden, user), quib, arrival)
    perform(user, 'quibloom_bring_in', f'Brought {quib.asset} into {garden.title}', build, record=record)
    settle(garden, user)
    _look_at_fund(garden)
    quib.refresh_from_db()
    return quib


@on_its_network
def swap(garden, user, asset):
    """Put a quib from a wallet in the place of the one that plays, in one transaction: both move, or none.

    The player pays the network fee, and gets back what was set aside for the one that goes out. Returns the Quib
    that comes in.
    """
    coin.require_open(garden)
    game.visit(garden, user)
    quib, player = _incoming(garden, user, asset)
    old, stats, cid = _stats_stored(garden, user)
    vault = Party(keys={old.vault.address: old.vault.wif}, change=player.change)
    build = AtomicTransaction(player)
    build.move(vault, player.change, old.asset, 1, message=cid)
    rest = coin._spendable([old.vault.address], EVR)
    if rest:
        build.move(vault, player.change, EVR, rest)
    arrival = _bring(build, player, garden, user, quib)

    def record(action):
        keeper = game.locked_keeper(garden, user)
        _check_moves_done(keeper, quib)
        _record_out(action, keeper, old, stats, cid)
        _record_in(action, keeper, quib, arrival, is_swap=True)
    perform(user, 'quibloom_swap', f'Swapped {old.asset} for {quib.asset} in {garden.title}', build, record=record)
    settle(garden, user)
    _look_at_fund(garden)
    quib.refresh_from_db()
    return quib


def _incoming(garden, user, asset):
    """(a quib in someone's wallet, the wallet), for bringing it into a game."""
    quib = in_wallets().filter(
        garden__network_mode=garden.network_mode, asset=str(asset),
    ).select_related('garden', 'origin', 'vault').first()
    if quib is None:
        raise ChainError('That is not a quib that can come into this game.')
    # At a desk of the Quibery or at work for a company it stays in the wallet, but it is busy there (places.py).
    busy = places.why_kept(quib)
    if busy:
        raise ChainError(busy)
    if not holds(user_addresses(user), quib.asset):
        raise ChainError('This quib is not in your wallet. Only the person who holds it can bring it in.')
    return quib, user_party(user)


def _bring(build, player, garden, user, quib):
    """Put what bringing a quib in takes in a transaction. Returns the upkeep it pays, or None."""
    build.move(player, quib.vault.address, quib.asset, 1)
    build.move(player, quib.vault.address, EVR, BURN_RESERVE)
    arrival = upkeep.on_arrival(quib, garden)
    if arrival:
        coin._payer_of(garden, user, arrival['price'], upkeep.coin_of(garden), upkeep.coin_name(garden))
        build.move(player, _upkeep_address(garden), upkeep.coin_of(garden), arrival['price'])
    return arrival


def _upkeep_address(garden):
    return (garden.pot if upkeep.goes_to_fund(garden) else garden.upkeep_vault).address


def _record_in(action, keeper, quib, arrival, is_swap=False):
    if not is_swap:
        _check_moves_done(keeper, quib)
    if not game.needs_quib(keeper):
        raise ChainError('You already look after a quib in this game. You can only have one at a time.')
    current = in_wallets().filter(pk=quib.pk).select_related('garden').first()
    if current is None or upkeep.on_arrival(current, keeper.garden) != arrival:
        raise ChainError('This quib was already brought in.')
    _drop_offer(keeper)
    QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_BRING_IN, keeper=keeper, action=action)
    if arrival:
        Upkeep.objects.create(
            quib=quib, keeper=keeper, period=arrival['period'], count=1, amount=arrival['price'], action=action,
        )


@undo_for('quibloom_bring_in')
def _undo_bring_in(action):
    _back_out(_moves_of(action).get(kind=QuibMove.KIND_BRING_IN), action.user)


@undo_for('quibloom_swap')
def _undo_swap(action):
    _undo_bring_in(action)
    _undo_take_out(action)


def _back_out(move, user):
    keeper = game.locked_keeper(move.keeper.garden, user)
    move.quib.refresh_from_db()
    # Before it was settled, it never came in.
    pet = _taken_back(keeper) if move.quib.status == Quib.STATUS_PLAYING else None
    if pet:
        _as_saved(move, pet['last_time'])
    Upkeep.objects.filter(action=move.action).update(settled_at=None)


def _as_saved(move, stopped_at):
    """The quib is in a wallet after all, just as its record says. Only upkeep that was paid since is kept."""
    quib, before, txid = move.quib, move.before, move.action.txid
    quib.refresh_from_db()
    log = quib.upkeep_log
    _set(quib, pet=quib.saved['pet'], status=Quib.STATUS_OUT)
    if before:
        kept = dict(before['kept'])
        if any(line[1] == 'paid' and line[6] != txid for line in log):
            kept[str(quib.garden_id)] = {'log': [line for line in log if line[1] != 'paid' or line[6] != txid], 'since': stopped_at}
        _set(
            quib, garden_id=before['garden'], origin_id=before['origin'], upkeep_kept=kept,
            upkeep_log=before['log'], paid_until=upkeep.paid_until(before['log']),
        )
        return
    known = (quib.saved['upkeep'] or {'log': []})['log']
    for line in quib.upkeep_log[len(known):]:
        if line[1] != 'paid':
            upkeep.remove_time(quib, line)


def _stop(keeper, at, even_leaving=False):
    try:
        return game.stop_quib(keeper, at=at, even_leaving=even_leaving)
    except game.GameError as exc:
        raise ChainError(str(exc)) from exc


def _taken_back(keeper):
    """The pet of a quib whose move failed after all, or None when it left in the meantime."""
    try:
        with transaction.atomic():
            return game.stop_quib(keeper, even_leaving=True)
    except game.GameError:
        logger.exception('The quib of keeper %s could not be taken back.', keeper.pk)
        return None


def _drop_offer(keeper):
    """A quib that nobody paid for makes room for the one that comes in. A draw that was made waits for the next time."""
    for quib in keeper.quibs.filter(status=Quib.STATUS_OFFERED):
        if quib.asset and quib.won_level is None:
            _set(quib, status=Quib.STATUS_NEXT)
            continue
        # Only attempts to pay that failed.
        quib.moves.all().delete()
        quib.delete()


# ---------- What all of these need ----------

def _look_at_fund(garden):
    """After a payment there may be more to promise, and with one more quib to pay for, the fund may last for less time."""
    try:
        interest.look_at_funds(garden)
    except ChainError as exc:
        logger.info('The fund of Quibloom game %s could not be read: %s', garden.pk, exc)


def _live_moves():
    return QuibMove.objects.exclude(action__status=ChainAction.STATUS_FAILED)


def _check_moves_done(keeper, quib=None):
    """One thing at a time, so that a move that fails after all can always be taken back."""
    is_moving = QuibMove.objects.filter(
        # The quib can also be on its way out of another game.
        Q(keeper=keeper) | Q(quib=quib) if quib else Q(keeper=keeper), action__status__in=ChainAction.OPEN_STATUSES,
    ).exclude(kind=QuibMove.KIND_BURN).exists()
    if is_moving:
        raise ChainError('Your quib is still on its way. Try again in about a minute.')
    if Upkeep.objects.filter(keeper=keeper, action__status__in=ChainAction.OPEN_STATUSES).exists():
        raise ChainError('Your last upkeep payment is still on its way. Try again in about a minute.')


def _moves_of(action):
    """The last one first, as they have to be taken back."""
    return QuibMove.objects.select_related('quib__garden', 'keeper__garden', 'action').filter(action=action).order_by('-id')


def _set(quib, **values):
    for name, value in values.items():
        setattr(quib, name, value)
    quib.save(update_fields=list(values))


def _in_turn(send):
    """Try again while others were just ahead of us with the owner token."""
    for left in reversed(range(TRIES)):
        try:
            return send()
        except ChainError as exc:
            if not left or 'ahead of you' not in str(exc):
                raise
