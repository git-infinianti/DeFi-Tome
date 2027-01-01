"""Publish and read announcements from the people who control an asset.

Evrmore treats a transfer of an owner token (``GOLD!``) back to its own address,
carrying an IPFS hash, as a message to everyone who holds the asset. Only the
holder of the owner token can make one, which is what proves who it is from.

A news channel (``GOLD~NEWS``) works the same way. Its creator can hand it to
someone who then posts for them, without being able to make more GOLD.
Announcements made on other copies of this site come from the chain (reader.py).
"""
import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from Media.kubo_api import KuboAPIUploader
from Tome.rpc_client import (
    RPC,
    BroadcastBlockedError,
    assert_broadcast_allowed,
    using_network_mode,
)
from Wallet.asset_names import normalize_asset_name
from Wallet.models import TrackedAssetHolding, WalletAddress, WalletProfile
from Wallet.rpc import (
    BroadcastUncertain,
    create_raw_asset_transfer_transaction,
    sign_raw_transaction,
    signed_transaction_id,
    submit_signed_transaction,
)
from Wallet.wallet import Wallet

from .models import Announcement, AnnouncementFollow

PAYLOAD_SCHEMA = 'defitome.announcement'
PAYLOAD_VERSION = 1
VISIBLE_STATUSES = (Announcement.STATUS_SENT, Announcement.STATUS_CONFIRMED)
LIST_LIMIT = 20
RECHECK_SECONDS = 30
RECHECK_LIMIT = 5
# Older news is not worth a message, for example after the bot was off for a while.
DELIVERY_WINDOW = timedelta(days=7)
DELIVERY_LIMIT = 50


class AnnouncementError(Exception):
    """An announcement that was not published; the message is safe to show."""


class AlreadySubmitted(Exception):
    """This form was already submitted."""


def announcing_asset(asset_name):
    """Return the asset whose owner speaks for this one, or '' when nobody does.

    GOLD#1, GOLD~NEWS, $GOLD and GOLD! all belong to GOLD. GOLD/COIN has an owner
    of its own.
    """
    name = normalize_asset_name(asset_name)
    if name.startswith('#') or name == 'EVR':
        return ''
    return name.removeprefix('$').removesuffix('!').partition('#')[0].partition('~')[0]


def controlled_assets(user, network_mode):
    """Assets the user may announce for, going by the last balances stored."""
    if not user.is_authenticated:
        return []
    symbols = TrackedAssetHolding.objects.filter(
        user=user, asset__network_mode=network_mode, asset__symbol__endswith='!', quantity__gt=0,
    ).values_list('asset__symbol', flat=True)
    return sorted(symbol.removesuffix('!') for symbol in symbols)


def held_channels(user, network_mode):
    """News channels the user may post with, going by the last balances stored."""
    if not user.is_authenticated:
        return []
    return sorted(TrackedAssetHolding.objects.filter(
        user=user, asset__network_mode=network_mode, asset__symbol__contains='~', quantity__gt=0,
    ).values_list('asset__symbol', flat=True))


def voices(user, network_mode):
    """What the user can speak with: assets they control, then news channels."""
    return [*controlled_assets(user, network_mode), *held_channels(user, network_mode)]


def _find_owner_key(user, network_mode, owner_token):
    """Return the address holding the owner token, and its key."""
    wallet = getattr(user, 'user_wallet', None)
    if wallet is None:
        raise AnnouncementError('Create a wallet first.')

    records = list(WalletAddress.objects.filter(
        wallet=wallet, network_mode=network_mode,
    ).order_by('is_change', 'account', 'index'))
    main_id = WalletProfile.objects.filter(
        wallet=wallet, network_mode=network_mode, is_main=True,
    ).values_list('address_id', flat=True).first()
    records.sort(key=lambda record: record.pk != main_id)

    for record in records:
        try:
            balances = RPC.listassetbalancesbyaddress(record.address)
        except Exception as exc:
            raise AnnouncementError('The network could not be reached. Try again in a moment.') from exc
        try:
            held = Decimal(str((balances or {}).get(owner_token, 0)))
        except InvalidOperation:
            held = Decimal('0')
        if held >= 1:
            wif = record.wif or Wallet(
                wallet.entropy, wallet.passphrase, network_mode=network_mode,
            ).get_wif_for_address(record.address)
            return record.address, wif
    raise AnnouncementError(
        f'Your wallet does not hold {owner_token}, so you cannot speak for {announcing_asset(owner_token)}.'
    )


def build_payload(announcement):
    """The public file. It names the asset, never the account that posted it."""
    payload = {
        'schema': PAYLOAD_SCHEMA,
        'version': PAYLOAD_VERSION,
        'network': announcement.network_mode,
        'asset': announcement.asset_name,
        'title': announcement.title,
        'message': announcement.body,
        'created_at': announcement.created_at.isoformat(),
    }
    if announcement.link:
        payload['link'] = announcement.link
    if announcement.channel:
        payload['channel'] = announcement.channel
    return payload


def _explain(exc):
    if isinstance(exc, (AnnouncementError, BroadcastBlockedError)):
        return str(exc)
    if 'insufficient evr' in str(exc).lower():
        return 'There is not enough EVR at the address that controls this asset to pay the network fee.'
    return 'The network did not accept it. Try again in a moment.'


def publish(user, network_mode, post_id, voice, title, body, link=''):
    """Publish an announcement and return it. voice: GOLD to speak with its owner token, or a news channel of it.

    Raises AnnouncementError when nothing was published. An announcement returned
    with STATUS_SENDING may or may not have reached the network.
    """
    try:
        with transaction.atomic():
            announcement = Announcement.objects.create(
                post_id=post_id, author=user, network_mode=network_mode,
                asset_name=announcing_asset(voice), channel=voice if '~' in voice else '', title=title, body=body, link=link,
            )
    except IntegrityError as exc:
        raise AlreadySubmitted from exc

    try:
        with using_network_mode(network_mode):
            _broadcast(announcement, user)
    except BroadcastUncertain:
        # The txid is stored, so a later check can settle the question.
        return announcement
    except Exception as exc:
        announcement.status = Announcement.STATUS_FAILED
        announcement.error = str(exc)
        announcement.save(update_fields=['status', 'error'])
        raise AnnouncementError(_explain(exc)) from exc

    announcement.status = Announcement.STATUS_SENT
    announcement.save(update_fields=['status'])
    return announcement


def _broadcast(announcement, user):
    assert_broadcast_allowed('sendrawtransaction', announcement.network_mode)
    owner_token = announcement.channel or f'{announcement.asset_name}!'
    address, wif = _find_owner_key(user, announcement.network_mode, owner_token)
    content = json.dumps(build_payload(announcement), sort_keys=True, separators=(',', ':'))
    try:
        # Evrmore messages only hold version 0 hashes.
        upload = KuboAPIUploader().upload_bytes(
            content.encode('utf-8'), file_name='announcement.json', pin=True, cid_version=0,
        )
    except Exception as exc:
        raise AnnouncementError(
            'The announcement could not be stored, so nothing was published. '
            'The file storage (IPFS) on this server is not answering.'
        ) from exc

    raw = create_raw_asset_transfer_transaction(
        from_address=address,
        to_address=address,
        asset_name=owner_token,
        asset_quantity=1,
        message=upload.cid,
        chain_unconfirmed=True,
    )
    signed = sign_raw_transaction(raw['raw_tx'], wif_keys=[wif])
    # Stored before sending, so that a crash cannot lose track of a published message.
    announcement.payload_cid = upload.cid
    announcement.txid = signed_transaction_id(signed)
    announcement.save(update_fields=['payload_cid', 'txid'])
    submit_signed_transaction(signed)


def refresh_status(network_mode, asset_names):
    """Ask the node about recent announcements that are not in a block yet."""
    waiting = Announcement.objects.filter(
        network_mode=network_mode,
        asset_name__in=asset_names,
        status__in=(Announcement.STATUS_SENDING, Announcement.STATUS_SENT),
        created_at__gt=timezone.now() - DELIVERY_WINDOW,
    ).exclude(txid='')[:RECHECK_LIMIT]
    for announcement in waiting:
        if not cache.add(f'announcement-check:{announcement.pk}', True, RECHECK_SECONDS):
            continue
        try:
            with using_network_mode(network_mode):
                found = RPC.getrawtransaction(announcement.txid, True)
            confirmations = int(found.get('confirmations') or 0)
        except Exception:
            # Not found or not reachable: neither proves that it failed.
            continue
        status = Announcement.STATUS_CONFIRMED if confirmations > 0 else Announcement.STATUS_SENT
        Announcement.objects.filter(pk=announcement.pk).update(status=status)


def visible_announcements(network_mode, asset_names):
    return Announcement.objects.filter(
        network_mode=network_mode,
        asset_name__in=asset_names,
        status__in=VISIBLE_STATUSES,
        is_hidden=False,
    ).order_by('-created_at', '-id')


def assets_of_interest(user, network_mode):
    """Assets the user holds something of, or follows."""
    symbols = TrackedAssetHolding.objects.filter(
        user=user, asset__network_mode=network_mode, quantity__gt=0,
    ).values_list('asset__symbol', flat=True)
    names = {announcing_asset(symbol) for symbol in symbols}
    names.update(followed_assets(user, network_mode))
    names.discard('')
    return names


def followed_assets(user, network_mode):
    return AnnouncementFollow.objects.filter(
        user=user, network_mode=network_mode,
    ).order_by('asset_name').values_list('asset_name', flat=True)


def follow(user, network_mode, asset_name):
    """Follow from now on: announcements made earlier are not sent to Discord."""
    newest = Announcement.objects.filter(
        network_mode=network_mode, asset_name=asset_name,
    ).aggregate(newest=Max('id'))['newest']
    AnnouncementFollow.objects.get_or_create(
        user=user, network_mode=network_mode, asset_name=asset_name,
        defaults={'last_delivered_id': newest or 0},
    )


def unfollow(user, network_mode, asset_name):
    AnnouncementFollow.objects.filter(
        user=user, network_mode=network_mode, asset_name=asset_name,
    ).delete()


def pending_deliveries(network_mode):
    """Return (Discord user id, announcement) pairs to send, oldest first per person."""
    recent = {}
    for announcement in Announcement.objects.filter(
        network_mode=network_mode,
        status__in=VISIBLE_STATUSES,
        is_hidden=False,
        created_at__gt=timezone.now() - DELIVERY_WINDOW,
    ).order_by('id'):
        recent.setdefault(announcement.asset_name, []).append(announcement)

    deliveries = []
    follows = AnnouncementFollow.objects.filter(
        network_mode=network_mode,
        asset_name__in=recent,
        user__is_active=True,
        user__discord_link__isnull=False,
    ).order_by('last_delivered_id', 'id').values_list(
        'user__discord_link__discord_user_id', 'asset_name', 'last_delivered_id',
    )
    for discord_user_id, asset_name, last_delivered_id in follows:
        for announcement in recent[asset_name]:
            if announcement.pk > last_delivered_id:
                deliveries.append((discord_user_id, announcement))
        if len(deliveries) >= DELIVERY_LIMIT:
            break
    return deliveries[:DELIVERY_LIMIT]


def mark_delivered(discord_user_id, announcement_id):
    announcement = Announcement.objects.filter(pk=announcement_id).first()
    if announcement is None:
        return
    AnnouncementFollow.objects.filter(
        user__discord_link__discord_user_id=discord_user_id,
        network_mode=announcement.network_mode,
        asset_name=announcement.asset_name,
        last_delivered_id__lt=announcement.pk,
    ).update(last_delivered_id=announcement.pk)
