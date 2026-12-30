"""JSON API used only by the Evrmore Bot, authenticated with a shared key."""
import json
import re
from functools import wraps

from django.conf import settings
from django.http import JsonResponse
from django.utils.crypto import constant_time_compare
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from Announcements.services import mark_delivered
from Casino.leaderboard import PERIODS
from Tome.rpc_client import BroadcastBlockedError, assert_broadcast_allowed

from .models import CompanionLinkError, DiscordLink, DiscordLinkCode
from .services import (
    NETWORKS,
    account_summary,
    active_markets,
    announcement_deliveries,
    available_offers,
    bitcoin_offers as bitcoin_offers_payload,
    latest_announcements,
    leaderboard as leaderboard_payload,
)

DISCORD_ID_PATTERN = re.compile(r'[0-9]{5,20}')


def _error(status, code, message):
    return JsonResponse({'success': False, 'code': code, 'error': message}, status=status)


def _ok(payload):
    return JsonResponse({'success': True, **payload})


def bot_key_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        expected = settings.COMPANION_BOT_KEY
        if not expected:
            return _error(503, 'not_configured', 'The Discord companion is not switched on.')
        if not constant_time_compare(request.headers.get('X-Companion-Key', ''), expected):
            return _error(401, 'bad_key', 'The companion key is missing or wrong.')
        return view_func(request, *args, **kwargs)
    return wrapper


def network_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        network = request.GET.get('network', '')
        if network not in NETWORKS:
            return _error(400, 'bad_network', 'network must be testnet or mainnet.')
        if network != request.site_network:
            return _error(409, 'other_network', f'DeFi Tome is on {request.site_network.title()} now.')
        return view_func(request, *args, network=network, **kwargs)
    return wrapper


def _json_body(request):
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


@csrf_exempt
@bot_key_required
@require_POST
def link(request):
    body = _json_body(request)
    if body is None:
        return _error(400, 'bad_request', 'Send a JSON object.')
    discord_user_id = str(body.get('discord_user_id') or '')
    if not DISCORD_ID_PATTERN.fullmatch(discord_user_id):
        return _error(400, 'bad_request', 'discord_user_id is not a Discord ID.')
    try:
        record = DiscordLinkCode.redeem(
            body.get('code'),
            discord_user_id,
            str(body.get('discord_username') or '')[:100],
        )
    except CompanionLinkError as exc:
        return _error(409 if exc.code == 'already_linked' else 400, exc.code, str(exc))
    return _ok({'username': record.user.username})


@csrf_exempt
@bot_key_required
@require_POST
def unlink(request):
    body = _json_body(request)
    if body is None:
        return _error(400, 'bad_request', 'Send a JSON object.')
    deleted, _details = DiscordLink.objects.filter(
        discord_user_id=str(body.get('discord_user_id') or ''),
    ).delete()
    if not deleted:
        return _error(404, 'not_linked', 'This Discord account is not linked.')
    return _ok({})


@bot_key_required
@require_GET
def network(request):
    """Which network the site is on, and whether the operator lets anyone send coins there."""
    try:
        assert_broadcast_allowed('sendrawtransaction', request.site_network)
        can_send = True
    except BroadcastBlockedError:
        can_send = False
    return _ok({'network': request.site_network, 'can_send': can_send})


def _active_link(discord_user_id):
    return DiscordLink.objects.select_related('user').filter(
        discord_user_id=discord_user_id,
        user__is_active=True,
    ).first()


@bot_key_required
@require_GET
@network_required
def account(request, discord_user_id, network):
    record = _active_link(discord_user_id)
    if record is None:
        return _error(404, 'not_linked', 'This Discord account is not linked.')
    return _ok(account_summary(record.user, network))


@bot_key_required
@require_GET
@network_required
def offers(request, network):
    return _ok(available_offers(network, request.GET.get('discord_user_id', '')))


@bot_key_required
@require_GET
@network_required
def markets(request, network):
    return _ok(active_markets(network))


@bot_key_required
@require_GET
@network_required
def bitcoin_offers(request, network):
    return _ok(bitcoin_offers_payload(network))


@bot_key_required
@require_GET
@network_required
def leaderboard(request, network):
    period = request.GET.get('period', 'week')
    if period not in PERIODS:
        return _error(400, 'bad_request', f'period must be one of: {", ".join(PERIODS)}.')
    return _ok(leaderboard_payload(network, period))


@bot_key_required
@require_GET
@network_required
def announcements(request, network):
    record = _active_link(request.GET.get('discord_user_id', ''))
    if record is None:
        return _error(404, 'not_linked', 'This Discord account is not linked.')
    return _ok(latest_announcements(record.user, network))


@bot_key_required
@require_GET
@network_required
def deliveries(request, network):
    return _ok(announcement_deliveries(network))


@csrf_exempt
@bot_key_required
@require_POST
def delivered(request):
    body = _json_body(request) or {}
    announcement_id = body.get('announcement_id')
    if not isinstance(announcement_id, int) or isinstance(announcement_id, bool):
        return _error(400, 'bad_request', 'announcement_id must be a number.')
    mark_delivered(str(body.get('discord_user_id') or ''), announcement_id)
    return _ok({})
