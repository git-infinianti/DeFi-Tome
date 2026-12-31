"""Pages for clubs, whose members have a badge, and for coins that only some people can hold."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render

from Practice import elsewhere
from Practice.chain import (
    EVR,
    ISSUE_COSTS,
    TAG_COST,
    NodeUnavailable,
    PracticeError,
    to_amount,
    user_addresses,
)
from Practice.models import ChainAction
from Practice.page import announce, attempt, practice_view
from User.password_check import password_required

from . import services, sharing
from .forms import ClubForm
from .models import Club, JoinRequest

KINDS = ('badge_new', 'badge_give', 'badge_take', 'club_join', 'club_leave', 'coin_change', 'coin_freeze')


def _page(request, template, load, **context):
    """Render a page. When the node does not answer, it is shown without what load() returns, and says so."""
    if request.user.is_authenticated:
        context |= {
            'open_actions': ChainAction.objects.here().filter(
                user=request.user, status__in=ChainAction.OPEN_STATUSES, kind__in=KINDS,
            ),
            'outside_requests': [
                item for item in elsewhere.requests_to_show(request.user) if item.kind.startswith('club_')
            ],
        }
    try:
        context |= load()
    except NodeUnavailable as exc:
        context['node_problem'] = str(exc)
    return render(request, template, context)


def _club_or_404(ref):
    try:
        return sharing.find_club(ref)
    except PracticeError as exc:
        raise Http404 from exc


def _costs():
    return {
        'badge_cost': to_amount(ISSUE_COSTS['qualifier'][1]), 'level_cost': to_amount(ISSUE_COSTS['sub_qualifier'][1]),
        'tag_cost': to_amount(TAG_COST),
    }


# ---------- Clubs ----------

@practice_view
def home(request):
    def load():
        user = request.user
        mine = services.badges_on(user_addresses(user)) if user.is_authenticated else []
        roots = {name.partition('/')[0] for name in mine}
        clubs = [*Club.objects.here().select_related('action'), *sharing.clubs_elsewhere()]
        context = {
            'my_badges': [{'name': name, 'club': next((club for club in clubs if club.badge == name.partition('/')[0]), None)} for name in mine],
            'clubs': [
                club for club in clubs if club.badge not in roots and club.joining != Club.CLOSED
                and not (club.action and club.action.status != ChainAction.STATUS_CONFIRMED)
            ],
            'own_clubs': [
                {'club': club, 'waiting': club.requests.filter(status=JoinRequest.WAITING).count()}
                for club in Club.objects.here().filter(owner=user)
            ] if user.is_authenticated else [],
            **_costs(),
        }
        if typed := request.GET.get('address', '').strip():
            context['typed'] = typed
            try:
                context['looked_up'] = services.badges_on([services.read_address(typed)])
            except NodeUnavailable:
                raise
            except PracticeError as exc:
                context['address_problem'] = str(exc)
        return context
    return _page(request, 'clubs/home.html', load)


def _summarize_new(request):
    if request.POST.get('badge'):
        return f'Open a page for the badge {request.POST["badge"]}'
    return f'Make the badge #{request.POST.get("name", "").lstrip("#").upper()} for {ISSUE_COSTS["qualifier"][1] // 10 ** 8} EVR'


@login_required
@password_required('open a club', recent_ok=True, summarize=_summarize_new)
@practice_view
def new(request):
    """Make a club: a new badge, or a page for one that is in the wallet already."""
    form = ClubForm(request.POST or None, initial={'joining': Club.OPEN, 'price': 0})
    if request.method == 'POST' and form.is_valid():
        badge, terms = request.POST.get('badge', ''), form.cleaned_data
        if badge:
            club = attempt(request, services.open_club, request.user, badge, **terms)
            if club:
                messages.success(request, f'{club.title} is open.')
                return redirect('club', club.pk)
        else:
            made = attempt(request, services.start_club, request.user, request.POST.get('name', ''), **terms)
            if made:
                announce(request, made[1], f'The badge {made[0]} is being made.')
                return redirect('club', Club.objects.here().get(badge=made[0]).pk)

    def load():
        taken = set(Club.objects.here().values_list('badge', flat=True))
        held = services.purse(request.user)
        return {
            'badges': sorted(name for name in held if name.startswith('#') and '/' not in name and name not in taken),
            'evr': held.get(EVR, Decimal(0)),
        }
    return _page(request, 'clubs/new.html', lambda: {'form': form, 'typed': request.POST, **_costs(), **load()})


def _summarize_club(request):
    return {'join': 'Join this club and pay what the page says', 'leave': 'Give up your badge of this club'}.get(request.POST.get('do'), '')


@practice_view
@password_required(
    'change your badge', recent_ok=True, when=lambda request: request.user.is_authenticated and request.POST.get('do') in ('join', 'leave'),
    summarize=_summarize_club,
)
def club(request, ref):
    found = _club_or_404(ref)
    user = request.user
    if request.method == 'POST':
        if not user.is_authenticated:
            return redirect('login')
        attempt(request, _club_action, request, found)
        return redirect('club', ref)

    def load():
        members = services.members(found.badge)
        addresses = user_addresses(user) if user.is_authenticated else []
        mine = [name for name in services.badges_on(addresses) if name.partition('/')[0] == found.badge]
        targets = services.badge_addresses(user) if addresses else []
        missing = [address for address in targets if found.badge not in members.get(address, ())]
        return {
            'members': [{'address': address, 'badges': names} for address, names in list(members.items())[:services.SHOWN_MEMBERS]],
            'member_count': len(members), 'mine': mine, 'has_wallet': bool(addresses),
            'is_in': found.badge in mine, 'coins': services.coins_for(found.badge),
            'levels': services.levels(found.badge),
            'join_cost': services.join_cost(found, missing) if missing else None,
            'badge_part': to_amount(TAG_COST * len(missing)),
            'asked': not found.elsewhere and targets and found.requests.filter(
                address=targets[0], status=JoinRequest.WAITING,
            ).exists(),
        }
    return _page(request, 'clubs/club.html', lambda: {
        'club': found, 'is_ready': not (found.action and found.action.status != ChainAction.STATUS_CONFIRMED),
        'is_owner': not found.elsewhere and user.is_authenticated and found.owner_id == user.pk, **_costs(), **load(),
    })


def _club_action(request, club):
    user, do = request.user, request.POST.get('do')
    addresses = services.badge_addresses(user)
    if do == 'join':
        try:
            price = Decimal(request.POST.get('price', ''))
        except InvalidOperation as exc:
            raise PracticeError('Look at the price first, then join.') from exc
        if club.elsewhere:
            if price != club.price:
                raise PracticeError('The price has changed. Look again and retry.')
            action = sharing.join_there(user, club, addresses)
        else:
            action = services.join(user, club, addresses, price)
        announce(request, action, f'You are joining {club.title}.')
    elif do == 'leave':
        if club.elsewhere:
            action = sharing.leave_there(user, club, addresses)
        else:
            action = services.leave(user, club, addresses)
        announce(request, action, f'You are leaving {club.title}.')
    elif do == 'ask':
        note = sharing.clean_note(request.POST.get('note', ''))
        if club.elsewhere:
            sharing.ask_there(club, addresses, note)
        else:
            services.ask_to_join(club, addresses, note, user=user)
        messages.success(request, f'You asked to join {club.title}. The badge arrives in your wallet when the owner says yes.')


def _summarize_manage(request):
    post = request.POST
    return {
        'accept': 'Accept this person and give them the badge',
        'give': f'Give the badge {post.get("badge", "")} to {post.get("address", "")}',
        'take': f'Take the badge {post.get("badge", "")} back from {post.get("address", "")}',
        'level': f'Make a new badge under this one, for {ISSUE_COSTS["sub_qualifier"][1] // 10 ** 8} EVR',
    }.get(post.get('do'), 'Change how people join this club')


@login_required
@password_required('change this club', recent_ok=True, summarize=_summarize_manage)
@practice_view
def manage(request, ref):
    """For the owner of a club: who gets the badge, and what the page says."""
    found = _club_or_404(ref)
    if found.elsewhere or found.owner_id != request.user.pk:
        raise Http404
    form = ClubForm(instance=found)
    if request.method == 'POST':
        if request.POST.get('do') == 'save':
            form = ClubForm(request.POST, instance=found)
            if form.is_valid():
                form.save()
                messages.success(request, 'Saved.')
                return redirect('club_manage', ref)
        else:
            attempt(request, _manage_action, request, found)
            return redirect('club_manage', ref)

    def load():
        members = services.members(found.badge)
        waiting = [
            {'request': item, 'badges': services.badges_on([item.address])}
            for item in found.requests.filter(status=JoinRequest.WAITING)[:50]
        ]
        held = services.purse(request.user)
        services.follow_badge(found)
        return {
            'waiting': waiting, 'levels': services.levels(found.badge), 'member_count': len(members),
            'members': [{'address': address, 'badges': names} for address, names in list(members.items())[:services.SHOWN_MEMBERS]],
            'badges': [name for name in [found.badge, *services.levels(found.badge)] if name in held],
        }
    return _page(request, 'clubs/manage.html', lambda: {
        'club': found, 'form': form, 'is_ready': not (found.action and found.action.status != ChainAction.STATUS_CONFIRMED),
        **_costs(), **load(),
    })


def _manage_action(request, club):
    user, do, post = request.user, request.POST.get('do'), request.POST
    if do in ('accept', 'decline'):
        number = post.get('request', '')
        asked = club.requests.filter(pk=number if number.isdecimal() else 0, status=JoinRequest.WAITING).first()
        if asked is None:
            raise PracticeError('That request was answered already.')
        action = services.answer(user, asked, is_yes=do == 'accept')
        if action:
            announce(request, action, 'The badge is on its way to them.')
        else:
            messages.success(request, 'Accepted. They have the badge already.' if do == 'accept' else 'Declined.')
        return
    if do == 'level':
        name, action = services.new_badge(user, post.get('name', ''), club.title, club.about, under=club.badge)
        announce(request, action, f'The badge {name} is being made.')
        return
    badge = post.get('badge', '')
    if badge.partition('/')[0] != club.badge:
        raise PracticeError('That badge does not belong to this club.')
    address = services.read_address(post.get('address'))
    if do == 'give':
        announce(request, services.give(user, badge, [address]), 'The badge is on its way.')
    elif do == 'take':
        announce(request, services.take_back(user, badge, [address]), 'The badge is being taken back.')


# ---------- Members-only coins ----------

@practice_view
def coins(request):
    def load():
        rules = services.coin_rules()
        own = services.own_coins(request.user) if request.user.is_authenticated else []
        mine = services.badges_on(user_addresses(request.user)) if request.user.is_authenticated else []
        shown = [{
            'name': name, 'who': services.holder_rules.describe_rule(rule), 'is_own': name in own,
            'allowed': services.holder_rules.rule_allows(rule, mine) if request.user.is_authenticated else None,
        } for name, rule in rules.items()]
        return {'own': [item for item in shown if item['is_own']], 'others': [item for item in shown if not item['is_own']]}
    return _page(request, 'clubs/coins.html', load)


def _summarize_coin(request):
    post = request.POST
    return {
        'freeze': f'Freeze this coin at {post.get("address", "")}', 'unfreeze': f'Unfreeze this coin at {post.get("address", "")}',
        'pause': 'Stop everybody from sending this coin', 'resume': 'Let people send this coin again',
        'more': f'Make {post.get("amount", "")} more of this coin', 'rule': 'Change who can hold this coin',
    }.get(post.get('do'), '')


@practice_view
@password_required('change this coin', recent_ok=True, when=lambda request: request.user.is_authenticated, summarize=_summarize_coin)
def coin(request, coin):
    """Who can hold a coin. Its creator changes that here, and freezes or makes more."""
    if not coin.startswith('$') or len(coin) > 32:
        raise Http404
    if request.method == 'POST':
        if not request.user.is_authenticated:
            return redirect('login')
        attempt(request, _coin_action, request, coin)
        return redirect('member_coin', coin)

    def load():
        try:
            state = services.coin_state(coin)
        except NodeUnavailable:
            raise
        except PracticeError as exc:
            raise Http404 from exc
        is_own = request.user.is_authenticated and coin in services.own_coins(request.user)
        mine = services.badges_on(user_addresses(request.user)) if request.user.is_authenticated else []
        return {
            **state, 'is_own': is_own, 'allowed': services.holder_rules.rule_allows(state['rule'], mine),
            'choices': services.known_badges(request.user, *state['rule_badges']) if is_own else (),
            'clubs': [club for club in [*Club.objects.here(), *sharing.clubs_elsewhere()] if club.badge in state['rule_badges']],
        }
    return _page(request, 'clubs/coin.html', load, coin=coin)


def _coin_action(request, coin):
    user, post, do = request.user, request.POST, request.POST.get('do')
    if coin not in services.own_coins(user):
        raise PracticeError(f'Only whoever controls {coin} can do that.')
    if do in ('freeze', 'unfreeze'):
        address = services.read_address(post.get('address'))
        action = services.freeze(user, coin, address, end=do == 'unfreeze')
    elif do in ('pause', 'resume'):
        action = services.freeze(user, coin, end=do == 'resume')
    elif do == 'more':
        action = services.make_more(user, coin, post.get('amount'))
    elif do == 'rule':
        badges = post.getlist('badges') if post.get('who') == 'badges' else []
        if post.get('who') == 'badges' and not badges:
            raise PracticeError('Choose at least one badge, or let anyone hold it.')
        action = services.change_rule(user, coin, badges, need_all=post.get('need') == 'all')
    else:
        raise PracticeError('Choose what to do.')
    announce(request, action, f'{action.summary}.')
