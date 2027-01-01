"""What the game in the browser asks of the site, as JSON.

GET  api/state/                -> the town, see play._state
GET  api/economy/              -> the economy of the town in figures, for anybody and other copies (economy.py). Only reads
POST api/act/  {do, key, ...}  -> the same after doing something, with result. key: new for each thing a player does. The same key
                                  again does nothing and gives the same result, for when an answer got lost

A refusal is {ok: false, problem: 'a sentence'} with status 200, so that the game can show it.
"""
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST

from API.limits import rate_limited
from Lucky.api import _problem, json_object
from Lucky.guests import require_here
from Chain.chain import ChainError

from . import economy as economies, play
from .models import Land
from .turn import TownError

VISITORS_SHARE = 5  # seconds


def _land(land_id):
    return get_object_or_404(
        Land.objects.here().filter(status__in=(Land.STATUS_OPEN, Land.STATUS_PAUSED)).select_related('pot'), pk=land_id,
    )


@require_GET
@never_cache
def state(request, land_id):
    land = _land(land_id)
    if request.user.is_authenticated:
        return JsonResponse({'ok': True, **play.look(land, request.user)})
    # Looking lets time catch up, which takes the write lock of the site. Visitors share one look for a few seconds.
    key = f'frontier-look-{land.pk}'
    shown = cache.get(key)
    if shown is None:
        shown = play.look(land)
        cache.set(key, shown, VISITORS_SHARE)
    return JsonResponse({'ok': True, **shown})


@require_POST
@never_cache
@csrf_protect
def act(request, land_id):
    if not request.user.is_authenticated:
        return _problem(401, 'Please sign in to play.')
    data = json_object(request)
    if data is None or not isinstance(data.get('do'), str):
        return _problem(400, 'The game sent something the site cannot read. Please reload the page.')
    try:
        require_here(request.user)
        return JsonResponse({'ok': True, **play.act(_land(land_id), request.user, data['do'], data)})
    except (TownError, ChainError) as exc:
        return JsonResponse({'ok': False, 'problem': str(exc)})


@require_GET
@rate_limited('frontier-economy', 'API_PUBLIC_REQUESTS_PER_MINUTE')
def economy(request, land_id):
    """The figures of the economy dashboard. Nobody needs to sign in, and looking changes nothing in the town."""
    response = JsonResponse({'ok': True, **economies.figures(_land(land_id))})
    response['Access-Control-Allow-Origin'] = '*'
    return response
