"""The pages about several sites guarding a town, for admins, and about its public record, for everybody."""
import json

from django.contrib import messages
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from Casino import shared_games
from Casino.models import SharedGame
from Lightning import relays
from Chain.page import announce, attempt, chain_view
from Settings.networks import site_network
from User.password_check import password_required

from . import deeds, guards
from .manage import _get, admins_only, refresh
from .models import Guard, Keeping, Land

SHOWN_DEEDS = 20


def code(site):
    """Short enough to read out to somebody."""
    return f'{site[:4]} {site[4:8]}' if site else ''


def _places(sites):
    """site -> the address where it says that it is. Sites without one are not in it."""
    return dict(SharedGame.objects.filter(site__in=sites).exclude(url='').values_list('site', 'url'))


# ---------- The town of this site ----------

def guards_of(land):
    """For the page of the town."""
    found = list(land.guards.exclude(status=Guard.GONE))
    places, last = _places([one.site for one in found]), deeds.last_of(land)
    rows = [{
        'guard': one, 'code': code(one.site), 'url': places.get(one.site, ''), 'behind': max(0, last.number - one.number) if last else 0,
        'is_ready': bool(one.number) and not one.problem,
    } for one in found]
    is_guarded = bool(land.pot_script)
    return {
        'rows': [row for row in rows if (row['guard'].status == Guard.ACTIVE) == is_guarded],
        'is_guarded': is_guarded, 'needed': guards.lock_of(land).needed if is_guarded else None,
        'keys': len(guards.read_script(land.pot_script)[1]) if is_guarded else None,
        'can_share': sum(row['is_ready'] for row in rows) >= guards.LEAST, 'least': guards.LEAST, 'most': guards.MOST,
        'waiting': guards.waiting_for_signatures(land).count(), 'own': code(guards.own_site()) if relays.is_configured() else '',
    }


def _chosen(request):
    return [int(one) for one in request.POST.getlist('guard') if one.isdecimal()][:guards.MOST + 1]


def _sharing(request):
    land = _get(request.resolver_match.kwargs['land_id'])
    count = len(_chosen(request))
    return (
        f'All coins and goods of {land.title} move to an address that this site and {count} others hold together. After that, '
        f'{guards.needed_of(count + 1)} of these {count + 1} sites have to sign whatever leaves the town. This can\'t be taken back. You pay the network fee.')


@admins_only
@require_POST
@password_required('share control of this town', recent_ok=True, summarize=_sharing)
@chain_view
def share(request, land_id):
    land = _get(land_id)
    refresh(land)
    action = attempt(request, guards.share, _get(land_id), request.user, _chosen(request))
    if action and action.kind == 'frontier_tidy':
        announce(request, action, 'Many small payments lie at the address of the town, so some were put together first. Press the button again after the next block.')
    elif action:
        announce(request, action, f'What {land.title} holds is on its way to the shared address.')
    return redirect('frontier_manage_land', land.pk)


# ---------- Towns of others ----------

def kept_towns():
    """For the page of all towns: those that this site guards, and those that it could."""
    kept = list(Keeping.objects.filter(network_mode=site_network()))
    known = {(one.site, one.town) for one in kept}
    places = _places([one.site for one in kept])
    others = shared_games.open_elsewhere().filter(kind=SharedGame.FRONTIER)[:shared_games.SHOWN] if relays.is_configured() else ()
    return {
        'kept': [{'keeping': one, 'code': code(one.site), 'url': places.get(one.site, '')} for one in kept],
        'could_keep': [{'game': one, 'code': code(one.site)} for one in others if (one.site, one.number) not in known],
        'own_code': code(guards.own_site()) if relays.is_configured() else '',
    }


@admins_only
@require_POST
@chain_view
def offer(request):
    game = get_object_or_404(shared_games.open_elsewhere().filter(kind=SharedGame.FRONTIER), pk=request.POST.get('game') if (request.POST.get('game') or '').isdecimal() else 0)
    keeping = attempt(request, guards.offer, site_network(), game.site, game.number)
    if keeping:
        guards.work_soon(at_once=True)
        messages.success(request, (
            f'This site offered to guard {keeping.title}. It now checks all that happened there, which can take a few minutes. '
            'Then the admins of the town can choose it.'
        ))
    return redirect('frontier_manage')


@admins_only
@require_POST
def check_again(request, keeping_id):
    guards.check_again(get_object_or_404(Keeping, pk=keeping_id))
    guards.work_soon(at_once=True)
    messages.success(request, 'This site checks the town again. Look here in a minute.')
    return redirect('frontier_manage')


# ---------- For everybody ----------

def _town(land_id):
    return get_object_or_404(Land.objects.here().filter(status__in=(Land.STATUS_OPEN, Land.STATUS_PAUSED)).select_related('pot'), pk=land_id)


def _public(land):
    until = guards.public_until(land)
    found = land.deeds.order_by('number')
    return found if until is None else found.filter(number__lt=until)


@require_GET
@chain_view
def record(request, land_id):
    """What the record is, who checks it, and the newest of it."""
    land = _town(land_id)
    found = _public(land)
    last = found.last()
    newest = [{'deed': one, 'what': _what(json.loads(one.body))} for one in found.order_by('-number')[:SHOWN_DEEDS]]
    return render(request, 'frontier/record.html', {
        'land': land, 'last': last, 'newest': newest, 'held_back': deeds.last_of(land).number - last.number if last else 0, 'guards': guards_of(land)})


def _what(body):
    name = body['data'].get('do', '') if body['what'] == 'act' else body['what']
    return NAMES.get(body['what']) or name.replace('_', ' ').capitalize()


NAMES = {
    'start': 'The town as it was at first', 'opened': 'The town opened', 'begin': 'The town got ready', 'quibery_rate': 'The Quibery rate changed', 'status': 'Paused, or opened again', 'tick': 'Time passed',
    'join': 'Somebody came to town', 'come_in': 'Something came from a wallet', 'go_out': 'Something left for a wallet',
    'go_again': 'A payment was made once more', 'come_back': 'A payment did not go through', 'quib_coming': 'A quib set out for the town',
    'quib_moves': 'A quib came or left', 'rent_release': 'An owner took a rented quib back from a paused town', 'set_home': 'A player has a new address', 'guarded': 'The coins moved to a shared address',
}


@require_GET
def record_file(request, land_id):
    """One deed a line, as frontier_check reads it."""
    land = _town(land_id)

    def lines():
        for body in _public(land).values_list('body', flat=True).iterator(chunk_size=500):
            yield body + '\n'
    return StreamingHttpResponse(lines(), content_type='application/x-ndjson', headers={'Content-Disposition': f'attachment; filename="town-{land.pk}-record.jsonl"'})
