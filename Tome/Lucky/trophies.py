"""Rare results as assets: each trophy can be made into one asset that exists once on the Evrmore network.

Its player pays for that, and gets it in their wallet at once. It carries all that is needed to play the round again,
so whoever buys it later can check that it is real. It changes no odds and is good for nothing but being nice to have.
"""
import base64
import hashlib

import httpx

from django.db import IntegrityError, transaction

from Chain import asset_guide
from Media.asset_metadata import build_asset_metadata, store_asset_metadata
from Media.kubo_api import KuboAPIUploader, StorageUnavailable
from Chain.actions import perform, undo_for
from Chain.chain import (
    EVR, ISSUE_COSTS, MAX_INPUTS_PER_COIN, AtomicTransaction, ChainError, call, spendable_outputs, to_amount, user_addresses, user_party,
)
from Chain.issuer import require_issuer, treasury_party
from Chain.models import ChainAction
from Quibloom import coin as quibloom
from Quibloom.quibs import MAKING_BYTES, _in_turn

from . import play, proof, trophy_art
from .games import BY_SLUG, fingerprint
from .games.fair import Draw, commitment
from .models import Book, Trophy
from .network import on_its_network
from .proof import coins, plain

VERSION = 1
MAKING_COST = to_amount(ISSUE_COSTS['unique'][1])
# What each level is called: after its frame, because that is all that it decides.
LEVELS = ('Bronze', 'Silver', 'Gold', 'Jewelled')


# ---------- Finding them ----------

def settle():
    """Trophies whose asset is in a block are made. Safe to run at any time."""
    Trophy.objects.filter(
        status=Trophy.STATUS_MAKING, action__status=ChainAction.STATUS_CONFIRMED,
    ).update(status=Trophy.STATUS_MADE)


def played_again(trophy):
    """The result of the round that won it."""
    return play.result_of(trophy.round)


def facts(trophy):
    return trophy_art.facts_of(trophy.round, played_again(trophy), trophy.level)


# ---------- What it costs ----------

@on_its_network
def cost(house, user):
    """What making a trophy costs in EVR at most. Nothing is sent."""
    outputs = spendable_outputs(user_addresses(user), EVR)
    # Pays with the largest pieces first, as the transaction will. One more where the player still has to add some.
    pieces, covered = 0, 0
    for output in outputs[:MAX_INPUTS_PER_COIN]:
        if covered > MAKING_COST + 1:
            break
        pieces, covered = pieces + 1, covered + to_amount(output.sats)
    pieces += covered <= MAKING_COST + 1
    # Besides those pieces it takes in the owner token.
    fee = quibloom.fee_for(MAKING_BYTES + 2 * len(require_issuer().root_name) + quibloom.INPUT_BYTES * (pieces + 1))
    total, wallet = MAKING_COST + fee, to_amount(sum(output.sats for output in outputs))
    return {'issue': MAKING_COST, 'fee': fee, 'total': total, 'wallet': wallet, 'enough': wallet >= total, 'missing': max(total - wallet, 0)}


def why_not_now(trophy):
    """What keeps a trophy from being made right now, or ''."""
    if not trophy.round.book.revealed_at and trophy.seat.rounds.filter(is_done=False).exists():
        return 'Finish your open round first. The trophy carries the secret of its rounds, and that can\'t be shown while you are playing.'
    return ''


# ---------- Making one ----------

@on_its_network
def mint(house, trophy, user):
    """Make a trophy into an asset, paid by the player who won it. Returns the Trophy."""
    if trophy.seat.user_id != user.pk:
        raise ChainError('Only the player who won this trophy can have it made.')
    if trophy.status != Trophy.STATUS_WON:
        raise ChainError('This trophy was made already.')
    issuer = require_issuer()
    _reveal(house, trophy)
    record = record_of(trophy)
    is_right, _findings = check_win(record, None)
    if not is_right:
        raise ChainError('This round doesn\'t come out the same when it is played again, so nothing was sent. Please tell the site admin.')
    _name(trophy, issuer)
    _publish(trophy, record)
    player = user_party(user)

    def save(action):
        # Whoever changes the row first is the one who pays.
        if not Trophy.objects.filter(pk=trophy.pk, status=Trophy.STATUS_WON).update(status=Trophy.STATUS_MAKING, action=action):
            raise ChainError('This trophy is already being made.')

    def send():
        build = AtomicTransaction(player)
        build.issue_asset('unique', trophy.asset, player.change, metadata_cid=trophy.metadata_cid, owner=treasury_party(issuer))
        return perform(user, 'lucky_trophy', f'Made a trophy: {trophy.title}', build, record=save)
    _in_turn(send)
    trophy.refresh_from_db()
    return trophy


@undo_for('lucky_trophy')
def _undo_mint(action):
    """It can be made again, with the same name and picture."""
    Trophy.objects.filter(action=action).update(status=Trophy.STATUS_WON, action=None)


def _reveal(house, trophy):
    """The secret goes into the asset, so its book has to be over."""
    try:
        with transaction.atomic():
            play.lock(house)
            if Book.objects.filter(pk=trophy.round.book_id, revealed_at=None).exists():
                play.end_book(play.fresh(trophy.seat))
    except play.LuckyError as exc:
        raise ChainError(why_not_now(trophy) or str(exc)) from exc
    trophy.round.book.refresh_from_db()


def _names(record):
    """The ends that the name of its asset can have. They follow from the round, so nobody picks a pretty one."""
    digest = hashlib.sha256(f'{record["commitment"]}:{record["number"]}'.encode()).hexdigest().upper()
    return [f'#WIN-{digest[at:at + 8]}' for at in range(0, len(digest), 8)]


def _name(trophy, issuer):
    if trophy.asset:
        return
    for end in _names({'commitment': trophy.round.book.commitment, 'number': trophy.round.number}):
        name = f'{issuer.root_name}{end}'
        if Trophy.objects.filter(asset=name).exclude(pk=trophy.pk).exists() or call('getassetdata', name):
            continue
        try:
            with transaction.atomic():
                Trophy.objects.filter(pk=trophy.pk, asset=None).update(asset=name)
        except IntegrityError:
            continue
        # Two clicks at once give the same name.
        trophy.refresh_from_db(fields=['asset'])
        return
    raise ChainError('No free name was found for this trophy. Try again later.')


def _publish(trophy, record):
    """Store the picture and the description."""
    if trophy.metadata_cid:
        return
    shown, level = facts(trophy), LEVELS[trophy.level]
    game = BY_SLUG[trophy.round.game].name
    try:
        image = KuboAPIUploader().upload_bytes(
            trophy_art.picture(shown), file_name=f'{trophy.asset.replace("#", " ")}.png', cid_version=0, show_in_files=True,
        ).cid
        metadata = build_asset_metadata(trophy.asset, {
            'name': trophy.title,
            'description': (
                f'{trophy.title}. A {level.lower()} trophy from {trophy.house.title}, for a round of {game} that really was played. '
                'There is only one. It holds all that is needed to play the round again and check it. It is a keepsake: it changes no '
                'odds and gives no right to anything.'
            ),
            'type': 'Game trophy',
            'keywords': f'casino, trophy, {level.lower()}, {game.lower()}',
            'image_url': f'ipfs://{image}',
            'icon': base64.b64encode(trophy_art.icon(shown)).decode(),
        })
        cid = store_asset_metadata(asset_guide.finish(
            {**metadata, 'casino_win': record}, 'unique',
            'A trophy of the night district of Quib Frontier, for one round that was won. It is a keepsake and changes no odds.',
            game=asset_guide.FRONTIER, proof='"casino_win" holds all that is needed to play the round again and check it.',
        ))
    except ValueError as exc:
        raise ChainError(str(exc)) from exc
    except (OSError, StorageUnavailable, httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ChainError(
            'Your trophy could not be drawn, because file storage (IPFS) is off. Nothing was paid. Try again later.'
        ) from exc
    Trophy.objects.filter(pk=trophy.pk).update(image_cid=image, metadata_cid=cid)
    trophy.image_cid, trophy.metadata_cid = image, cid


# ---------- Checking one ----------

def record_of(trophy):
    """All that is needed to play the round again. Amounts of the round are in hundred-millionths of a coin."""
    house, round = trophy.house, trophy.round
    return {
        'version': VERSION, 'casino': house.title, 'network': house.network_mode, 'coin': house.coin,
        'commitment': round.book.commitment, 'secret': round.book.secret, 'word': round.book.word, 'number': round.number,
        'game': round.game, 'bet': round.bet_sats, 'moves': round.moves, 'staked': round.staked_sats, 'paid': round.paid_sats,
        'paid_coin': round.paid_coin, 'rate': round.rate,
        'level': trophy.level, 'title': trophy.title, 'rules_hash': house.rules_hash, 'games': fingerprint(),
    }


def check_win(record, asset=None):
    """Whether a record tells of a round that really came out like that, and [(what, details, whether it is right)].

    asset: the name of the asset that carries it, or None before it has one. Both answers are None where this version of the
    site can't tell, because the rules of the games changed since: that says nothing against the trophy.
    """
    try:
        findings = list(_findings(record, asset))
    except (KeyError, TypeError, ValueError, ArithmeticError, IndexError, AttributeError):
        findings = [('Format', 'This is not a record of a win that can be read.', False)]
    answers = [ok for _label, _detail, ok in findings]
    return False if False in answers else None if None in answers else True, findings


def _findings(record, asset):
    is_kept = commitment(record['secret']) == record['commitment']
    yield (
        'Secret', 'It is the one whose fingerprint was shown before the first bet.' if is_kept
        else 'It is not the one whose fingerprint was shown before the first bet.', is_kept,
    )
    if asset is not None:
        is_its_own = f'#{asset.partition("#")[2]}' in _names(record)
        yield (
            'Name', 'The name of the asset belongs to this round and no other.' if is_its_own
            else 'The name of the asset belongs to another round.', is_its_own,
        )
    if record['version'] != VERSION or record['games'] != fingerprint():
        yield 'Round', 'The rules of the games changed since, so this version of the site can\'t play it again.', None
        return
    word, number, moves = record['word'], record['number'], record['moves']
    is_right = proof.is_round_right(
        record['secret'], word, number, record['game'], record['bet'], moves, record['staked'], record['paid'], record['rate'],
    )
    yield (
        'Round', f'Played again, it pays {plain(coins(record["paid"]))} for {plain(coins(record["staked"]))} again.' if is_right
        else 'Played again, it comes out differently.', is_right,
    )
    if is_right:
        won = BY_SLUG[record['game']].play(Draw(record['secret'], word, number), moves).trophy
        is_rare = won is not None and (won[0], won[1][:120]) == (record['level'], record['title'])
        yield 'Trophy', 'This result is worth just this trophy.' if is_rare else 'This result is not worth this trophy.', is_rare


@on_its_network
def check_asset(house, trophy):
    """The same check, made from what is public about the asset, as anybody else could. None when that can't be read now."""
    data = call('getassetdata', trophy.asset)
    if not data:
        return None
    cid = data.get('ipfs_hash') or ''
    if cid != trophy.metadata_cid:
        return False, [('Asset', 'The asset on the network carries something else than this trophy.', False)]
    try:
        record = KuboAPIUploader(timeout=3).download_json(cid).get('casino_win')
    except (OSError, ValueError, AttributeError, StorageUnavailable, httpx.HTTPError, httpx.InvalidURL):
        return None
    is_right, findings = check_win(record, trophy.asset)
    return is_right, [('Asset', 'It exists once on the network, and carries the record that is checked here.', True), *findings]
