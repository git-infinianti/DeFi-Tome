"""Runes between a town and a wallet, where they can be sold on the market of the site and of every other copy.

Only a rune that was never used can leave. It then becomes an asset of its own that says what it does, and that stays true: when somebody
brings it into the town, the asset is destroyed. So the town never keeps an asset, and nothing about a rune is on the network twice.
The player pays the 5 EVR that Evrmore asks for a new asset, and the network fee.

Where Evrmore 2.0 is active, the asset pays its maker: each time it is sent, RUNE_TOLL EVR goes to the owner of the artisan quib
that made it, from whoever sends it (a toll). That is set when the asset is made and nobody can change it later, also when the
artisan gets another owner. Bringing it into a town is a send too, so it pays once more then.

Every way is a RunePassage, saved before it is sent, and a deed 'rune_moves' (deeds.py). What is worn or repaired stays in town, where
players sell it on the notice board.
"""
import base64
import secrets
from decimal import ROUND_UP, Decimal

import httpx

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from Lucky.pixels import blank, paste, read, rgba, write
from Chain import asset_guide
from Media.asset_metadata import build_asset_metadata, store_asset_metadata
from Media.kubo_api import KuboAPIUploader, StorageUnavailable
from Chain.actions import perform, undo_for
from Chain.chain import EVR, ISSUE_COSTS, AtomicTransaction, ChainError, to_amount, user_party
from Lucky.guests import guest_of
from Wallet.rpc import tolls_work
from Chain.issuer import holds, require_issuer, treasury_party
from Chain.models import ChainAction
from Quibloom import coin as quibloom, quibs
from Quibloom.network import evr_name
from Wallet.rpc import _resolve_burn_address

from . import deeds, play, runes, wharf
from .clock import HOUR
from .models import Craft, Resident, Rune, RunePassage
from .network import on_its_network
from .open import require_open, require_ready
from .turn import TownError, take_turn

METADATA_VERSION = 1
# What a rune pays the owner of its artisan each time it is sent, in EVR. A small part of what runes sell for.
RUNE_TOLL = Decimal('0.05')
PICTURES = settings.BASE_DIR / 'static' / 'images' / 'frontier'
BACKGROUND = '241b3f'
MAKING_BYTES, BURNING_BYTES = 420, 260


@on_its_network
def cost(land):
    """What it takes in EVR at most to move a rune out, and what it takes to bring one."""
    issue = to_amount(ISSUE_COSTS['unique'][1])
    out = quibloom.fee_for(MAKING_BYTES + quibloom.INPUT_BYTES * 4).quantize(Decimal('0.0001'), ROUND_UP)
    return {'issue': issue, 'total': issue + out, 'bring': quibloom.fee_for(BURNING_BYTES + quibloom.INPUT_BYTES * 2).quantize(Decimal('0.0001'), ROUND_UP)}


# ---------- To a wallet ----------

def why_not_out(rune):
    """Why a rune can't leave town, or ''."""
    if rune.status != Rune.HERE:
        return f'This rune is busy: {rune.get_status_display().lower()}.'
    if rune.on_id:
        return 'One of your quibs uses this rune. Take it off first.'
    if not runes.is_new(rune):
        return 'Only a rune that was never used can go to a wallet. Sell this one on the notice board in town.'
    return ''


@on_its_network
def take_out(land, user, number):
    """Make a rune an asset in the wallet of its player. number: the rune. Returns the RunePassage."""
    require_ready(land)
    settler = wharf._settler(land, user)
    number = int(number) if isinstance(number, int) or str(number).isdecimal() and len(str(number)) < 18 else 0
    rune = settler.runes.filter(pk=number, status__in=(Rune.HERE, Rune.IN_REPAIR, Rune.LEAVING)).select_related('maker').first()
    if rune is None:
        raise ChainError('That rune is not in your bag.')
    if problem := why_not_out(rune):
        raise ChainError(problem)
    issuer, payer, price = require_issuer(), wharf._payer(user), cost(land)
    if (held := quibloom._spendable(wharf.user_addresses(user), EVR)) < price['total']:
        evr = evr_name(land.network_mode)
        raise ChainError(f'You need about {price["total"]:f} {evr} for this: {price["issue"]:f} for the new asset, and the network fee. You have {held:f}.')
    to_address = wharf._to_address(user)
    asset = _free_name(issuer)
    earner = earner_of(rune) if tolls_work() else ''
    cid = _publish(land, rune, asset, earner)

    def record(action):
        data = {'rune': rune.pk, 'was': Rune.HERE, 'is': Rune.LEAVING, 'asset': asset, 'cid': cid}
        with take_turn(land, settler, deed=('rune_moves', data)) as turn:
            _rune_moves(turn, data)
            RunePassage.objects.create(rune=rune, settler=settler, kind=RunePassage.OUT, asset=asset, action=action)

    def send():
        build = AtomicTransaction(payer)
        build.issue_asset('unique', asset, to_address, metadata_cid=cid, owner=treasury_party(issuer),
                          **({'toll': RUNE_TOLL, 'toll_address': earner} if earner else {}))
        return perform(user, 'frontier_rune_out', f'Moved a rune from {land.title} to the wallet as {asset}', build, record=record)
    action = quibs._in_turn(send)
    return RunePassage.objects.select_related('action', 'rune').get(action=action)


@undo_for('frontier_rune_out')
def _undo_out(action):
    """It is still in town."""
    for passage in RunePassage.objects.filter(action=action).select_related('rune__land', 'settler'):
        _move(passage, Rune.LEAVING, Rune.HERE)


def _free_name(issuer):
    for _attempt in range(8):
        name = f'{issuer.root_name}#RUNE-{secrets.token_hex(4).upper()}'
        if not Rune.objects.filter(asset=name).exists() and not wharf.call('getassetdata', name):
            return name
    raise ChainError('No free name was found for your rune. Try again later.')


def earner_of(rune):
    """Where the toll of a rune goes: the address of whoever has the artisan quib that made it in this town now, or '' when there is none."""
    stay = Resident.objects.filter(land=rune.land, quib=rune.maker).select_related('settler__user').order_by('-pk').first()
    user = stay.settler.user if stay else rune.maker.keeper.user
    guest = guest_of(user)
    if guest:
        return guest.address
    try:
        return user_party(user).change
    except ChainError:  # no wallet
        return ''


def _publish(land, rune, asset, earner=''):
    """Store the picture and the description. Returns the CID of the description."""
    name, does = runes.name_of(rune), ' '.join(runes.kind_text(kind, rune.level) for kind in (rune.kind, rune.second) if kind)
    hours, rarity = rune.full // HOUR, runes.RARITIES[rune.level]
    try:
        small = read((PICTURES / f'rune_{rune.kind}_{rune.level}.png').read_bytes())[::4]
        small = [row[::4] for row in small]
        picture = blank(36, 36, rgba(BACKGROUND))
        paste(picture, small, 2, 2)
        image = KuboAPIUploader().upload_bytes(
            write(picture, 14), file_name=f'{asset.replace("#", " ")}.png', cid_version=0, show_in_files=True).cid
        metadata = build_asset_metadata(asset, {
            'name': name,
            'description': (
                f'{name} from {land.title}, a town in the game Quib Frontier. For the quib that uses it: {does} It lasts for {hours} hours of work '
                'and was never used. Whoever brings it into the town can use it there, and this asset is destroyed then.'
                + (f' Each time it is sent, {RUNE_TOLL:f} EVR goes to the owner of the artisan that made it.' if earner else '')
            ),
            'type': 'Game item', 'keywords': f'quib frontier, rune, {rune.kind}, {rarity.lower()}', 'image_url': f'ipfs://{image}',
            'icon': base64.b64encode(write(small)).decode(),
        })
        metadata['quib_frontier'] = _record_of(land, rune)
        metadata = asset_guide.finish(metadata, 'unique', (
            'A rune of Quib Frontier, made by an artisan quib. It boosts one job and wears out with use; brought into a town, it '
            'is used there and this asset is destroyed.'
        ), game=asset_guide.FRONTIER, proof='"quib_frontier" holds the rune as the record of its town has it, which the guards of the town repeat.')
        return store_asset_metadata(metadata)
    except (OSError, StorageUnavailable, httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ChainError(
            'The details of your rune could not be saved, because file storage (IPFS) is off. Nothing was paid. Try again later.') from exc


def _record_of(land, rune):
    """What the game says about it, and how to draw it again when an artisan made it (runes.outcome)."""
    found = {
        'version': METADATA_VERSION, 'town': land.title, 'rune': rune.pk, 'kinds': [kind for kind in (rune.kind, rune.second) if kind],
        'rarity': rune.level, 'percent': runes.LEVELS[rune.level].boost, 'hours': rune.full // HOUR, 'artisan': rune.maker.asset,
    }
    craft = Craft.objects.filter(rune=rune).first()
    if craft:
        found['draw'] = {'block': craft.draw_height, 'secret': craft.secret, 'word': craft.word, 'facts': craft.facts, 'chances': craft.odds}
    return found


# ---------- Into town ----------

@on_its_network
def wallet_runes(land, user):
    """The runes of this town that somebody has in their wallet."""
    names = {name for address in wharf.user_addresses(user) for name in wharf.call('listassetbalancesbyaddress', address) or {} if '#RUNE-' in name}
    return list(Rune.objects.filter(land=land, status=Rune.OUT, asset__in=names))


@on_its_network
def bring_in(land, user, asset):
    """Give up the asset of a rune for the rune itself. It can be used once that is in a block. Returns the RunePassage."""
    require_open(land)
    asset = str(asset or '')
    rune = Rune.objects.filter(land=land, status=Rune.OUT, asset=asset).first() if asset else None
    if rune is None:
        raise ChainError('That is not a rune of this town.')
    if not holds(wharf.user_addresses(user), asset):
        raise ChainError('This rune is not in your wallet. Only the person who holds it can bring it.')
    payer, settler = wharf._payer(user), play.settler_of(land, user)
    build = AtomicTransaction(payer)
    build.move(payer, _resolve_burn_address('global_burn_address'), asset, 1)

    def record(action):
        data = {'rune': rune.pk, 'was': Rune.OUT, 'is': Rune.COMING, 'asset': asset}
        with take_turn(land, settler, deed=('rune_moves', data)) as turn:
            _rune_moves(turn, data)
            RunePassage.objects.create(rune=rune, settler=settler, kind=RunePassage.IN, asset=asset, action=action)
    action = perform(user, 'frontier_rune_in', f'Moved the rune {asset} into {land.title}', build, record=record)
    return RunePassage.objects.select_related('action', 'rune').get(action=action)


@undo_for('frontier_rune_in')
def _undo_in(action):
    """It is still in the wallet."""
    for passage in RunePassage.objects.filter(action=action).select_related('rune__land', 'settler'):
        _move(passage, Rune.COMING, Rune.OUT)


# ---------- What is written down ----------

STEPS = {
    (Rune.HERE, Rune.LEAVING): '', (Rune.LEAVING, Rune.HERE): '', (Rune.LEAVING, Rune.OUT): 'rune_left', (Rune.OUT, Rune.COMING): '',
    (Rune.COMING, Rune.OUT): '', (Rune.COMING, Rune.HERE): 'rune_came',
}


@deeds.deed('rune_moves')
def _rune_moves(turn, data):
    """From one status to the next. Whether its asset was really made or destroyed is on the network."""
    was, now = data['was'], data['is']
    note, rune = STEPS[was, now], Rune.objects.filter(land=turn.land, pk=data['rune'], status=was).first()
    if was in (Rune.HERE, Rune.OUT) and rune is None:
        raise ChainError('This rune was moved somewhere else in the meantime. Look again.')
    if rune is None:
        return  # settled or taken back already
    if was == Rune.HERE:
        if rune.settler_id != turn.settler.pk:
            raise ChainError('That rune is not yours any more.')
        if problem := why_not_out(rune):
            raise ChainError(problem)
        rune.asset, rune.metadata_cid = data['asset'], data['cid']
    elif rune.asset != data['asset']:
        raise ChainError('That is another rune.')
    if was == Rune.OUT:
        try:
            runes.check_bag(turn.settler)
        except TownError as exc:
            raise ChainError(str(exc)) from exc
        rune.settler = turn.settler
    if now == Rune.OUT:
        rune.settler = None
    if now == Rune.HERE:
        rune.asset = rune.metadata_cid = ''
    rune.status = now
    rune.save()
    if note:
        turn.note(note, rune=rune.pk)


def _move(passage, was, now, **more):
    data = {'rune': passage.rune_id, 'was': was, 'is': now, 'asset': passage.asset, **more}
    with take_turn(passage.rune.land, passage.settler, deed=('rune_moves', data)) as turn:
        if not more or RunePassage.objects.filter(pk=passage.pk, settled_at=None).update(settled_at=timezone.now()):
            _rune_moves(turn, data)


def settle(land=None, user=None):
    """Put into effect what is in a block. wharf.settle() calls this."""
    found = RunePassage.objects.filter(settled_at=None, action__status=ChainAction.STATUS_CONFIRMED)
    found = found if land is None else found.filter(rune__land=land)
    found = found if user is None else found.filter(settler__user=user)
    for passage in found.select_related('rune__land', 'settler', 'action').order_by('id'):
        steps = (Rune.COMING, Rune.HERE) if passage.kind == RunePassage.IN else (Rune.LEAVING, Rune.OUT)
        _move(passage, *steps, txid=passage.action.txid)


def on_the_way(land, settler):
    is_open = Q(action__status__in=ChainAction.OPEN_STATUSES) | Q(action__status=ChainAction.STATUS_CONFIRMED, settled_at=None)
    return RunePassage.objects.filter(is_open, rune__land=land, settler=settler).select_related('action', 'rune')
