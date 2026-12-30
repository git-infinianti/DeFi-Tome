from django import template

from Lucky import daily, daily_pages
from Lucky.models import House

register = template.Library()


@register.inclusion_tag('lucky/_daily_card.html')
def daily_wheel(house, user):
    """The daily wheel as a card for the floor of a casino. Nothing at all where there is none."""
    stands = daily_pages.standing(house, user, '') if house.status == House.STATUS_OPEN else None
    if stands is None or not stands['wheel'].is_open:
        return {'wheel': None}
    return {**stands, 'pieces': daily_pages.drawing(daily.shown(stands['wheel'], user))}
