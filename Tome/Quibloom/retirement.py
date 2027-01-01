"""Retirement: after a long life a grown quib can retire, as a keepsake or burned for a small reward.

A quib can retire from its holder's wallet once its last game allows it and the quib was made long enough ago
(retire_days, counted from the transaction that made it, which anyone can read on the network). It must be grown and
in no town, at no desk and working for no company: a quib is in one place at a time.

- Keepsake: the asset stays with its holder and keeps its whole record, but it earns nothing any more. It can't come into a
  game, a town, a desk or a company, and can't have eggs. The holder moves it to themselves with the record of its
  retirement, so the network shows that it retired.
- Burned: the asset goes to the burn address with the record, and the holder gets a small reward in the coin of its last
  game, from that game's reward fund, in the same transaction. Nothing new is made for it: the reward is money that is
  already in the fund, less while rewards are slowed so the fund lasts, and never what players earned and didn't collect.

Each burned quib takes one out of the game for good, which balances the new quibs that families make.
"""
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from Chain import ledger
from Chain.actions import perform, undo_for
from Chain.chain import EVR, AtomicTransaction, ChainError, to_amount
from Chain.models import ChainAction
from Media.kubo_api import StorageUnavailable

from . import coin, families, fund, game, proof, quibs, rewards
from .care import DAY
from .models import Garden, Quib, QuibMove
from .network import on_its_network
from .rules import RARITIES

VERSION = 1
KEEPSAKE, BURN = 'keepsake', 'burn'
HOW = {KEEPSAKE: 'Kept as a keepsake', BURN: 'Burned for a reward'}


def days_of(garden):
    return garden.rules['retire_days']


def made_at(quib):
    """When the transaction that made a quib was sent."""
    move = quib.moves.filter(kind=QuibMove.KIND_MAKE).exclude(action__status=ChainAction.STATUS_FAILED).select_related('action').first()
    return move.action.created_at if move else quib.created_at


def can_retire_from(quib):
    """When a quib can retire, or None where its last game lets no quib retire."""
    days = days_of(quib.garden)
    if not days:
        return None
    return made_at(quib) + timedelta(days=days)


def why_not(quib, now=None):
    """Why a quib in a wallet can't retire now, or ''. Without asking the network who holds it."""
    if quib.status == Quib.STATUS_RETIRED:
        return 'It has retired already.'
    if quib.status != Quib.STATUS_OUT:
        return 'Only a quib in a wallet can retire. Take it out of its game first.'
    if not quibs.in_wallets().filter(pk=quib.pk).exists():
        return 'It lives in a town of Quib Frontier. Let it leave the town first.'
    if not families._is_grown(quib):
        return 'Only a fully grown quib can retire.'
    busy = families._busy(quib)
    if busy:
        return busy
    when = can_retire_from(quib)
    if when is None:
        return f'Quibs of {quib.garden.title} do not retire.'
    if (now or timezone.now()) < when:
        return f'It can retire from {when:%B} {when.day}, {when.year} on, {days_of(quib.garden)} days after it was made.'
    return ''


def reward_for(quib):
    """The reward for burning a retired quib, in the coin of its last game, as things are now. Asks the network."""
    garden = quib.garden
    if garden.status != Garden.STATUS_OPEN or not garden.rules['retire_reward']:
        return Decimal(0)
    with_pace = garden.rules['retire_reward'] * garden.pace / rewards.FULL
    free = coin._spendable([garden.pot.address], garden.coin) - to_amount(fund.owed(garden))
    return max(coin._round_down(min(with_pace, free), garden.units), Decimal(0))


@on_its_network
def quote(garden, user, quib):
    """What retiring this quib means now: whether it can, and the reward for burning it. Nothing is sent."""
    problem = why_not(quib) or ('' if quibs.holds(quibs.user_addresses(user), quib.asset) else 'This quib is not in your wallet.')
    return {
        'problem': problem, 'reward': Decimal(0) if problem else reward_for(quib), 'from': can_retire_from(quib),
        'age_days': int((timezone.now() - made_at(quib)).total_seconds() // DAY), 'fee': coin.fee_for(600),
    }


def retire(user, quib, how):
    """Retire a quib from the holder's wallet. how: KEEPSAKE or BURN. Returns the ChainAction."""
    if how not in HOW:
        raise ChainError('Choose whether to keep it as a keepsake or to burn it.')
    return _retire(quib.garden, user, quib, how)


@on_its_network
def _retire(garden, user, quib, how):
    said = quote(garden, user, quib)
    if said['problem']:
        raise ChainError(said['problem'])
    reward = said['reward'] if how == BURN else Decimal(0)
    player = quibs.user_party(user)
    coin._check_can_pay(player)
    document = record_of(quib, how, reward, player.change)
    try:
        cid = quibs.store_asset_metadata(document)
    except StorageUnavailable as exc:
        raise ChainError('The record of its retirement could not be saved, because file storage (IPFS) is off. Nothing was sent.') from exc
    burn = None
    if how == BURN:
        burn = ledger.prepare(
            ledger.BURN, coin=quib.asset, amount=Decimal(1), place=f'quibloom:{garden.pk}', what=f'{quib.asset} retired and was burned',
            by=player.change, facts={'retirement': cid, 'reward': proof.plain(reward)},
        )

    def record(action):
        keeper = game.locked_keeper(garden, user)
        quibs._check_moves_done(keeper, quib)
        quib.refresh_from_db()
        problem = why_not(quib)
        if problem:
            raise ChainError(problem)
        now = timezone.now()
        if how == KEEPSAKE:
            quibs._set(quib, status=Quib.STATUS_RETIRED, retired_at=now, retired=document, retired_cid=cid)
            QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_RETIRE, keeper=keeper, action=action)
            return
        quibs._set(
            quib, status=Quib.STATUS_LEFT, left_reason=Quib.LEFT_RETIRED, left_at=now, retired_at=now, retired=document,
            retired_cid=cid, burn_proof=document, burn_proof_cid=cid,
        )
        QuibMove.objects.create(quib=quib, kind=QuibMove.KIND_BURN, keeper=keeper, action=action)
        burn.write(action)

    build_kind = 'quibloom_retire' if how == KEEPSAKE else 'quibloom_retire_burn'
    summary = (f'{quib.asset} retired as a keepsake' if how == KEEPSAKE
               else f'{quib.asset} retired and was burned' + (f' for {proof.plain(reward)} {garden.coin_name}' if reward else ''))
    if reward:
        is_asset = garden.coin != EVR

        def prepare(build, pot):
            build.move(player, quibs._resolve_burn_address('global_burn_address'), quib.asset, 1, message=burn.cid or cid)
            build.move(pot, player.change, garden.coin, reward, message=cid if is_asset else '')
        action = coin._send(garden, user, player, build_kind, summary, prepare, record, note='' if is_asset else coin.cid_digest(cid))
    else:
        build = AtomicTransaction(player)
        if how == KEEPSAKE:
            build.move(player, player.change, quib.asset, 1, message=cid)
        else:
            build.move(player, quibs._resolve_burn_address('global_burn_address'), quib.asset, 1, message=burn.cid or cid)
        action = perform(user, build_kind, summary, build, record=record)
    quibs.settle(garden, user)
    return action


def record_of(quib, how, reward, by):
    """The record of a retirement: the quib's life in short, and where its last record and its family are."""
    garden, made = quib.garden, made_at(quib)
    return {
        'record': 'Quibloom retirement', 'version': VERSION, 'network': garden.network_mode, 'asset': quib.asset,
        'how': how, 'game': garden.title, 'rules_hash': proof.rules_hash(garden.options, garden.coin),
        'retire_days': days_of(garden), 'made': made.replace(microsecond=0).isoformat(),
        'made_in': next((move.action.txid for move in quib.moves.filter(kind=QuibMove.KIND_MAKE).select_related('action')), ''),
        'rarity': quib.rarity, 'rarity_name': RARITIES[quib.rarity], 'form': quib.pet.get('form', ''),
        'last_record': quib.saved_cid, 'parents': [parent.asset for parent in quib.parents],
        'children': [child.asset for child in quib.children()],
        'reward': {'coin': garden.coin, 'amount': proof.plain(reward), 'rule': proof.plain(garden.rules['retire_reward']),
                   'pace': garden.pace} if how == BURN else None,
        'by': by, 'time': timezone.now().replace(microsecond=0).isoformat(),
    }


def _back(action):
    """A retirement that never happened: the quib is in the wallet again, as it was."""
    for move in quibs._moves_of(action):
        with transaction.atomic():
            game.locked_keeper(move.keeper.garden, action.user)
            quib = Quib.objects.get(pk=move.quib_id)
            if quib.status in (Quib.STATUS_RETIRED, Quib.STATUS_LEFT) and quib.retired_at:
                quibs._set(
                    quib, status=Quib.STATUS_OUT, left_reason='', left_at=None, retired_at=None, retired={}, retired_cid='',
                    burn_proof={}, burn_proof_cid='',
                )


undo_for('quibloom_retire')(_back)
undo_for('quibloom_retire_burn')(_back)
