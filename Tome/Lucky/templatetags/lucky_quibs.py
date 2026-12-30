from django import template

from Lucky import quib_link

register = template.Library()


@register.inclusion_tag('lucky/_quib.html')
def lucky_quib(house, user):
    """The player's quib on the floor of a casino, with the chips that it brings today. Nothing for a visitor."""
    if not user.is_authenticated:
        return {}
    return {'house': house, 'shown': quib_link.chips_today(house, user)}


@register.inclusion_tag('lucky/_quib_casino.html')
def lucky_casino(garden, user):
    """The way from a Quibloom game to a casino. Nothing without a casino, or during a break from betting."""
    house = quib_link.casino_for(garden)
    if house is None or not user.is_authenticated or quib_link.is_on_break(user):
        return {}
    return {
        'house': house, 'garden': garden, 'shares_coin': house.coin == garden.coin, 'pool': quib_link.way_between(house, garden),
        'today': quib_link.chips_today(house, user) if house.garden_id == garden.pk else None,
    }
