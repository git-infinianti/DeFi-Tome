"""The record of a vault: entries in order, each with the hash of the one before.

    hash = sha256(before + ':' + number + ':' + kind + ':' + data as JSON with sorted keys and no spaces)

Anyone with the entries can check the chain of hashes, and replay them with rules.replay().
"""
import json
from hashlib import sha256

from django.db import transaction

from . import rules
from .models import Entry, Vault


def hash_of(before, number, kind, data):
    body = json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return sha256(f'{before}:{number}:{kind}:{body}'.encode()).hexdigest()


def add(vault, kind, data):
    """Append an entry. Call it inside transaction.atomic with the vault locked (locked())."""
    number = vault.entries.count() + 1
    entry = Entry.objects.create(
        vault=vault, number=number, kind=kind, data=data, before=vault.head, hash=hash_of(vault.head, number, kind, data),
    )
    vault.head = entry.hash
    Vault.objects.filter(pk=vault.pk).update(head=entry.hash)
    return entry


def locked(vault_id):
    return Vault.objects.select_for_update().get(pk=vault_id)


def entries_of(vault):
    return list(vault.entries.order_by('number').values_list('kind', 'data'))


def replay(vault):
    found = rules.replay(entries_of(vault))
    found.head = vault.head
    return found


def check(entries):
    """Whether a list of entries, as dicts with number, kind, data, before and hash, forms one unbroken chain."""
    before = ''
    for number, entry in enumerate(entries, start=1):
        if entry['number'] != number or entry['before'] != before:
            return False
        if hash_of(before, number, entry['kind'], entry['data']) != entry['hash']:
            return False
        before = entry['hash']
    return True


def export(vault):
    """The whole record, as another site or a player can check it."""
    return [
        {'number': entry.number, 'kind': entry.kind, 'data': entry.data, 'before': entry.before, 'hash': entry.hash}
        for entry in vault.entries.order_by('number')
    ]


def open_vault(user, network):
    from Chain.models import ChainAction
    last = ChainAction.objects.order_by('-id').values_list('id', flat=True).first() or 0
    vault, created = Vault.objects.get_or_create(network_mode=network, user=user, defaults={'counts_after': last})
    if created or not vault.head:
        with transaction.atomic():
            vault = locked(vault.pk)
            if not vault.head:
                add(vault, 'open', {'rules': rules.RULES})
    return vault
