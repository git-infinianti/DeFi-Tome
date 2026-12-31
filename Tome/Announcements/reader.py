"""Read announcements from the blockchain, so that those made on other copies of this site show up here too.

Only news about what people here hold or follow is looked for. Evrmore keeps the address of a file with each message, and
IPFS has the file. Whatever is not in the form of services.build_payload() was not meant for this page, and is left alone.
"""
import logging
import threading
import time
from datetime import UTC, datetime

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import close_old_connections

from Media.asset_metadata import fetch_metadata_json
from Settings.networks import site_network
from Tome.rpc_client import RPC, using_network_mode
from Wallet.models import TrackedAssetHolding

from .models import Announcement, AnnouncementFollow, ReadPosition
from .services import PAYLOAD_SCHEMA, PAYLOAD_VERSION, announcing_asset

logger = logging.getLogger(__name__)

ROUND_SECONDS = 60
LOOK_AGAIN_SECONDS = 600  # at one asset
WORK_SECONDS = 40  # in one round
FIRST_LOOK_BLOCKS = 30 * 1440  # about 30 days
# A file that nobody can deliver is tried again for this long. After that the news behind it goes on.
PATIENCE_SECONDS = 24 * 3600
MAX_CHANNELS, MAX_MESSAGES = 10, 50  # of one asset, and with one token at a time

_running = threading.Lock()


def start():
    """Do a round in the background when one is due. A slow file must not hold up the trades of the worker."""
    if cache.add('announcements-round', 1, ROUND_SECONDS):
        threading.Thread(target=_round, name='announcements', daemon=True).start()


def _round():
    if not _running.acquire(blocking=False):
        return
    try:
        with using_network_mode(site_network()):
            read_all()
    except Exception:
        logger.exception('Announcements could not be read from the network.')
    finally:
        _running.release()
        close_old_connections()


def _names(network_mode):
    """The assets that someone here holds something of, or follows."""
    names = {announcing_asset(symbol) for symbol in TrackedAssetHolding.objects.filter(
        asset__network_mode=network_mode, quantity__gt=0,
    ).values_list('asset__symbol', flat=True).distinct()}
    names.update(AnnouncementFollow.objects.filter(network_mode=network_mode).values_list('asset_name', flat=True))
    return sorted(names - {''})


def read_all():
    network_mode, until = site_network(), time.monotonic() + WORK_SECONDS
    for name in _names(network_mode):
        if time.monotonic() > until:
            return  # the others come next time, because these are not due then
        if cache.add(f'announcements-read-{network_mode}-{name}', 1, LOOK_AGAIN_SECONDS):
            read_asset(network_mode, name)


def read_asset(network_mode, name):
    tip = int(RPC.getblockcount())
    channels = sorted(RPC.listassets(f'{name}~*') or [])[:MAX_CHANNELS]
    for token in (f'{name}!', *channels):
        if len(token) <= 64:
            _read_token(network_mode, name, token, tip)


def _read_token(network_mode, name, token, tip):
    position, _created = ReadPosition.objects.get_or_create(network_mode=network_mode, token=token)
    first = position.height + 1 if position.height else max(1, tip - FIRST_LOOK_BLOCKS)
    if position.height > tip:
        first = 1  # another node, or a chain that started again
    if first > tip:
        return
    read_up_to = tip
    for address in list(RPC.listaddressesbyasset(token) or {})[:1]:
        deltas = RPC.getaddressdeltas({'addresses': [address], 'assetName': token, 'start': first, 'end': tip}) or []
        moves = {}
        for delta in deltas:
            moves.setdefault((int(delta['height']), delta['txid']), set()).add(delta['satoshis'] > 0)
        # Only a transfer from an address to itself is a message. Then nobody else can have made it.
        messages = sorted(key for key, signs in moves.items() if len(signs) == 2)
        for height, txid in messages[:MAX_MESSAGES]:
            if not _take(network_mode, name, token, address, txid):
                read_up_to = height - 1
                break
            read_up_to = height
        else:
            if len(messages) <= MAX_MESSAGES:
                read_up_to = tip
    position.height = read_up_to
    position.save(update_fields=['height'])


def _take(network_mode, name, token, address, txid):
    """Save one message if it is an announcement. False means that it has to be tried again later."""
    if Announcement.objects.filter(txid=txid).exists():
        return True
    transaction = RPC.getrawtransaction(txid, True)
    cid = next((
        script['asset']['message'] for script in (output['scriptPubKey'] for output in transaction['vout'])
        if script.get('asset', {}).get('name') == token and script['asset'].get('message') and script.get('addresses') == [address]
    ), '')
    if not cid:
        return True
    at = int(transaction.get('blocktime') or transaction.get('time') or time.time())
    try:
        payload = fetch_metadata_json(cid)
    except ValueError:
        return at < time.time() - PATIENCE_SECONDS
    values = read_payload(payload, network_mode, name)
    if values is None:
        return True
    announcement = Announcement.objects.create(
        network_mode=network_mode, asset_name=name, channel=token if '~' in token else '', is_from_elsewhere=True,
        payload_cid=cid, txid=txid, status=Announcement.STATUS_CONFIRMED, **values,
    )
    Announcement.objects.filter(pk=announcement.pk).update(created_at=datetime.fromtimestamp(at, tz=UTC))
    return True


def read_payload(payload, network_mode, name):
    """The title, text and link of an announcement, or None when the file is something else."""
    wanted = {'schema': PAYLOAD_SCHEMA, 'version': PAYLOAD_VERSION, 'network': network_mode, 'asset': name}
    if any(payload.get(key) != value for key, value in wanted.items()):
        return None
    title, body, link = (payload.get(key, '') for key in ('title', 'message', 'link'))
    if not all(isinstance(text, str) for text in (title, body, link)):
        return None
    title, body = ' '.join(title.split()), body.replace('\x00', '').strip()
    if not 0 < len(title) <= Announcement.TITLE_LENGTH or not 0 < len(body) <= Announcement.BODY_LENGTH:
        return None
    if link:
        try:
            URLValidator(schemes=['https'])(link)
        except ValidationError:
            link = ''
    return {'title': title, 'body': body, 'link': link if len(link) <= 500 else ''}
