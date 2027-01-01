from django import template

from Lucky import elsewhere, play
from Lucky.manage import ran_empty
from Lucky.models import House
from Lucky.proof import coins

register = template.Library()


@register.simple_tag
def open_casinos():
    """The casinos that people can play in now."""
    return list(House.objects.here().filter(status=House.STATUS_OPEN).select_related('garden'))


def _names(house):
    """Which games there are, slot machines first. Machines are called after what admins named them."""
    machines = play.machines_of(house).filter(status='open').values_list('title', flat=True)
    return list(machines), [game.name for game in play.games_of(house)]


@register.filter
def place(where):
    """Where another copy is, to read."""
    from Lucky import letters
    return letters.place_name(where)


@register.simple_tag
def casinos_elsewhere():
    """Casinos on other copies of this site."""
    return list(elsewhere.open_elsewhere()[:12])


@register.simple_tag
def games_elsewhere():
    """Open games of other copies of DeFi Tome. Their towns and companies are with those of this one."""
    from Casino import shared_games
    from Casino.models import SharedGame
    return list(shared_games.open_elsewhere().exclude(kind__in=(SharedGame.FRONTIER, SharedGame.EXCHANGE))[:shared_games.SHOWN])


@register.simple_tag
def guest_wallets(user):
    """The last payment to each site where someone has a guest wallet."""
    from Lucky import game_elsewhere
    return game_elsewhere.places(user) if user.is_authenticated else []


@register.inclusion_tag('lucky/_lobby.html')
def lucky_lobby(can_manage=False):
    """The casinos of this site, for admins in the arcade lobby. Players find a casino in the night district of its town, so the
    lobby has no door to one. Admins see which town each one is in, and which machines ran empty."""
    if not can_manage:
        return {}
    houses = House.objects.here().filter(status__in=(House.STATUS_OPEN, House.STATUS_PAUSED)).select_related('district__land').order_by('title')
    casinos = []
    for house in houses:
        joined = getattr(house, 'district', None)
        casinos.append({'house': house, 'land': joined.land if joined and joined.is_open else None, 'is_open': house.status == House.STATUS_OPEN})
    return {'casinos': casinos, 'can_manage': True, 'empty': ran_empty(houses)}
