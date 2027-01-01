"""Quib families: two grown quibs have an egg.

The parents are two grown quibs in the player's wallet, that live in no town and work at no desk or company. The egg is the
quib that the player would get next in a game (quibs.offer), so its draw was fixed before anybody chose the parents, and the
parents are fixed with the draw: nobody can try other parents for a better egg. Its chances lean toward the levels of its
parents (draw.family_chances), and its metadata names both, so anyone can check the chances.

An egg is expensive on purpose, the way a central bank makes new money hard to come by: EVR to the game's interest fund,
the game's coin of which part is destroyed and the rest goes to the reward fund, and the 5 EVR that Evrmore destroys for
every new asset. Each egg that the two parents already had doubles the price. A parent rests between eggs and has only a
few in its life. The player pays every network fee.

All of it happens in one transaction, which also moves both parents from the player to the player with the record of the
family, so the network shows that whoever held both parents asked for the egg.
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from Chain import ledger
from Chain.actions import perform, undo_for
from Chain.chain import EVR, ISSUE_COSTS, MAX_INPUTS_PER_COIN, AtomicTransaction, ChainError, to_amount
from Chain.issuer import require_issuer, treasury_party
from Chain.models import ChainAction
from Media.kubo_api import StorageUnavailable

from . import coin, draw, game, proof, quibs
from .care import DAY
from .models import Quib, QuibMove
from .network import on_its_network
from .rules import RARITIES

VERSION = 1
# What moving the two parents and paying the price add to a transaction that makes a quib, in bytes, besides the pieces.
FAMILY_BYTES = 420


def is_open(garden):
    return bool(garden.rules['families'])


def rules_of(garden):
    values = garden.rules
    return {key: values[key] for key in (
        'family_evr', 'family_coin', 'family_burn_percent', 'family_rest_days', 'family_eggs_most',
    )}


# ---------- Parents ----------

def _egg_moves(parent):
    """The moves in which a quib had an egg that was not refused by the network, oldest first."""
    return parent.moves.filter(kind=QuibMove.KIND_PARENT).exclude(action__status=ChainAction.STATUS_FAILED).select_related(
        'action',
    ).order_by('id')


def eggs_of(parent):
    """The eggs that a quib had: (asset of the egg, when it was paid for), oldest first."""
    eggs = []
    for move in _egg_moves(parent):
        egg = QuibMove.objects.filter(action=move.action, kind=QuibMove.KIND_MAKE).select_related('quib').first()
        if egg:
            eggs.append((egg.quib.asset, move.action.created_at))
    return eggs


def why_not_parent(garden, parent, now=None):
    """Why a quib in a wallet can't have an egg in this game now, or ''. Without asking the network."""
    if parent.status != Quib.STATUS_OUT:
        return 'Only a quib in a wallet can have an egg.'
    if not _is_grown(parent):
        return 'Only fully grown quibs can have an egg.'
    busy = _busy(parent)
    if busy:
        return busy
    values, eggs = garden.rules, eggs_of(parent)
    if len(eggs) >= values['family_eggs_most']:
        return f'It already had {len(eggs)} eggs, the most that a quib can have here.'
    if eggs:
        ready = eggs[-1][1].timestamp() + values['family_rest_days'] * DAY
        moment = (now or timezone.now()).timestamp()
        if moment < ready:
            days = max(1, round((ready - moment) / DAY))
            return f'It had an egg not long ago, and rests for {days} more day{"s" if days != 1 else ""}.'
    return ''


def _is_grown(quib):
    # Not from Frontier, which reads Quibloom: the same test as Frontier.residents.is_grown.
    from .care import EVOLVED, EVOLVED_FORMS
    return quib.pet.get('stage') == EVOLVED and quib.pet.get('form') in EVOLVED_FORMS


def _busy(quib):
    """Why a quib that stays in a wallet is kept busy elsewhere, or ''. A quib is in one place at a time."""
    from Exchange.models import Job
    from Quibery.models import Clerk
    if Job.objects.filter(quib=quib, ended_at=None).exists():
        return 'It works for a company on the Quib Exchange. Let it rest there first.'
    if Clerk.objects.filter(quib=quib).exists():
        return 'It works at a desk in the Quibery. Let it leave its desk first.'
    return ''


@on_its_network
def wallet_parents(garden, user):
    """The quibs in someone's wallet that could be parents here: [(quib, why not, or '')], grown ones first. Asks the network."""
    found = quibs.movable(garden, user)
    now = timezone.now()
    listed = [(quib, why_not_parent(garden, quib, now)) for quib in found]
    return sorted(listed, key=lambda item: (not _is_grown(item[0]), item[0].pk))


def _parents(garden, user, first, second):
    """The two quibs of a family, by id, checked."""
    if not is_open(garden):
        raise ChainError('Quibs cannot have eggs in this game.')
    if str(first) == str(second):
        raise ChainError('Choose two different quibs.')
    held = {str(quib.pk): (quib, why) for quib, why in wallet_parents(garden, user)}
    chosen = []
    for wanted in (first, second):
        if str(wanted) not in held:
            raise ChainError('Both parents have to be quibs in your wallet.')
        quib, why = held[str(wanted)]
        if why:
            raise ChainError(f'{quib.asset}: {why}')
        chosen.append(quib)
    # The same order whichever was chosen first, so that one family has one record.
    return tuple(sorted(chosen, key=lambda quib: quib.pk))


# ---------- The price ----------

def price(garden, parents):
    """What an egg of these parents costs, in EVR and in the coin, and where the coin goes."""
    values = garden.rules
    # An egg that both had together counts once.
    step = 2 ** len({asset for parent in parents for asset, _paid in eggs_of(parent)})
    evr = values['family_evr'] * step
    in_coin = coin._round_down(values['family_coin'] * step, garden.units)
    burned = coin._round_down(in_coin * values['family_burn_percent'] / 100, garden.units)
    return {'step': step, 'evr': evr, 'coin': in_coin, 'burned': burned, 'to_fund': in_coin - burned}


@on_its_network
def cost(garden, user, parents):
    """All that an egg costs a player, in EVR at most, and whether their wallet has it. Nothing is sent."""
    asked = price(garden, parents)
    issue = to_amount(ISSUE_COSTS['unique'][1])
    addresses = quibs.user_addresses(user)
    evr_pieces = quibs.spendable_outputs(addresses, EVR)
    needed = issue + quibs.BURN_RESERVE + asked['evr'] + (asked['coin'] if garden.coin == EVR else 0)
    pieces, covered = 0, Decimal(0)
    for output in evr_pieces[:MAX_INPUTS_PER_COIN]:
        if covered > needed + 1:
            break
        pieces, covered = pieces + 1, covered + to_amount(output.sats)
    coin_pieces = 0 if garden.coin == EVR else min(len(quibs.spendable_outputs(addresses, garden.coin)), MAX_INPUTS_PER_COIN)
    size = quibs.MAKING_BYTES + 2 * len(require_issuer().root_name) + FAMILY_BYTES
    fee = coin.fee_for(size + coin.INPUT_BYTES * (pieces + 1 + coin_pieces + 2))
    wallet_evr = to_amount(sum(output.sats for output in evr_pieces))
    wallet_coin = wallet_evr if garden.coin == EVR else coin._spendable(addresses, garden.coin)
    total = needed + fee
    enough = wallet_evr >= total and (garden.coin == EVR or wallet_coin >= asked['coin'])
    return {
        **asked, 'issue': issue, 'reserve': quibs.BURN_RESERVE, 'fee': fee, 'total': total,
        'wallet': wallet_evr, 'wallet_coin': wallet_coin, 'enough': enough,
    }


# ---------- The egg ----------

@on_its_network
def offer(garden, user, first, second):
    """(the parents, the egg they would have). The egg is the quib that the player gets next here, with its commitment."""
    parents = _parents(garden, user, first, second)
    egg = quibs.offer(garden, user)
    if egg.asset and tuple(egg.parents) != parents:
        raise ChainError(
            'The draw of your next egg in this game is already fixed' + (
                ' for other parents.' if egg.parent_a_id else ', without parents, because you began to pay for it before.'
            ) + ' Finish paying for that egg first. Then you can have one with these two.'
        )
    return parents, egg


@on_its_network
def have_egg(garden, user, first, second, word=''):
    """Pay for an egg of two grown quibs, whose draw the player completes with a word. Returns the egg's Quib."""
    issuer = require_issuer()
    parents, egg = offer(garden, user, first, second)
    asked = cost(garden, user, parents)
    if not asked['enough']:
        # Before the draw, which can be read on IPFS from then on.
        raise ChainError(
            f'An egg of these two costs up to {proof.plain(asked["total"])} EVR'
            + ('' if garden.coin == EVR else f' and {proof.plain(asked["coin"])} {garden.coin_name}')
            + f'. You have {proof.plain(asked["wallet"])} EVR'
            + ('' if garden.coin == EVR else f' and {proof.plain(asked["wallet_coin"])} {garden.coin_name}') + '.'
        )
    _fix_parents(egg, parents)
    egg = quibs._fix_draw(egg, issuer, word)
    quibs._publish(egg)
    quibs._give_vault(egg, issuer)
    player = quibs.user_party(user)
    document = record_of(garden, egg, parents, asked, player.change)
    try:
        cid = quibs.store_asset_metadata(document)
    except StorageUnavailable as exc:
        raise ChainError('The record of the family could not be saved, because file storage (IPFS) is off. Nothing was paid.') from exc
    burn = None
    if asked['burned']:
        burn = ledger.prepare(
            ledger.BURN, coin=garden.coin, amount=asked['burned'], place=f'quibloom:{garden.pk}',
            what=f'Part of the price of the egg {egg.asset}', by=player.change, facts={'family': cid, 'egg': egg.asset},
        )

    def record(action):
        keeper = game.locked_keeper(garden, user)
        quibs._check_moves_done(keeper)
        for parent in parents:
            parent.refresh_from_db()
            why = why_not_parent(garden, parent)
            if why:
                raise ChainError(f'{parent.asset}: {why}')
            quibs._check_moves_done(keeper, parent)
        if price(garden, parents) != {key: asked[key] for key in ('step', 'evr', 'coin', 'burned', 'to_fund')}:
            raise ChainError('The price of this egg just changed. Look again.')
        if not Quib.objects.filter(pk=egg.pk, status=Quib.STATUS_OFFERED).update(status=Quib.STATUS_MAKING):
            raise ChainError('Your egg is already being made.')
        quibs._set(egg, family=document, family_cid=cid)
        QuibMove.objects.create(quib=egg, kind=QuibMove.KIND_MAKE, keeper=keeper, action=action)
        for parent in parents:
            QuibMove.objects.create(quib=parent, kind=QuibMove.KIND_PARENT, keeper=keeper, action=action)
        if burn:
            burn.write(action)

    def send():
        build = AtomicTransaction(player)
        build.issue_asset('unique', egg.asset, egg.vault.address, metadata_cid=egg.metadata_cid, owner=treasury_party(issuer))
        build.move(player, egg.vault.address, EVR, quibs.BURN_RESERVE)
        for parent in parents:
            build.move(player, player.change, parent.asset, 1, message=cid)
        if asked['evr']:
            build.move(player, quibs._upkeep_address(garden), EVR, asked['evr'])
        is_asset = garden.coin != EVR
        if asked['burned']:
            build.move(
                player, quibs._resolve_burn_address('global_burn_address'), garden.coin, asked['burned'],
                message=(burn.cid or cid) if is_asset else '',
            )
        if asked['to_fund']:
            build.move(player, garden.pot.address, garden.coin, asked['to_fund'], message=cid if is_asset else '')
        names = ' and '.join(parent.asset for parent in parents)
        return perform(user, 'quibloom_family', f'{names} had an egg in {garden.title}', build, record=record)
    quibs._in_turn(send)
    quibs.settle(garden, user)
    quibs._look_at_fund(garden)
    egg.refresh_from_db()
    return egg


def _fix_parents(egg, parents):
    """Name the parents of an egg that is not drawn yet. Once drawn, they stay what they were."""
    with transaction.atomic():
        egg.refresh_from_db()
        if egg.asset:
            return
        quibs._set(egg, parent_a=parents[0], parent_b=parents[1])


def record_of(garden, egg, parents, asked, by):
    """The record of a family: who the parents are, what they had before, and what the egg cost. Their transfers carry it."""
    return {
        'record': 'Quibloom family', 'version': VERSION, 'network': garden.network_mode, 'game': garden.title,
        'rules_hash': proof.rules_hash(garden.options, garden.coin), 'rules': {key: proof.plain(value) if isinstance(value, Decimal) else value for key, value in rules_of(garden).items()},
        'egg': egg.asset, 'commitment': egg.commitment, 'chances': draw.chances_of(egg), 'chance_rule': draw.FAMILY_RULE,
        'parents': [{
            'asset': parent.asset, 'level': parent.rarity, 'rarity_name': RARITIES[parent.rarity],
            'eggs_before': [{'egg': asset, 'paid': paid.replace(microsecond=0).isoformat()} for asset, paid in eggs_of(parent)],
        } for parent in parents],
        'price': {
            'step': asked['step'], 'evr': proof.plain(asked['evr']), 'coin': garden.coin, 'in_coin': proof.plain(asked['coin']),
            'burned': proof.plain(asked['burned']), 'to_fund': proof.plain(asked['to_fund']),
            'evr_to': quibs._upkeep_address(garden), 'fund': garden.pot.address,
            'made_by_evrmore': proof.plain(asked['issue']),
        },
        'by': by, 'time': timezone.now().replace(microsecond=0).isoformat(),
    }


@undo_for('quibloom_family')
def _undo_family(action):
    """The egg is on offer again, with the same draw and parents. The parents never moved, so nothing else changes."""
    move = quibs._moves_of(action).get(kind=QuibMove.KIND_MAKE)
    quibs._not_made(move, game.locked_keeper(move.keeper.garden, action.user), Quib.STATUS_OFFERED)
