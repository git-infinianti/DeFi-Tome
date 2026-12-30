"""The trophies of a casino: a gallery, a page for each with a check that it is real, and having one made."""
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from Practice.chain import PracticeError
from Practice.models import ChainAction
from Practice.page import announce, attempt, practice_view
from Quibloom.network import evr_name
from Tome.rpc_client import get_current_network_mode
from User.password_check import password_required
from User.templatetags.site_tags import amount

from . import trophies as making, trophy_art
from .games import BY_SLUG
from .models import House, Trophy
from .proof import coins, plain

ON_A_PAGE = 24
KEPT_SECONDS = 24 * 60 * 60


def _all():
    return Trophy.objects.select_related('house', 'seat', 'round__book', 'round__machine__house', 'round__seat__house', 'action')


def _is_mine(request, trophy):
    return request.user.is_authenticated and trophy.seat.user_id == request.user.pk


def _visible(request, trophy_id):
    """A trophy that was made is for everyone. Before that, only its player knows of it."""
    making.settle()
    trophy = get_object_or_404(_all(), pk=trophy_id)
    if trophy.status != Trophy.STATUS_MADE and not _is_mine(request, trophy):
        raise Http404
    return trophy


def _shown(trophy):
    """What the cards in the gallery need."""
    return {'trophy': trophy, 'level': making.LEVELS[trophy.level], 'game': BY_SLUG[trophy.round.game].name}


@require_GET
@practice_view
def trophies(request, house_id):
    house = get_object_or_404(House.objects.here().exclude(status=House.STATUS_FAILED), pk=house_id)
    making.settle()
    page = Paginator(_all().filter(house=house, status=Trophy.STATUS_MADE), ON_A_PAGE).get_page(request.GET.get('page'))
    waiting = []
    if request.user.is_authenticated:
        waiting = _all().filter(house=house, seat__user=request.user).exclude(status=Trophy.STATUS_MADE)
    return render(request, 'lucky/trophies.html', {
        'house': house, 'page': page, 'made': [_shown(one) for one in page], 'waiting': [_shown(one) for one in waiting],
        'making_cost': making.MAKING_COST,
    })


@require_GET
@never_cache
@practice_view
def trophy_page(request, trophy_id):
    trophy = _visible(request, trophy_id)
    house, round, is_mine = trophy.house, trophy.round, _is_mine(request, trophy)
    is_here = house.network_mode == get_current_network_mode()
    context = {
        **_shown(trophy), 'house': house, 'round': round, 'is_mine': is_mine, 'is_here': is_here,
        'staked': plain(coins(round.staked_sats)), 'paid': plain(coins(round.paid_sats)),
        'times': making.facts(trophy)['times'], 'is_revealed': round.book.revealed_at is not None,
    }
    if trophy.status == Trophy.STATUS_MADE:
        context['check'] = _check(trophy)
    elif trophy.status == Trophy.STATUS_WON:
        context.update(is_here and _before_paying(request, trophy) or {})
    return render(request, 'lucky/trophy.html', context)


def _before_paying(request, trophy):
    context = {'why_not': making.why_not_now(trophy), 'cost': None, 'problem': ''}
    try:
        context['cost'] = making.cost(trophy.house, request.user)
    except PracticeError as exc:
        context['problem'] = str(exc)
    return context


def _check(trophy):
    key = f'lucky-trophy-check-{trophy.pk}-{trophy.metadata_cid}'
    check = cache.get(key)
    if check is None:
        try:
            check = making.check_asset(trophy.house, trophy)
        except PracticeError:
            return None
        # A bad answer is looked at again: it may have been the network's.
        if check and check[0] is not False:
            cache.set(key, check, KEPT_SECONDS)
    return check


@require_GET
def trophy_picture(request, trophy_id):
    trophy = _visible(request, trophy_id)
    # Painting takes a moment, and the same trophy never changes.
    data = cache.get_or_set(f'lucky-trophy-picture-{trophy.pk}', lambda: trophy_art.picture(making.facts(trophy)), KEPT_SECONDS)
    response = HttpResponse(data, content_type='image/png')
    response['Cache-Control'] = f'private, max-age={KEPT_SECONDS}'
    return response


def _summary(request):
    trophy = _visible(request, request.resolver_match.kwargs['trophy_id'])
    return f'{trophy.title}: {amount(making.MAKING_COST)} {evr_name()} and a small network fee.'


@login_required
@never_cache
@require_POST
@password_required('have your trophy made', recent_ok=True, summarize=_summary)
def make_trophy(request, trophy_id):
    trophy = _visible(request, trophy_id)
    if trophy.house.network_mode != get_current_network_mode() or not _is_mine(request, trophy):
        raise Http404
    made = attempt(request, making.mint, trophy.house, trophy, request.user)
    if made:
        action = ChainAction.objects.get(pk=made.action_id)
        announce(request, action, 'Your trophy is being made, and will be in your wallet.')
    return redirect('lucky_trophy', trophy.pk)
