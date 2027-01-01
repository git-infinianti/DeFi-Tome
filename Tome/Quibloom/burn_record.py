"""The statement that goes with a burn of families and retirement, as the site's money record keeps it.

The money record (Chain/ledger.py) keeps every mint and burn the way a central bank publishes what it does with money.
Where that record is part of the site, a burn here is a line of it. Until then the statement has the same shape and is
stored the same way, so the burn carries its CID on the network all the same, and nothing here changes once it arrives.

    entry = burn_record.prepare(coin=garden.coin, amount=burned, place=burn_record.place(garden), what='...', by=address)
    build.move(player, burn_address, garden.coin, burned, message=entry.cid)
    ...
    entry.write(action)          # in perform()'s record
"""
import json
from dataclasses import dataclass

from django.utils import timezone

from Media.asset_metadata import store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Tome.rpc_client import get_current_network_mode

try:
    from Chain import ledger
except ImportError:  # Before the money record was part of the site.
    ledger = None

TITLE = 'DeFi Tome money record'


def place(garden):
    return f'quibloom:{garden.pk}'


@dataclass
class _Statement:
    """A burn statement without the money record: stored on IPFS, with nothing more to write down here."""

    document: dict
    cid: str

    @property
    def statement(self):
        return self.document

    def write(self, action=None):
        return None


def prepare(*, coin, amount, place, what, by, facts=None):
    """The statement of a burn, stored on IPFS when it is on. Its cid is empty when file storage is off."""
    if ledger is not None:
        return ledger.prepare(ledger.BURN, coin=coin, amount=amount, place=place, what=what, by=by, facts=facts)
    document = {
        'record': TITLE, 'version': 1, 'network': get_current_network_mode(), 'kind': 'burn', 'place': place,
        'what': what[:200], 'by': by, 'time': timezone.now().replace(microsecond=0).isoformat(), 'coin': coin,
        'amount': f'{amount.normalize():f}' if hasattr(amount, 'normalize') else str(amount),
    }
    if facts:
        document['facts'] = facts
    try:
        cid = store_asset_metadata(json.loads(json.dumps(document, default=str)))
    except StorageUnavailable:
        cid = ''
    return _Statement(document=document, cid=cid)
