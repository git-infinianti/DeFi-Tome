"""Badges of guilds: proof on Evrmore itself that an address belongs to somebody in a guild.

A badge is that of a club (Clubs/services.py): a qualifier that its maker puts on addresses. It can't be sold or copied, every site and
wallet can check it, and a members-only coin can ask for it. The leader makes one for the guild or picks one that they have, and so guilds
in several towns can share one. Members collect it themselves and pay for that.

Nothing here changes the town. So none of it is in the record of the town, and the sites that guard it need not know.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache

from Clubs import services as clubs
from Clubs.models import Club
from Lucky.guests import guest_of, require_here
from Chain.actions import perform
from Chain.chain import ISSUE_COSTS, TAG_COST, AtomicTransaction, NodeUnavailable, ChainError, to_amount, user_party
from Chain.models import ChainAction
from Chain.page import announce, attempt, chain_view
from User.password_check import password_required

from .api import _land
from .models import GuildBadge, GuildMember

KINDS = ('badge_new', 'badge_take', 'guild_badge', 'coin_freeze')


# ---------- Who and where ----------

def _member(land, user):
    return GuildMember.objects.select_related('guild', 'settler').filter(settler__land=land, settler__user=user).first()


def _leader(guild):
    return guild.members.select_related('settler__user').get(is_leader=True).settler.user


def _addresses(user):
    """Where somebody's badge goes. That of a guest goes to their own address at home, not to the wallet that this site keeps for them."""
    guest = guest_of(user)
    return [guest.address] if guest else clubs.badge_addresses(user)


def _club(guild):
    """The club whose badge the guild uses, or None. Only while its owner leads the guild: nobody else can hand it out for them."""
    link = GuildBadge.objects.select_related('club__owner', 'club__action').filter(guild=guild).first()
    return link.club if link and link.club.owner_id == _leader(guild).pk else None


def _is_ready(club):
    return club.action is None or club.action.status == ChainAction.STATUS_CONFIRMED


def _strays(guild, holders):
    """Addresses with the badge that belong to nobody in the guild now."""
    known = set()
    for member in guild.members.select_related('settler__user'):
        try:
            known.update(_addresses(member.settler.user))
        except NodeUnavailable:
            raise
        except ChainError:  # no wallet any more
            continue
    return [address for address in holders if address not in known]


def _own_badges(user):
    return sorted(name for name in clubs.purse(user) if name.startswith('#') and '/' not in name)


# ---------- Doing it ----------

def _need_leader(member):
    if not member.is_leader:
        raise ChainError('Only the leader of the guild can do that.')
    if guest_of(member.settler.user):
        raise ChainError('You are a guest here. Only a leader with an account on this site can choose the badge.')


def _terms(guild):
    return {'title': guild.name, 'about': f'The guild {guild.name} of the town {guild.land.title} in Quib Frontier.', 'joining': Club.CLOSED, 'price': 0}


def choose(member, badge):
    """Use a badge that the leader has. Costs nothing."""
    _need_leader(member)
    user = member.settler.user
    if badge not in _own_badges(user):
        raise ChainError('That badge is not in your wallet.')
    club = Club.objects.here().filter(badge=badge).first() or clubs.open_club(user, badge, **_terms(member.guild))
    if club.owner_id != user.pk:
        raise ChainError('Somebody else has the page of that badge.')
    GuildBadge.objects.update_or_create(guild=member.guild, defaults={'club': club})
    return club


def make(member, name):
    """Make a new badge for the guild. Returns its ChainAction. If the network never takes it, its club and the link go away again."""
    _need_leader(member)
    badge, action = clubs.start_club(member.settler.user, name, **_terms(member.guild))
    GuildBadge.objects.update_or_create(guild=member.guild, defaults={'club': Club.objects.here().get(badge=badge)})
    return action


def collect(member):
    """Put the badge of the guild on a member's address. They pay, and the leader agreed by choosing the badge."""
    user, club = member.settler.user, _club(member.guild)
    require_here(user)
    if club is None or not _is_ready(club):
        raise ChainError('Your guild has no badge yet.')
    missing = clubs.without(club.badge, _addresses(user))
    if not missing:
        raise ChainError('You have the badge already.')
    build = AtomicTransaction(user_party(user))
    build.tag(user_party(club.owner), club.badge, missing)
    return perform(user, 'guild_badge', f'Got the badge {club.badge} of {member.guild.name}', build)


def take_back(member, address):
    """Take the badge from an address that is no longer anybody's in the guild."""
    _need_leader(member)
    club = _club(member.guild)
    if club is None or address not in _strays(member.guild, clubs.members(club.badge)):
        raise ChainError('That address belongs to somebody in your guild, or has no badge.')
    return clubs.take_back(member.settler.user, club.badge, [address])


def _guild_coins(member):
    """The members-only coins that ask for the guild's badge and that its leader controls: those the leader can freeze."""
    club = _club(member.guild)
    if club is None or not _is_ready(club):
        return []
    owned = set(clubs.own_coins(member.settler.user))
    return [coin for coin in clubs.coins_for(club.badge) if coin in owned]


def freeze(member, coin, address, *, end=False):
    """Freeze a coin of the guild at the address of somebody who left, or let it go again. Returns its ChainAction.

    Evrmore lets the owner of a members-only coin freeze it anywhere. Here it is only for addresses that belong to nobody in
    the guild now, so no leader can take away what members hold. Letting an address go again is always allowed.
    """
    _need_leader(member)
    if coin not in _guild_coins(member):
        raise ChainError('That is not a coin of your guild that you control.')
    address = str(address or '').strip()
    if not address:
        raise ChainError('Choose an address.')
    if not end and address not in _strays(member.guild, [address]):
        raise ChainError('That address belongs to somebody in your guild. Only the coins of somebody who left can be frozen.')
    return clubs.freeze(member.settler.user, coin, address, end=end)


# ---------- The page ----------

def _summary(request):
    post = request.POST
    return {
        'make': f'Make the badge #{post.get("name", "").lstrip("#").upper()[:31]} for {to_amount(ISSUE_COSTS["qualifier"][1]):f} EVR, which Evrmore destroys',
        'collect': 'Get the badge of your guild and pay what the page says',
        'take': f'Take the badge back from {post.get("address", "")[:40]}',
        'freeze': f'Freeze {post.get("coin", "")[:32]} at {post.get("address", "")[:40]}',
        'unfreeze': f'Let {post.get("coin", "")[:32]} go again at {post.get("address", "")[:40]}',
    }.get(post.get('do'), 'Use this badge for your guild')


@login_required
@never_cache
@password_required('change the badge', recent_ok=True, summarize=_summary)
@chain_view
def page(request, land_id):
    land = _land(land_id)
    member = _member(land, request.user)
    if request.method == 'POST':
        if member is None:
            raise Http404
        attempt(request, _act, request, member)
        return redirect('frontier_guild', land.pk)
    context = {
        'land': land, 'member': member, 'badge_cost': to_amount(ISSUE_COSTS['qualifier'][1]), 'is_guest': guest_of(request.user) is not None,
        'open_actions': ChainAction.objects.here().filter(user=request.user, status__in=ChainAction.OPEN_STATUSES, kind__in=KINDS),
    }
    if member:
        try:
            context |= _look(member)
        except NodeUnavailable as exc:
            context['node_problem'] = str(exc)
        except ChainError as exc:  # no wallet yet
            context['wallet_problem'] = str(exc)
    return render(request, 'frontier/guild.html', context)


def _look(member):
    guild, user = member.guild, member.settler.user
    club = _club(guild)
    found = {'guild': guild, 'club': club, 'is_ready': bool(club and _is_ready(club))}
    if member.is_leader and not guest_of(user):
        found['badges'] = [name for name in _own_badges(user) if not club or name != club.badge]
    if found['is_ready']:
        holders = clubs.members(club.badge)
        missing = [address for address in _addresses(user) if club.badge not in holders.get(address, ())]
        strays = set(_strays(guild, holders))
        found |= {
            'has_it': not missing, 'cost': to_amount(TAG_COST * len(missing)), 'coins': clubs.coins_for(club.badge), 'count': len(holders),
            'holders': [{'address': one, 'is_stray': one in strays} for one in list(holders)[:clubs.SHOWN_MEMBERS]],
        }
        if member.is_leader and not guest_of(user):
            found['guild_coins'] = _guild_coins(member)
    return found


def _act(request, member):
    do, post = request.POST.get('do'), request.POST
    if do == 'make':
        announce(request, make(member, post.get('name', '')), 'The badge of your guild is being made.')
    elif do == 'choose':
        club = choose(member, post.get('badge', ''))
        messages.success(request, f'{club.badge} is the badge of your guild now.')
    elif do == 'collect':
        announce(request, collect(member), 'Your badge is on its way.')
    elif do == 'take':
        announce(request, take_back(member, post.get('address', '')), 'The badge is being taken back.')
    elif do in ('freeze', 'unfreeze'):
        end = do == 'unfreeze'
        action = freeze(member, post.get('coin', ''), post.get('address', ''), end=end)
        announce(request, action, 'The coin is being let go again at that address.' if end else 'The coin is being frozen at that address.')
    else:
        raise ChainError('Choose what to do.')
