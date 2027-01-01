from decimal import ROUND_HALF_UP, Decimal

from django import template

from Frontier import specialty
from Frontier.models import COIN, Land
from User.templatetags.site_tags import amount

register = template.Library()


@register.simple_tag
def towns_elsewhere():
    """The open towns of other copies of DeFi Tome."""
    from Casino import shared_games
    from Casino.models import SharedGame
    towns = list(shared_games.open_elsewhere().filter(kind=SharedGame.FRONTIER)[:shared_games.SHOWN])
    for one in towns:
        said = shared_games.specialty_of(one)
        one.specialty = specialty.line(said['rich_name'], said['poor_name']) if said else ''
    return towns


@register.simple_tag
def open_towns():
    """The towns that people can play in now."""
    lands = list(Land.objects.here().filter(status=Land.STATUS_OPEN).prefetch_related('ware_set'))
    for land in lands:
        land.coin_name, land.has_helper = land.wares[COIN].name, bool(land.rules['helper_power']) and not land.rules['start_grown']
        land.starts_grown = land.rules['start_grown']
        land.specialty = specialty.words(land.rules, {unit: ware.name for unit, ware in land.wares.items()})
    return lands


@register.simple_tag
def town_coins(towns):
    """The coins of these towns, for the list of what can be traded for bitcoin."""
    return [land.wares[COIN].asset for land in towns]


@register.filter
def roughly(value):
    """An amount to read, not to pay: 2 decimal places, and none when there is nothing behind the point."""
    rounded = Decimal(value).quantize(Decimal('0.01'), ROUND_HALF_UP)
    # Less than that is still not nothing.
    return amount(rounded if rounded or not value else value)


@register.filter
def figure(value):
    """A number to read on the economy page: about 4 significant digits, whole above 1000. Nothing stays nothing."""
    if value is None or value == '':
        return '–'
    number = Decimal(str(value))
    if not number:
        return '0'
    places = min(8, max(0, 3 - number.adjusted())) if abs(number) < 1000 else 0
    return amount(number.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP))


@register.filter
def signed(value):
    """A change in percent with its sign, such as +1.25% or -3%."""
    if value is None:
        return '–'
    number = Decimal(str(value))
    return f'{"+" if number > 0 else ""}{amount(number)}%'


@register.inclusion_tag('frontier/_lobby.html')
def frontier_lobby(towns, can_manage=False):
    """The open towns here and on other copies, for the arcade lobby."""
    return {'towns': towns, 'can_manage': can_manage, 'elsewhere': towns_elsewhere()}
