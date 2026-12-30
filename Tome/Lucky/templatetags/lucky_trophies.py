from django import template

from Lucky import trophies
from Lucky.models import House, Trophy

register = template.Library()

ON_A_SHELF = 6


@register.inclusion_tag('lucky/_trophy_shelf.html')
def trophies_of(user):
    """What a player won in the casinos, as a small shelf. Nothing at all for somebody without trophies."""
    if not getattr(user, 'is_authenticated', False):
        return {'shelf': []}
    won = Trophy.objects.filter(seat__user=user, house__in=House.objects.here()).select_related('house', 'round')
    return {
        'shelf': [{'trophy': one, 'level': trophies.LEVELS[one.level]} for one in won.order_by('-level', '-id')[:ON_A_SHELF]],
        'more': max(0, won.count() - ON_A_SHELF),
    }
