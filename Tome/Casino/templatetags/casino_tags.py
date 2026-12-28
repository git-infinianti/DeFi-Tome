from django import template

from Casino.limits import limits_for


register = template.Library()


@register.inclusion_tag('casino/_notice.html', takes_context=True)
def casino_notice(context):
    """A line about the signed-in player's break or limit. Shows nothing when they have neither."""
    user = context['request'].user
    return {'limits': limits_for(user) if user.is_authenticated else None}
