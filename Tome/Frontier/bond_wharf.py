"""Town bonds between a town and a wallet, where they can be held, given away and sold on the market of the site and of every other copy.

A bond in a wallet is a unique asset, ROOT#BOND-XXXXXXXX under the main asset of the site, like a rune. Its metadata (the Evrmore
metadata specification) holds the terms of the bond and where in the public record of the town they come from, so anybody can
check them with the guards of the town. What falls due while it is in a wallet waits for it in town, in 'townbond:ID'. Whoever
brings it in gets that and the bond, and the asset is destroyed. So the town never keeps an asset, and nothing about a bond is on
the network twice. The player pays the 5 EVR that Evrmore asks for a new asset, and the network fee.

Every way is a BondPassage, saved before it is sent, and a deed 'bond_moves' (deeds.py).
"""
import secrets
from decimal import ROUND_UP, Decimal

import httpx

from django.db.models import Q
from django.utils import timezone

from Chain import asset_guide
from Chain.actions import perform, undo_for
from Chain.chain import EVR, ISSUE_COSTS, AtomicTransaction, ChainError, to_amount
from Chain.issuer import holds, require_issuer, treasury_party
from Chain.models import ChainAction
from Media.asset_metadata import build_asset_metadata, store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Quibloom import coin as quibloom, quibs
from Quibloom.network import evr_name
from Wallet.rpc import _resolve_burn_address

from . import bonds, deeds, play, wharf
from .models import COIN, BondPassage, RateNote, TownBond
from .network import on_its_network
from .open import require_open, require_ready
from .turn import plain, take_turn

METADATA_VERSION = 1
MAKING_BYTES, BURNING_BYTES = 420, 260


@on_its_network
def cost(land):
    """What it takes in EVR at most to move a bond out, and to bring one in."""
    issue = to_amount(ISSUE_COSTS['unique'][1])
    out = quibloom.fee_for(MAKING_BYTES + quibloom.INPUT_BYTES * 4).quantize(Decimal('0.0001'), ROUND_UP)
    return {'issue': issue, 'total': issue + out, 'bring': quibloom.fee_for(BURNING_BYTES + quibloom.INPUT_BYTES * 2).quantize(Decimal('0.0001'), ROUND_UP)}


# ---------- To a wallet ----------

def why_not_out(bond):
    """Why a bond can't leave town, or ''."""
    if bond.status != TownBond.HERE:
        return 'This bond is on its way already.'
    if bond.owed:
        return 'The town is behind with this bond. It can leave once that is paid.'
    if bond.due_count >= bond.weeks:
        return 'This bond is paid back.'
    if bonds.on_board(bond):
        return 'This bond is on the notice board. Take it down first.'
    return ''


@on_its_network
def take_out(land, user, number):
    """Make a bond a unique asset in the wallet of its holder. number: the bond. Returns the BondPassage."""
    require_ready(land)
    settler = wharf._settler(land, user)
    number = int(number) if isinstance(number, int) or str(number).isdecimal() and len(str(number)) < 18 else 0
    bond = TownBond.objects.filter(land=land, pk=number, holder=settler).first()
    if bond is None:
        raise ChainError('You don\'t hold that bond.')
    if problem := why_not_out(bond):
        raise ChainError(problem)
    issuer, payer, price = require_issuer(), wharf._payer(user), cost(land)
    if (held := quibloom._spendable(wharf.user_addresses(user), EVR)) < price['total']:
        evr = evr_name(land.network_mode)
        raise ChainError(f'You need about {price["total"]:f} {evr} for this: {price["issue"]:f} for the new asset, and the network fee. You have {held:f}.')
    to_address = wharf._to_address(user)
    asset = _free_name(issuer)
    cid = _publish(land, bond, asset)

    def record(action):
        data = {'bond': bond.pk, 'was': TownBond.HERE, 'is': TownBond.LEAVING, 'asset': asset, 'cid': cid}
        with take_turn(land, settler, deed=('bond_moves', data)) as turn:
            _bond_moves(turn, data)
            BondPassage.objects.create(bond=bond, settler=settler, kind=BondPassage.OUT, asset=asset, action=action)

    def send():
        build = AtomicTransaction(payer)
        build.issue_asset('unique', asset, to_address, metadata_cid=cid, owner=treasury_party(issuer))
        return perform(user, 'frontier_bond_out', f'Moved a bond of {land.title} to the wallet as {asset}', build, record=record)
    action = quibs._in_turn(send)
    return BondPassage.objects.select_related('action', 'bond').get(action=action)


@undo_for('frontier_bond_out')
def _undo_out(action):
    """It is still in town."""
    for passage in BondPassage.objects.filter(action=action).select_related('bond__land', 'settler'):
        _move(passage, TownBond.LEAVING, TownBond.HERE)


def _free_name(issuer):
    for _attempt in range(8):
        name = f'{issuer.root_name}#BOND-{secrets.token_hex(4).upper()}'
        if not TownBond.objects.filter(asset=name).exists() and not wharf.call('getassetdata', name):
            return name
    raise ChainError('No free name was found for your bond. Try again later.')


def record_of(land, bond):
    """The terms as the record of the town has them, and where in that record: the deed that the record had reached when the asset
    was made. Whoever replays the record up to there finds the bond with these terms."""
    last = deeds.last_of(land)
    note = RateNote.objects.filter(land=land).first()
    return {
        'version': METADATA_VERSION, 'town': land.title, 'pot': land.pot.address, 'bond': bond.pk, 'coin': land.wares[COIN].asset,
        'face': plain(bond.face), 'coupon': plain(bond.coupon), 'rate_bp': bond.rate, 'reference_bp': bond.reference, 'weeks': bond.weeks,
        'began': bond.began, 'ends': bond.ends, 'paid_weeks': bond.due_count, 'still_pays': plain(bonds.left_to_pay(bond)),
        'record': {'deed': last.number if last else 0, 'digest': last.digest if last else ''},
        'rate_source': note.source if note else {'kind': 'town_rules'},
    }


def _publish(land, bond, asset):
    """Store the description. Returns its CID."""
    coin = land.wares[COIN].name
    left = bond.weeks - bond.due_count
    name = f'{land.title} bond {bond.pk}'
    try:
        metadata = build_asset_metadata(asset, {
            'name': name,
            'description': (
                f'A bond of {land.title}, a town in the game Quib Frontier. The town borrowed {plain(bond.face)} {coin} against its taxes. '
                f'It pays {plain(bond.coupon)} {coin} a week for {left} more week{"s" * (left != 1)} and {plain(bond.face)} {coin} at the end, '
                f'{bonds._percent(bond.rate)}% a year, from its treasury before anything else. Whoever brings this asset into the town gets what '
                'fell due while it was in a wallet, and the bond goes on there. This asset is destroyed then.'
            ),
            'type': 'Game item', 'keywords': 'quib frontier, town bond, bond',
        })
        metadata['quib_frontier'] = record_of(land, bond)
        metadata = asset_guide.finish(metadata, 'unique', (
            'A bond of a Quib Frontier town: the town pays its holder a coupon each week and the face at the end, from its taxes. '
            'Brought into the town, it is held there and this asset is destroyed.'
        ), game=asset_guide.FRONTIER, proof='"quib_frontier" holds the terms of the bond and the deed of the public record of its town that '
                                              'they come from, which the guards of the town repeat.')
        return store_asset_metadata(metadata)
    except (OSError, StorageUnavailable, httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ChainError('The details of your bond could not be saved, because file storage (IPFS) is off. Nothing was paid. Try again later.') from exc


# ---------- Into town ----------

@on_its_network
def wallet_bonds(land, user):
    """The bonds of this town that somebody has in their wallet."""
    names = {name for address in wharf.user_addresses(user) for name in wharf.call('listassetbalancesbyaddress', address) or {} if '#BOND-' in name}
    return list(TownBond.objects.filter(land=land, status=TownBond.OUT, asset__in=names))


@on_its_network
def bring_in(land, user, asset):
    """Give up the asset of a bond for the bond itself, and what fell due to it. Returns the BondPassage."""
    require_open(land)
    asset = str(asset or '')
    bond = TownBond.objects.filter(land=land, status=TownBond.OUT, asset=asset).first() if asset else None
    if bond is None:
        raise ChainError('That is not a bond of this town.')
    if not holds(wharf.user_addresses(user), asset):
        raise ChainError('This bond is not in your wallet. Only the person who holds it can bring it.')
    payer, settler = wharf._payer(user), play.settler_of(land, user)
    build = AtomicTransaction(payer)
    build.move(payer, _resolve_burn_address('global_burn_address'), asset, 1)

    def record(action):
        data = {'bond': bond.pk, 'was': TownBond.OUT, 'is': TownBond.COMING, 'asset': asset}
        with take_turn(land, settler, deed=('bond_moves', data)) as turn:
            _bond_moves(turn, data)
            BondPassage.objects.create(bond=bond, settler=settler, kind=BondPassage.IN, asset=asset, action=action)
    action = perform(user, 'frontier_bond_in', f'Moved the bond {asset} into {land.title}', build, record=record)
    return BondPassage.objects.select_related('action', 'bond').get(action=action)


@undo_for('frontier_bond_in')
def _undo_in(action):
    """It is still in the wallet."""
    for passage in BondPassage.objects.filter(action=action).select_related('bond__land', 'settler'):
        _move(passage, TownBond.COMING, TownBond.OUT)


# ---------- What is written down ----------

STEPS = {
    (TownBond.HERE, TownBond.LEAVING): '', (TownBond.LEAVING, TownBond.HERE): '', (TownBond.LEAVING, TownBond.OUT): 'bond_left',
    (TownBond.OUT, TownBond.COMING): '', (TownBond.COMING, TownBond.OUT): '', (TownBond.COMING, TownBond.HERE): 'bond_came',
}


@deeds.deed('bond_moves')
def _bond_moves(turn, data):
    """From one status to the next. Whether its asset was really made or destroyed is on the network."""
    was, now = data['was'], data['is']
    note, bond = STEPS[was, now], TownBond.objects.filter(land=turn.land, pk=data['bond'], status=was).first()
    if was in (TownBond.HERE, TownBond.OUT) and bond is None:
        raise ChainError('This bond was moved somewhere else in the meantime. Look again.')
    if bond is None:
        return  # settled or taken back already
    if was == TownBond.HERE:
        if bond.holder_id != turn.settler.pk:
            raise ChainError('That bond is not yours any more.')
        if problem := why_not_out(bond):
            raise ChainError(problem)
        bond.asset, bond.metadata_cid = data['asset'], data['cid']
    elif bond.asset != data['asset']:
        raise ChainError('That is another bond.')
    if was == TownBond.OUT:
        if turn.settler.bonds.filter(status__in=bonds.RUNNING).count() >= bonds.MOST_BONDS:
            raise ChainError(f'You hold {bonds.MOST_BONDS} bonds in town already. That is the most.')
        bond.holder = turn.settler
    if now == TownBond.OUT:
        bond.holder = None
    if now == TownBond.HERE:
        bond.asset = bond.metadata_cid = ''
    bond.status = now
    bond.save()
    if now == TownBond.HERE:
        # What fell due while it was away, or on its way.
        waiting = turn.balance(bond.owner)
        turn.move(bond.owner, turn.me, COIN, waiting)
        if bond.due_count >= bond.weeks and not bond.owed:
            bond.status = TownBond.PAID
            bond.save(update_fields=['status'])
        if waiting:
            turn.earn(turn.settler, waiting)
    if note:
        turn.note(note, bond=bond.pk)


def _move(passage, was, now, **more):
    data = {'bond': passage.bond_id, 'was': was, 'is': now, 'asset': passage.asset, **more}
    with take_turn(passage.bond.land, passage.settler, deed=('bond_moves', data)) as turn:
        if not more or BondPassage.objects.filter(pk=passage.pk, settled_at=None).update(settled_at=timezone.now()):
            _bond_moves(turn, data)


def settle(land=None, user=None):
    """Put into effect what is in a block. wharf.settle() calls this."""
    found = BondPassage.objects.filter(settled_at=None, action__status=ChainAction.STATUS_CONFIRMED)
    found = found if land is None else found.filter(bond__land=land)
    found = found if user is None else found.filter(settler__user=user)
    for passage in found.select_related('bond__land', 'settler', 'action').order_by('id'):
        steps = (TownBond.COMING, TownBond.HERE) if passage.kind == BondPassage.IN else (TownBond.LEAVING, TownBond.OUT)
        _move(passage, *steps, txid=passage.action.txid)


def on_the_way(land, settler):
    is_open = Q(action__status__in=ChainAction.OPEN_STATUSES) | Q(action__status=ChainAction.STATUS_CONFIRMED, settled_at=None)
    return BondPassage.objects.filter(is_open, bond__land=land, settler=settler).select_related('action', 'bond')

