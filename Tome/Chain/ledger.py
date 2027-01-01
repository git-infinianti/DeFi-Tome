"""The money record of the site, kept the way a central bank publishes what it does with money.

Every coin that the site makes (a mint), every coin that it destroys (a burn) and every rule that an admin changes gets a
line here. Admins may make more coins and change any rule that can be changed: that is how a central bank works. What they
can't do is do it quietly.

Each line has three parts that anybody can check without this site:
- the statement: a small JSON file with the facts (what, how much, who, why, the rule before and after), stored on IPFS.
  A burn carries the statement's CID in its own transfer on the network, and a reissue puts the totals and the head of
  this record into the coin's metadata.
- the digest of the line before it, so no line can be changed or left out later without every line after it changing.
- the transaction that did it, for mints and burns.

    entry = ledger.prepare(ledger.BURN, coin='ROOT/SPARK', amount=Decimal(3), place='quibloom:1', what='...', by=address)
    build.move(player, burn_address, coin, amount, message=entry.cid)      # before the transaction is built
    ...
    entry.write(action)                                                      # in perform()'s record, or without an action

If file storage (IPFS) is off, a statement for a mint or burn waits, and store_waiting() stores it later; its digest, and so
the record, doesn't change. A rule can only change while file storage is on, so that every change is public at once.
"""
import json
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256

import httpx
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from Media.kubo_api import KuboAPIUploader, StorageUnavailable
from Tome.rpc_client import get_current_network_mode

from .chain import ChainError
from .models import ChainAction, LedgerEntry

VERSION = 1
MINT, BURN, RULE = LedgerEntry.KIND_MINT, LedgerEntry.KIND_BURN, LedgerEntry.KIND_RULE
TITLE = 'DeFi Tome money record'
# Who did it, when it was not a player's wallet address. Usernames are never written down.
ADMIN, SITE = 'a site admin', 'the site'


class RecordUnavailable(ChainError):
    """A rule could not be changed because its statement could not be made public. Nothing changed."""


def plain(amount):
    return f'{Decimal(amount).normalize():f}' if amount is not None else None


def pack(value):
    """The one way a statement or a line is written: sorted keys, no spaces."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str)


def digest(text):
    return sha256(text.encode('utf-8')).hexdigest()


@dataclass
class Pending:
    """A statement that is made, and stored if it could be, but is not a line of the record yet."""

    kind: str
    coin: str
    amount: object
    place: str
    what: str
    text: str
    cid: str

    @property
    def statement(self):
        return json.loads(self.text)

    def write(self, action=None):
        """Add the line. Inside the transaction of the database that saves what it is about."""
        return _write(self, action)


def prepare(kind, *, place, what, by, coin='', amount=None, rule=None, before=None, after=None, reason='', facts=None,
            required=False):
    """Make the statement of a mint, a burn or a rule change, and store it on IPFS. Returns a Pending.

    by: ADMIN, SITE, or the wallet address of a player. rule: the key of the rule, before and after: its values.
    facts: anything else that belongs to it, such as the rules fingerprint of a game. required: raise RecordUnavailable
    rather than go on when file storage is off.
    """
    if kind not in (MINT, BURN, RULE):
        raise ValueError(kind)
    document = {
        'record': TITLE, 'version': VERSION, 'network': get_current_network_mode(), 'kind': kind,
        'place': place, 'what': what, 'by': by, 'time': timezone.now().replace(microsecond=0).isoformat(),
    }
    if coin:
        document['coin'] = coin
    if amount is not None:
        document['amount'] = plain(amount)
    if rule is not None:
        document.update(rule=rule, before=before, after=after)
    if reason:
        document['reason'] = str(reason)[:200]
    if facts:
        document['facts'] = facts
    text = pack(document)
    try:
        cid = _store(text, kind)
    except StorageUnavailable:
        if required:
            raise RecordUnavailable(
                'File storage (IPFS) is off, so the change could not be made public. Nothing was changed. Try again when it is on.'
            ) from None
        cid = ''
    return Pending(kind=kind, coin=coin, amount=amount, place=place, what=what[:200], text=text, cid=cid)


def note(kind, *, action=None, **details):
    """prepare() and write() at once, for what is already decided."""
    return prepare(kind, **details).write(action)


def _store(text, kind):
    """The CID of a statement, stored on the IPFS node. Evrmore only takes version 0 CIDs, which start with Qm."""
    content = json.dumps(json.loads(text), ensure_ascii=False, indent=2, sort_keys=True).encode('utf-8')
    try:
        return KuboAPIUploader(timeout=10.0).upload_bytes(
            content, file_name=f'money record {kind} {digest(text)[:12]}.json', cid_version=0, show_in_files=True,
        ).cid
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        raise StorageUnavailable('File storage (IPFS) is not available.') from exc


def _line(number, previous, text, txid):
    """What the digest of a line is of. The CID is left out, because it can come later and follows from the statement."""
    return pack({'n': number, 'previous': previous, 'statement': digest(text), 'txid': txid})


def _write(pending, action):
    with transaction.atomic():
        network = action.network_mode if action else get_current_network_mode()
        last = LedgerEntry.objects.select_for_update().filter(network_mode=network).order_by('-number').first()
        number, previous = (last.number + 1, last.digest) if last else (1, '')
        txid = action.txid if action else ''
        return LedgerEntry.objects.create(
            network_mode=network, number=number, kind=pending.kind, coin=pending.coin,
            amount=Decimal(pending.amount) if pending.amount is not None else None, place=pending.place, what=pending.what,
            statement=pending.text, cid=pending.cid, action=action, txid=txid, previous=previous,
            digest=digest(_line(number, previous, pending.text, txid)),
        )


# ---------- Reading it ----------

def counted(entries):
    """Entries whose transaction did not fail. A failed one stays in the record, so that nothing after it changes."""
    return entries.exclude(action__status=ChainAction.STATUS_FAILED)


def totals(coin, network=None):
    """(coins made, coins destroyed) of a coin that the record knows of."""
    entries = counted(LedgerEntry.objects.filter(network_mode=network or get_current_network_mode(), coin=coin))
    made = entries.filter(kind=MINT).aggregate(sum=Sum('amount'))['sum'] or Decimal(0)
    burned = entries.filter(kind=BURN).aggregate(sum=Sum('amount'))['sum'] or Decimal(0)
    return made, burned


def head(network=None):
    """(how many lines, the digest of the last one)."""
    last = LedgerEntry.objects.filter(network_mode=network or get_current_network_mode()).order_by('-number').first()
    return (last.number, last.digest) if last else (0, '')


def policy_terms(coin, making=Decimal(0)):
    """What the metadata of a coin says about its money, when it is published again.

    making: what the transaction that publishes it makes, which is in no line yet. coin: None for a coin that is new.
    """
    made, burned = totals(coin) if coin else (Decimal(0), Decimal(0))
    lines, last = head()
    return {
        'made_in_all': plain(made + Decimal(making)),
        'destroyed_in_all': plain(burned),
        'record': {
            'title': TITLE, 'lines': lines, 'head': last,
            'how_to_check': (
                'Each line of the record names the SHA-256 of the line before it and of its statement. The statements '
                'are on IPFS, and every burn carries its statement in its transfer.'
            ),
        },
        'who_decides': (
            'Like a central bank, the admins of the site may make more of this coin and change the rules that can be '
            'changed. Every time they do, it is written in the record above before it takes effect.'
        ),
    }


def as_data(entry):
    """A line for the public page and for anybody who wants to check the record."""
    return {
        'n': entry.number, 'previous': entry.previous, 'digest': entry.digest, 'statement': json.loads(entry.statement),
        'statement_sha256': digest(entry.statement), 'cid': entry.cid, 'txid': entry.txid,
        'status': entry.action.status if entry.action else 'recorded',
    }


def check(entries):
    """Work every digest out again. Returns the number of the first line that is wrong, or None."""
    previous = ''
    for entry in entries:
        if entry.previous != previous or entry.digest != digest(_line(entry.number, previous, entry.statement, entry.txid)):
            return entry.number
        previous = entry.digest
    return None


def store_waiting(limit=50):
    """Store the statements that waited for file storage. Returns how many were stored."""
    stored = 0
    for entry in LedgerEntry.objects.filter(cid='').order_by('id')[:limit]:
        try:
            cid = _store(entry.statement, entry.kind)
        except StorageUnavailable:
            break
        LedgerEntry.objects.filter(pk=entry.pk, cid='').update(cid=cid)
        stored += 1
    return stored
