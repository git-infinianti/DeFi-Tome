"""The Quibery's pages: the page with the Godot game (games/quibery) in it, what the game asks, the seal and the record.

GET  api/state/                 -> the vault, see play.look
POST api/act/  {do, key, ...}   -> the same after doing something, with result. See play.act
GET  record/                    -> the player's whole record as JSON, to check or replay elsewhere
GET/POST seal/                  -> make the seal of a rank, with the password, like every transaction
"""
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from Chain.chain import ChainError
from Chain.page import announce, attempt, chain_page, chain_view
from Lucky.api import _problem, json_object
from Lucky.guests import require_here
from Tome.rpc_client import get_current_network_mode
from User.password_check import password_required

from . import play, record, rules, seals


@require_GET
@never_cache
@chain_view
def page(request):
    return render(request, 'quibery/app.html', {})


@require_GET
@never_cache
@ensure_csrf_cookie
@xframe_options_sameorigin
def frame(request):
    """The game itself. It also works on its own, over the whole screen."""
    urls = {'state': reverse('quibery_state'), 'act': reverse('quibery_act')}
    return render(request, 'quibery/frame.html', {'site': {'urls': urls, 'at': request.GET.get('at', '')[:20]}})


@require_GET
@never_cache
def state(request):
    try:
        return JsonResponse({'ok': True, **play.look(request.user)})
    except ChainError as exc:
        return JsonResponse({'ok': False, 'problem': str(exc)})


@require_POST
@never_cache
@csrf_protect
def act(request):
    if not request.user.is_authenticated:
        return _problem(401, 'Please sign in to play.')
    data = json_object(request)
    if data is None or not isinstance(data.get('do'), str):
        return _problem(400, 'The game sent something the site cannot read. Please reload the page.')
    try:
        require_here(request.user)
        return JsonResponse({'ok': True, **play.act(request.user, data['do'], data)})
    except ChainError as exc:
        return JsonResponse({'ok': False, 'problem': str(exc)})


@login_required
@require_GET
@never_cache
def record_json(request):
    vault = record.open_vault(request.user, get_current_network_mode())
    return JsonResponse({'rules': rules.RULES, 'head': vault.head, 'entries': record.export(vault)})


def _is_confirm(request):
    return request.POST.get('step') == 'confirm'


@login_required
@password_required('make your Quibery seal', recent_ok=True, when=_is_confirm)
@chain_view
def seal(request):
    vault = record.open_vault(request.user, get_current_network_mode())
    if request.method == 'POST' and _is_confirm(request):
        action = attempt(request, seals.make, request.user, vault)
        if action:
            announce(request, action, 'Your Quibery seal is being made.')
            return redirect('quibery')
    state = record.replay(vault)
    return chain_page(request, 'quibery/seal.html', lambda: {
        'rank': state.rank, 'state': state, 'cost': f'{seals.COST.normalize():f}',
        'has_seal': state.rank.number in state.seals, 'pending': seals.pending(vault).first(),
    })
