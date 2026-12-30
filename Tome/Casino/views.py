from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .leaderboard import casino_board, dealer_board, holdem_board
from .limits import (
    BREAKS,
    format_evr,
    format_time,
    limits_for,
    parse_cap,
    set_daily_cap,
    set_hidden,
    take_break,
)
from .stats import casino_stats, dealer_stats, holdem_stats, recent_history


def _back_to_limits():
    return redirect(f"{reverse('casino_stats')}#limits")


@login_required
@require_GET
def stats(request):
    return render(request, 'casino/stats.html', {
        'casino': casino_stats(request.user),
        'dealer': dealer_stats(request.user),
        'holdem': holdem_stats(request.user),
        'history': recent_history(request.user),
        'limits': limits_for(request.user),
        'breaks': [(key, label) for key, (label, _length) in BREAKS.items()],
    })


@login_required
@require_GET
def leaderboard(request):
    period = 'all' if request.GET.get('period') == 'all' else 'week'
    return render(request, 'casino/leaderboard.html', {
        'period': period,
        'casino': casino_board(period),
        'dealer': dealer_board(period),
        'holdem': holdem_board(period),
        'hidden': limits_for(request.user)['hidden'],
    })


@login_required
@require_POST
def save_limit(request):
    try:
        cap = None if request.POST.get('remove') else parse_cap(request.POST.get('cap'))
        if cap is None and not request.POST.get('remove'):
            raise ValueError('Enter how much EVR you want to spend at most.')
        starts_at = set_daily_cap(request.user, cap)
    except ValueError as exc:
        messages.error(request, str(exc))
        return _back_to_limits()
    if starts_at:
        messages.info(request, f'Your current limit stays until {format_time(starts_at)}. Then the change starts.')
    elif cap is None:
        messages.success(request, 'You have no daily limit.')
    else:
        messages.success(request, f'Your limit is now {format_evr(cap)} EVR in any 24 hours.')
    return _back_to_limits()


@login_required
@require_POST
def start_break(request):
    try:
        until = take_break(request.user, request.POST.get('length'))
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f'Your break has started. You can bet again on {format_time(until)}.')
    return _back_to_limits()


@login_required
@require_POST
def set_visibility(request):
    hidden = request.POST.get('hidden') == '1'
    set_hidden(request.user, hidden)
    messages.success(
        request,
        'You no longer appear on the leaderboard or in its Discord posts.' if hidden
        else 'You can appear on the leaderboard again.',
    )
    return redirect('casino_leaderboard')
