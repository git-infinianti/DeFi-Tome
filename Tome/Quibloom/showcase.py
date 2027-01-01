"""The page "Evrmore in the quib games": every kind of Evrmore asset, what it is for, and where the games use it.

Anyone can read it. A signed-in player also sees what they hold of each kind, and their keeper's marks (marks.py).
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from Chain import asset_guide
from Chain.chain import NodeUnavailable, ChainError
from Chain.models import ChainAction
from Chain.page import announce, attempt, chain_view
from Clubs import services as clubs
from Listings.dec_views import _can_manage_dec_admin
from User.password_check import password_required

from . import marks

def kind_of(name):
    """The kind in the guide of an asset name, by the pattern of the name alone."""
    if name.endswith('!'):
        return 'owner'
    if name.startswith('#'):
        return 'sub_qualifier' if '/' in name else 'qualifier'
    if name.startswith('$'):
        return 'restricted'
    if '~' in name:
        return 'channel'
    if '#' in name:
        return 'unique'
    return 'sub' if '/' in name else 'main'


def _held(user):
    """What a player holds, by kind: key -> [names], at most 5 each."""
    found = {}
    names = list(clubs.purse(user))
    try:
        names += clubs.badges_on(clubs.badge_addresses(user))
    except ChainError:
        pass
    for name in sorted(set(names)):
        found.setdefault(kind_of(name), []).append(name)
    return {key: names[:5] for key, names in found.items()}


@never_cache
@chain_view
def page(request):
    context = {'rows': asset_guide.rows(), 'can_manage': _can_manage_dec_admin(request.user), 'good_day_hours': int(marks.GOOD_DAY // 3600)}
    user = request.user
    try:
        context['setup'] = marks.setup_state() if context['can_manage'] else None
        if user.is_authenticated:
            context['held'] = _held(user)
            context['marks'] = marks.look(user)
            context['open_actions'] = ChainAction.objects.here().filter(user=user, status__in=ChainAction.OPEN_STATUSES, kind__in=marks.KINDS)
    except NodeUnavailable as exc:
        context['node_problem'] = str(exc)
    except ChainError as exc:  # no wallet, or no Counting House yet
        context['wallet_problem'] = str(exc)
    for row in context['rows']:
        row['held'] = context.get('held', {}).get(row['kind'].key, [])
    return render(request, 'quibloom/assets.html', context)


def _summary(request):
    return {
        'claim': 'Get your keeper\'s mark and pay what Evrmore destroys for it, with the network fee',
        'set_up': 'Make the next part of the keeper\'s marks and pay what Evrmore destroys for it',
    }.get(request.POST.get('do'), 'Keeper\'s marks')


@require_POST
@login_required
@never_cache
@password_required('get a keeper\'s mark', recent_ok=True, summarize=_summary)
def act(request):
    do = request.POST.get('do')
    if do == 'claim':
        action = attempt(request, marks.claim, request.user)
        if action:
            announce(request, action, 'Your keeper\'s mark is on its way, with the proof of your care.')
    elif do == 'set_up' and _can_manage_dec_admin(request.user):
        action = attempt(request, marks.set_up_next, request.user)
        if action:
            announce(request, action, 'The next part of the keeper\'s marks is being made.')
    else:
        messages.error(request, 'Choose what to do.')
    return redirect('quib_assets')
