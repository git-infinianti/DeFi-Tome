"""Quibs as assets: each pet is one of a kind on the test network.

A player pays for the asset, and what it looks like is drawn as draw.py describes. While a
quib plays, its asset is at an address of its own, its vault, with a little EVR that the player
set aside for the day it leaves. When it leaves for good the asset is burned, together with the
proof of how that came. That EVR pays the network fee, and the rest of it goes back to the
player. Taking a quib out to a wallet and bringing one in are separate from both.

Every transaction is a QuibMove, saved before it is sent. settle() puts it into effect in the
game once the network has it, and the undo functions take it back when it never happened.
"""
import base64
import logging
import secrets
from decimal import Decimal

import httpx

from django.db import IntegrityError, transaction
from django.utils import timezone

from Media.asset_metadata import build_asset_metadata, store_asset_metadata
from Media.kubo_api import KuboAPIUploader, StorageUnavailable
from Practice.actions import perform, undo_for
from Practice.chain import (
    EVR,
    ISSUE_COSTS,
    MAX_INPUTS_PER_COIN,
    AtomicTransaction,
    Party,
    PracticeError,
    balance,
    call,
    new_vault,
    practice_network,
    spendable_outputs,
    to_amount,
    to_sats,
    user_addresses,
    user_party,
)
from Practice.issuer import holds, require_issuer, treasury_party
from Practice.models import ChainAction, PracticeIssuer
from Wallet.rpc import _resolve_burn_address

from . import art, coin, draw, game, proof, uptime
from .models import Keeper, Quib, QuibMove
from .rules import RARITIES

logger = logging.getLogger(__name__)

METADATA_VERSION = 1
WORD_LENGTH = 64
# EVR in the vault of a quib for the network fee of its burn. That took 0.013 to 0.017 when measured.
BURN_RESERVE = Decimal('0.04')
# A piece of EVR below this hardly pays for being spent. Anyone could send some to a vault.
CRUMB = Decimal('0.01')
# What a transaction that makes a quib gives, in bytes. The name of the main asset comes on top, twice.
MAKING_BYTES = 270
# How many draws are tried until one gives a look that is not taken.
MAX_TURNS = 1000
# Everyone who gets a quib at the same moment needs the same owner token, one after the other.
TRIES = 5


class NoReserve(PracticeError):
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

@practice_network()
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
            secret = draw.new_secret()
            return Quib.objects.create(garden=garden, keeper=keeper, secret=secret, commitment=draw.commitment(secret))
        if quib is None or quib.status != Quib.STATUS_OFFERED:
            raise PracticeError('You already look after a quib in this game.')
        return quib


@practice_network()
def cost(garden, user):
    """What a new quib costs in EVR at most. Nothing is sent.

    reserve is set aside for its leaving, and what that does not use comes back.
    """
    issue, reserve = to_amount(ISSUE_COSTS['unique'][1]), BURN_RESERVE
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
    # Besides those pieces it takes in the owner token.
    fee = coin.fee_for(MAKING_BYTES + 2 * len(require_issuer().root_name) + coin.INPUT_BYTES * (pieces + 1))
    total, wallet = issue + fee + reserve, to_amount(sum(output.sats for output in outputs))
    return {'issue': issue, 'fee': fee, 'reserve': reserve, 'total': total, 'wallet': wallet, 'enough': wallet >= total}


@practice_network()
def adopt(garden, user, word=''):
    """Pay for the offered quib, whose draw the player completes with a word. Returns the Quib."""
    issuer = require_issuer()
    quib = _fix_draw(offer(garden, user), issuer, word)
    _publish(quib)
    _give_vault(quib, issuer)
    player = user_party(user)

    def record(action):
        keeper = game.locked_keeper(garden, user)
        if not Quib.objects.filter(pk=quib.pk, status=Quib.STATUS_OFFERED).update(status=Quib.STATUS_MAKING):
            raise PracticeError('Your quib is already being made.')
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
    quib.refresh_from_db()
    return quib


@undo_for('quibloom_adopt')
def _undo_adopt(action):
    """The quib is on offer again, with the same draw."""
    move = _move_of(action)
    keeper = game.locked_keeper(move.quib.garden, action.user)
    move.quib.refresh_from_db()
    # It plays when the network had it at first, and lost it later.
    if move.quib.status == Quib.STATUS_MAKING or (move.quib.status == Quib.STATUS_PLAYING and _taken_back(keeper)):
        _set(move.quib, status=Quib.STATUS_OFFERED)


def _fix_draw(quib, issuer, word):
    """Set the word, the asset and the draw. Later attempts to pay find them as they are."""
    if quib.asset:
        return quib
    word = ' '.join(str(word or '').split())[:WORD_LENGTH] or secrets.token_hex(8)
    asset = _asset_name(quib, issuer)
    # Read before the transaction, which has to begin with the lock.
    garden, user = quib.garden, quib.keeper.user
    with transaction.atomic():
        game.locked_keeper(garden, user)
        quib.refresh_from_db()
        if quib.asset:
            return quib
        chances = draw.chances(garden.rules)
        for turn in range(MAX_TURNS):
            rarity, traits = draw.draw(quib.secret, word, asset, chances, turn)
            try:
                with transaction.atomic():
                    _set(quib, word=word, asset=asset, rarity=rarity, traits=traits, looks_key=draw.looks_key(traits))
                return quib
            except IntegrityError:
                continue  # Another quib looks like this already.
    raise PracticeError('No look was found that is not taken yet. Try again later.')


def _asset_name(quib, issuer):
    """The name begins like the commitment that the player saw, so it cannot be picked for a better draw."""
    for start in range(0, len(quib.commitment), 8):
        name = f'{issuer.root_name}#QUIB-{quib.commitment[start:start + 8].upper()}'
        if not Quib.objects.filter(asset=name).exists() and not call('getassetdata', name):
            return name
    raise PracticeError('No free name was found for your quib. Try again later.')


def _give_vault(quib, issuer):
    if quib.vault_id:
        return
    with transaction.atomic():
        # One at a time. Two players at once could get the same new address, and with it each other's EVR.
        PracticeIssuer.objects.filter(pk=issuer.pk).update(root_name=issuer.root_name)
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
    try:
        image = KuboAPIUploader().upload_bytes(
            art.picture(quib.traits, form), file_name=f'{quib.asset.replace("#", " ")}.png', cid_version=0,
            show_in_files=True,
        ).cid
        metadata = build_asset_metadata(quib.asset, {
            'name': title,
            'description': (
                f'{title}. {rarity} quib from {quib.garden.title}, a game about looking after a pet. There is only '
                'one like it. If it is neglected it leaves for good, and this asset is destroyed.'
            ),
            'type': 'Game pet',
            'keywords': f'quibloom, quib, pet, {rarity.lower()}',
            'image_url': f'ipfs://{image}',
            'icon': base64.b64encode(art.icon(quib.traits, form)).decode(),
        })
        metadata['quibloom'] = record
        cid = store_asset_metadata(metadata)
    except (OSError, StorageUnavailable, httpx.HTTPError, httpx.InvalidURL) as exc:
        raise PracticeError(
            'Your quib could not be drawn, because file storage (IPFS) is off. Nothing was paid. Try again later.'
        ) from exc
    _set(quib, image_cid=image, metadata_cid=cid)


def _record_of(quib):
    """All that is needed to repeat the draw. See draw.check_draw."""
    chances = draw.chances(quib.garden.rules)
    drawn = quib.rarity, quib.traits
    turn = next(
        (turn for turn in range(MAX_TURNS) if draw.draw(quib.secret, quib.word, quib.asset, chances, turn) == drawn), None,
    )
    if turn is None:
        # The lists of things to wear were changed after the draw. The player keeps what was drawn, so no new draw.
        logger.error('The draw of quib %s cannot be repeated any more.', quib.pk)
        raise PracticeError('Your quib was drawn by an older version of this site and cannot be made. Please tell the site admin.')
    return {
        'version': METADATA_VERSION, 'game': quib.garden.title,
        'rarity': quib.rarity, 'rarity_name': RARITIES[quib.rarity], 'traits': quib.traits,
        'catalogue_hash': art.catalogue_hash(), 'chances': chances,
        'draw': {'commitment': quib.commitment, 'secret': quib.secret, 'word': quib.word, 'turn': turn},
    }


# ---------- Putting moves into effect ----------

def settle(garden=None, user=None):
    """Put into the game what the network has accepted. Each move once, and safe to run at any time."""
    accepted = QuibMove.objects.filter(settled_at=None, action__status__in=_accepted()).select_related(
        'quib__garden', 'keeper__garden', 'keeper__user', 'action',
    )
    if garden is not None:
        accepted = accepted.filter(quib__garden=garden)
    if user is not None:
        accepted = accepted.filter(keeper__user=user)
    for move in accepted:
        # A burned quib is gone for good, so that is only said once it is certain.
        if move.kind != QuibMove.KIND_BURN or move.action.status == ChainAction.STATUS_CONFIRMED:
            try:
                _settle(move)
            except game.GameError:
                logger.exception('Quibloom move %s could not be put into effect.', move.pk)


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
            game.resume_quib(keeper, quib)
        elif move.kind == QuibMove.KIND_BURN:
            _set(quib, status=Quib.STATUS_BURNED)
        QuibMove.objects.filter(pk=move.pk).update(settled_at=timezone.now())


# ---------- Leaving for good ----------

def visit_absent(garden, limit=None):
    """Bring the pets of players who are away up to now, so that a pet that left is noticed. Longest unseen first."""
    keepers = Keeper.objects.filter(garden=garden).exclude(care_from={}).select_related('user').order_by('updated_at')
    for keeper in list(keepers[:limit]):
        game.visit(garden, keeper.user)


@practice_network()
def burn_departed(garden=None, limit=20):
    """Burn the assets of quibs that left for good. Returns how many were sent.

    Safe to run at any time and by several at once. What cannot be burned now waits, for example
    while the network asks for a higher fee than was set aside: nobody else pays for it.
    """
    waiting = Quib.objects.filter(status=Quib.STATUS_LEFT).exclude(
        pk__in=_live_moves().filter(kind=QuibMove.KIND_BURN).values('quib'),
    ).select_related('garden', 'vault', 'keeper__user', 'left_entry')
    if garden is not None:
        waiting = waiting.filter(garden=garden)
    sent = 0
    # In any order, so that those that have to wait do not keep the others waiting too.
    for quib in waiting.order_by('?')[:limit]:
        try:
            _burn(quib)
            sent += 1
        except (PracticeError, StorageUnavailable) as exc:
            logger.warning('Quib %s left and could not be burned yet: %s', quib.asset, exc)
    return sent


def _burn(quib):
    document = proof.leaving_proof(quib)
    ok, findings = proof.check_leaving(document)
    if not ok:
        raise PracticeError(f'the record does not show that it left: {findings}')
    garden, user = quib.garden, quib.keeper.user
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
            raise PracticeError('This quib was already burned.')
        _set(quib, burn_proof=document, burn_proof_cid=cid)
        QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_BURN, keeper=keeper, action=action)
    # When this never happens, only the move fails and the quib is still waiting: there is nothing to undo.
    perform(user, 'quibloom_burn', f'{quib.asset} left {garden.title} and was destroyed', build, record=record)


# ---------- Out to a wallet and back ----------

@practice_network()
def take_out(garden, user):
    """Send the asset of a player's quib to their wallet, with what was set aside for its leaving.

    That pays the network fee. Time stands still for the quib from now on. Returns the Quib.
    """
    coin._require_ready(garden)
    game.visit(garden, user)
    quib = game.current_quib(game.keeper_for(garden, user))
    if quib is None or quib.status != Quib.STATUS_PLAYING:
        raise PracticeError('You have no quib in this game that can be taken out.')
    player = user_party(user)

    def record(action):
        keeper = game.locked_keeper(garden, user)
        _check_moves_done(keeper)
        if game.current_quib(keeper) != quib:
            raise PracticeError('This quib is not in the game any more.')
        _set(quib, pet=_stop(keeper), status=Quib.STATUS_OUT)
        QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_TAKE_OUT, keeper=keeper, action=action)

    def send(build, vault):
        build.move(vault, player.change, quib.asset, 1)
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


@undo_for('quibloom_take_out')
def _undo_take_out(action):
    move = _move_of(action)
    keeper = game.locked_keeper(move.quib.garden, action.user)
    move.quib.refresh_from_db()
    if move.quib.status == Quib.STATUS_OUT:
        game.resume_quib(keeper, move.quib)


@practice_network()
def movable(garden, user):
    """The quibs of this game in someone's wallet, whoever took them out."""
    names = {
        name for address in user_addresses(user)
        for name in call('listassetbalancesbyaddress', address) or {} if '#QUIB-' in name
    }
    return list(Quib.objects.filter(garden=garden, status=Quib.STATUS_OUT, asset__in=names))


@practice_network()
def bring_in(garden, user, asset):
    """Send a quib from a wallet back into its game, where it lives on with this player. Returns the Quib.

    The player pays the network fee, and sets EVR aside for the day it leaves, as for a new quib.
    """
    coin.require_open(garden)
    game.visit(garden, user)
    quib = Quib.objects.filter(garden=garden, asset=str(asset), status=Quib.STATUS_OUT).first()
    if quib is None:
        raise PracticeError('That is not a quib that can come into this game.')
    if not holds(user_addresses(user), quib.asset):
        raise PracticeError('This quib is not in your wallet. Only the person who holds it can bring it in.')
    player = user_party(user)

    build = AtomicTransaction(player)
    build.move(player, quib.vault.address, quib.asset, 1)
    build.move(player, quib.vault.address, EVR, BURN_RESERVE)

    def record(action):
        keeper = game.locked_keeper(garden, user)
        _check_moves_done(keeper)
        if not game.needs_quib(keeper):
            raise PracticeError('You already look after a quib in this game. You can only have one at a time.')
        if not Quib.objects.filter(pk=quib.pk, status=Quib.STATUS_OUT).exists():
            raise PracticeError('This quib was already brought in.')
        _drop_offer(keeper)
        QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_BRING_IN, keeper=keeper, action=action)
    perform(user, 'quibloom_bring_in', f'Brought {quib.asset} into {garden.title}', build, record=record)
    settle(garden, user)
    quib.refresh_from_db()
    return quib


@undo_for('quibloom_bring_in')
def _undo_bring_in(action):
    move = _move_of(action)
    keeper = game.locked_keeper(move.quib.garden, action.user)
    move.quib.refresh_from_db()
    # Before it was settled, it never came in.
    if move.quib.status == Quib.STATUS_PLAYING:
        pet = _taken_back(keeper)
        if pet:
            _set(move.quib, pet=pet, status=Quib.STATUS_OUT)


def _stop(keeper):
    try:
        return game.stop_quib(keeper)
    except game.GameError as exc:
        raise PracticeError(str(exc)) from exc


def _taken_back(keeper):
    """The pet of a quib whose move failed after all, or None when it left in the meantime."""
    try:
        with transaction.atomic():
            return game.stop_quib(keeper)
    except game.GameError:
        logger.exception('The quib of keeper %s could not be taken back.', keeper.pk)
        return None


def _drop_offer(keeper):
    """A quib that nobody paid for makes room for the one that comes in."""
    for quib in keeper.quibs.filter(status=Quib.STATUS_OFFERED):
        # Only attempts to pay that failed.
        quib.moves.all().delete()
        quib.delete()


# ---------- What all of these need ----------

def _live_moves():
    return QuibMove.objects.exclude(action__status=ChainAction.STATUS_FAILED)


def _check_moves_done(keeper):
    """One thing at a time, so that a move that fails after all can always be taken back."""
    is_moving = QuibMove.objects.filter(
        keeper=keeper, action__status__in=ChainAction.OPEN_STATUSES,
    ).exclude(kind=QuibMove.KIND_BURN).exists()
    if is_moving:
        raise PracticeError('Your quib is still on its way. Try again in about a minute.')


def _move_of(action):
    return QuibMove.objects.select_related('quib__garden').get(action=action)


def _set(quib, **values):
    for name, value in values.items():
        setattr(quib, name, value)
    quib.save(update_fields=list(values))


def _in_turn(send):
    """Try again while others were just ahead of us with the owner token."""
    for left in reversed(range(TRIES)):
        try:
            return send()
        except PracticeError as exc:
            if not left or 'ahead of you' not in str(exc):
                raise
