"""The Quibery Seal: a one-of-a-kind Evrmore item for each rank, made for the player who reached it, who pays for it.

It shows what a unique asset with proper details is for: its details on IPFS, written by the Evrmore metadata spec, say which rank
it proves, the hash of the vault's record when it was made, and the transactions of the work behind it. Anyone can look those up on
the network and replay them with the rules of the Quibery (rules.replay), without this site.
"""
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from Chain.actions import perform, undo_for
from Chain.chain import AtomicTransaction, ISSUE_COSTS, SATOSHIS, ChainError, user_party
from Chain.issuer import new_name, publish_metadata, require_issuer, treasury_party
from Chain.models import ChainAction

from . import record, rules
from .models import Seal

PATTERN = '#SEAL{rank}-{{}}'
# The transactions that the details list. Beyond that, the record's hash still covers all of them.
MOST_LISTED = 300
COST = Decimal(ISSUE_COSTS['unique'][1]) / SATOSHIS


def pending(vault):
    return Seal.objects.filter(vault=vault, action__status__in=ChainAction.OPEN_STATUSES).select_related('action')


def make(user, vault):
    """Make the seal of the rank that the player has now. Raises ChainError when there is nothing to seal."""
    issuer = require_issuer()
    state = record.replay(vault)
    rank = state.rank
    if rank.number == 0:
        raise ChainError('The first seal is for the rank of teller. Keep working at your desks.')
    if rank.number in state.seals or Seal.objects.filter(vault=vault, rank=rank.number).exclude(action__status=ChainAction.STATUS_FAILED).exists():
        raise ChainError(f'You already have the seal of a {rank.name.lower()}.')
    asset = new_name(issuer, PATTERN.format(rank=rank.number))
    listed = state.txids[-MOST_LISTED:]
    cid = publish_metadata(
        asset, name=f'Quibery seal: {rank.name}', type='Quibery seal',
        description=(
            f'Proof that the holder of this vault reached the rank of {rank.name.lower()} in the Quibery, the treasury game of '
            'DeFi Tome. Every piece of work behind it is a confirmed transaction on the Evrmore network.'
        ),
        terms={
            'game': 'Quibery', 'rules_version': state.rules, 'rank': rank.number, 'rank_name': rank.name,
            'record_hash': vault.head, 'record_entries': state.entries,
            'works_counted': state.works, 'days_worked': state.days, 'desks_worked': state.desks, 'orders_done': state.orders_done,
            'transactions': listed, 'transactions_listed': len(listed), 'transactions_in_record': len(state.txids),
            'sealed_at': timezone.now().replace(microsecond=0).isoformat(),
            'how_to_check': (
                'Each transaction is a swap, pool, loan, savings or price transaction of the Counting House, confirmed on this network. '
                'Replaying the record with the rules of the Quibery gives the rank. The record\'s entries are chained by SHA-256, '
                'and record_hash is the last one.'
            ),
        },
    )
    payer = user_party(user)
    build = AtomicTransaction(payer)
    build.issue_asset('unique', asset, payer.change, metadata_cid=cid, owner=treasury_party(issuer))

    def keep(action):
        try:
            with transaction.atomic():
                Seal.objects.filter(vault=vault, rank=rank.number, action__status=ChainAction.STATUS_FAILED).delete()
                Seal.objects.create(vault=vault, rank=rank.number, asset=asset, metadata_cid=cid, head=vault.head, action=action)
        except IntegrityError as exc:
            raise ChainError('This seal is already being made. Look at your history.') from exc
    return perform(user, 'quibery_seal', f'Made the Quibery seal of a {rank.name.lower()}', build, record=keep)


@undo_for('quibery_seal')
def _undo(action):
    # A failed seal is left as failed, so that trying again makes a new one.
    pass


def note_made(vault):
    """Put seals that are in a block by now into the record."""
    made = Seal.objects.filter(vault=vault, action__status=ChainAction.STATUS_CONFIRMED).select_related('action')
    state = record.replay(vault)
    missing = [seal for seal in made if seal.rank not in state.seals]
    if not missing:
        return
    with transaction.atomic():
        vault = record.locked(vault.pk)
        state = record.replay(vault)
        for seal in missing:
            if seal.rank not in state.seals:
                record.add(vault, 'seal', {'rank': seal.rank, 'asset': seal.asset, 'txid': seal.action.txid})
