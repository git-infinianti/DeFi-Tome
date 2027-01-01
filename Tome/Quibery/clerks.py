"""Grown quibs as clerks. A clerk stays in its owner's wallet, like a quib that works for a company on the Quib Exchange.

A quib can be a clerk, live in a town of Quib Frontier or work for a company, but only one of these at a time. If it leaves the
wallet (into a game, a town or to someone else), it leaves its desk at the next look.
"""
from django.db import IntegrityError, transaction
from django.utils import timezone

from Chain.chain import ChainError, NodeUnavailable
from Exchange.models import Job
from Exchange.work import asset_names, describe
from Frontier.residents import is_grown
from Quibloom import quibs

from . import record, rules
from .models import Clerk


def why_busy(quib):
    """Why a quib can't go elsewhere now, or ''. Frontier and the Exchange ask this."""
    clerk = Clerk.objects.filter(quib=quib).first()
    if clerk is None:
        return ''
    return (f'This quib works as the {rules.DESK_NAMES[clerk.desk].lower()} of a Quibery vault. '
            'Let it leave its desk in the Quibery first.')


def _why_not_here(quib):
    if not is_grown(quib):
        return 'Only fully grown quibs can be clerks. Raise it in Quibloom first.'
    if Job.objects.filter(quib=quib, ended_at=None).exists():
        return 'This quib works for a company on the Quib Exchange. Let it rest there first.'
    return ''


def wallet_quibs(user, network):
    """The grown quibs in someone's wallet, each with why it can't sit at a desk, or ''. Asks the network."""
    found = quibs.in_wallets().filter(garden__network_mode=network, asset__in=asset_names(user)).select_related('garden')
    busy = dict(Clerk.objects.filter(quib__in=found).values_list('quib_id', 'desk'))
    return [(quib, _why_not_here(quib), busy.get(quib.pk, '')) for quib in found]


def show(quib):
    told = describe(quib)
    return {
        'id': quib.pk, 'asset': quib.asset, 'name': told['name'], 'rarity': told['rarity'], 'power': told['power'], 'talent': told['trade'],
        'form': quib.pet.get('form') or 'solquib',
    }


def seat(vault, user, desk, quib_id, rank):
    """Put a quib from the wallet at a desk. The quib that sat there before goes back to the wallet."""
    if desk not in rules.DESKS:
        raise ChainError('Choose a desk.')
    if desk not in rank.open_desks:
        raise ChainError(f'The {rules.DESK_NAMES[desk].lower()}\'s desk opens at a higher rank.')
    quib = next((quib for quib, _why, _desk in wallet_quibs(user, vault.network_mode) if str(quib.pk) == str(quib_id)), None)
    if quib is None:
        raise ChainError('Only a grown quib that is in your wallet can be a clerk.')
    problem = _why_not_here(quib)
    if problem:
        raise ChainError(problem)
    now = int(timezone.now().timestamp())
    with transaction.atomic():
        vault = record.locked(vault.pk)
        old = Clerk.objects.filter(quib=quib).first()
        if old and old.vault_id == vault.pk and old.desk == desk:
            raise ChainError('It already sits there.')
        if old:
            record.add(vault, 'unseat', {'desk': old.desk, 'quib': quib.asset, 'at': now, 'why': 'moved'})
            old.delete()
        sitting = Clerk.objects.filter(vault=vault, desk=desk).select_related('quib').first()
        if sitting:
            record.add(vault, 'unseat', {'desk': desk, 'quib': sitting.quib.asset, 'at': now, 'why': 'replaced'})
            sitting.delete()
        try:
            Clerk.objects.create(vault=vault, quib=quib, desk=desk)
        except IntegrityError as exc:
            raise ChainError('This quib was just given another desk. Look again.') from exc
        record.add(vault, 'seat', {'desk': desk, 'quib': quib.asset, 'at': now})
    return quib


def unseat(vault, desk, why='rest'):
    now = int(timezone.now().timestamp())
    with transaction.atomic():
        vault = record.locked(vault.pk)
        clerk = Clerk.objects.filter(vault=vault, desk=desk).select_related('quib').first()
        if clerk is None:
            raise ChainError('Nobody sits at that desk.')
        record.add(vault, 'unseat', {'desk': desk, 'quib': clerk.quib.asset, 'at': now, 'why': why})
        clerk.delete()


def let_go_of_gone(vault, user):
    """Clerks whose quib is no longer in the wallet leave their desk. Returns their names. Without the network, nobody leaves."""
    clerks = list(Clerk.objects.filter(vault=vault).select_related('quib'))
    if not clerks:
        return []
    try:
        held = asset_names(user)
    except NodeUnavailable:
        return []
    gone = [clerk for clerk in clerks if clerk.quib.asset not in held or clerk.quib.status != clerk.quib.STATUS_OUT]
    for clerk in gone:
        unseat(vault, clerk.desk, why='left the wallet')
    return [describe(clerk.quib)['name'] for clerk in gone]
