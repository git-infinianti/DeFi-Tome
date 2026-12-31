"""What the game in the browser asks of the site, as JSON.

GET  api/state/                -> the town, see play._state
POST api/act/  {do, key, ...}  -> the same after doing something, with result. key: new for each thing a player does. The same key
                                  again does nothing and gives the same result, for when an answer got lost

A refusal is {ok: false, problem: 'a sentence'} with status 200, so that the game can show it.
"""
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST

from Lucky.api import _problem, json_object

from . import play
from .models import Land
from .turn import TownError


def _land(land_id):
    return get_object_or_404(
        Land.objects.here().filter(status__in=(Land.STATUS_OPEN, Land.STATUS_PAUSED)).select_related('pot'), pk=land_id,
    )


@require_GET
@never_cache
def state(request, land_id):
    return JsonResponse({'ok': True, **play.look(_land(land_id), request.user)})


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
        return JsonResponse({'ok': True, **play.act(_land(land_id), request.user, data['do'], data)})
    except TownError as exc:
        return JsonResponse({'ok': False, 'problem': str(exc)})
