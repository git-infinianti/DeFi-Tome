"""What the game in the browser asks of the site, as JSON."""
import json
from functools import wraps

from django.core.exceptions import RequestDataTooBig
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect

from . import game
from .models import Garden

# The longest round has a few thousand taps.
MAX_BODY = 200_000


def _player_view(method):
    """A view of one game for a signed-in player and one HTTP method, never cached. Problems are JSON as well."""
    def decorate(view_func):
        @wraps(view_func)
        def wrapper(request, garden_id):
            if request.method != method:
                response = _problem(405, 'This address cannot be used like that.')
                response['Allow'] = method
                return response
            if not request.user.is_authenticated:
                return _problem(401, 'Please sign in to look after your pet.')
            return view_func(request, get_object_or_404(Garden.objects.here(), pk=garden_id))
        return never_cache(csrf_protect(wrapper))
    return decorate


def _problem(status, message):
    return JsonResponse({'ok': False, 'problem': message, 'events': []}, status=status)


def _json_object(request):
    """The body as a dict, or None when it is anything else."""
    try:
        if len(request.body) > MAX_BODY:
            return None
        body = json.loads(request.body)
    except (ValueError, RecursionError, RequestDataTooBig):
        return None
    return body if isinstance(body, dict) else None


@_player_view('GET')
def state(request, garden):
    events, now = game.visit(garden, request.user)
    return JsonResponse({'ok': True, 'events': events, 'state': now})


@_player_view('POST')
def act(request, garden):
    data = _json_object(request)
    if data is None:
        return _problem(400, 'The game sent something the site cannot read. Please reload the page.')
    problem = ''
    try:
        events, now = game.act(garden, request.user, data.get('action'), data)
    except game.GameError as error:
        problem = str(error)
        events, now = game.visit(garden, request.user)
    answer = {'ok': not problem, 'problem': problem, 'events': events, 'state': now}
    if 'round_result' in now:
        answer['round_result'] = now.pop('round_result')
    return JsonResponse(answer)
