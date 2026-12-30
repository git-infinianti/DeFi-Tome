import time
from urllib.parse import urlencode

from django import template
from django.urls import reverse
from django.utils.html import format_html

from Explorer import chain, names
from Listings.templatetags.market_tags import asset_label
from User.templatetags.site_tags import amount

register = template.Library()


@register.simple_tag(takes_context=True)
def look(context, page, *args, **query):
    """The address of an explorer page, staying on the network that is looked at."""
    answer = reverse(page, args=args) + (context.get('network_query') or '')
    query = {key: value for key, value in query.items() if value}
    if query:
        answer += ('&' if '?' in answer else '?') + urlencode(query)
    return answer


@register.simple_tag(takes_context=True)
def page_link(context, number, name='page'):
    """This page again, with everything chosen on it, at another page number."""
    query = context['request'].GET.copy()
    query[name] = number
    return f'?{query.urlencode()}'


@register.filter
def sats(value):
    """A whole number of the smallest unit, as coins: 150000000 -> 1.5."""
    return amount(chain.to_coins(value or 0))


@register.simple_tag(takes_context=True)
def coins(context, coin, value, signed=False):
    """An amount with the name of its coin, which leads to the page about that coin."""
    sign = ('+' if value > 0 else '\u2212' if value < 0 else '') if signed else ''
    number = f'{sign}{sats(abs(value))}'
    if coin == 'EVR':
        return format_html('<span class="coins">{} EVR</span>', number)
    return format_html(
        '<span class="coins">{} <a href="{}">{}</a></span>', number, look(context, 'explorer_asset_detail', coin), asset_label(coin),
    )


@register.simple_tag(takes_context=True)
def address(context, value, full=False):
    """An address as a link. The visitor's own ones say so."""
    if not value:
        return ''
    own = format_html(' <span class="badge">{}</span>', 'You') if value in (context.get('own_addresses') or ()) else ''
    return format_html(
        '<a class="ref" href="{}" title="{}">{}</a>{}',
        look(context, 'explorer_address', value), value, value if full else names.short(value), own,
    )


@register.filter
def size(value):
    return abs(value)


@register.filter
def short(value):
    return names.short(value)


@register.filter
def kind(name):
    return names.kind_of(name)


@register.filter
def ago(moment):
    """3 minutes ago. Block times can be a little ahead of the clock."""
    if not moment:
        return ''
    seconds = int(time.time()) - int(moment)
    if seconds < 60:
        return 'just now'
    for size, unit in ((31536000, 'year'), (2592000, 'month'), (86400, 'day'), (3600, 'hour'), (60, 'minute')):
        if seconds >= size:
            count = seconds // size
            return f'{count} {unit}{"" if count == 1 else "s"} ago'
    return 'just now'


@register.filter
def hashrate(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 'Not known'
    for unit in ('H/s', 'kH/s', 'MH/s', 'GH/s', 'TH/s'):
        if value < 1000:
            return f'{value:,.1f}'.removesuffix('.0') + f' {unit}'
        value /= 1000
    return f'{value:,.1f} PH/s'


@register.filter
def difficulty(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 'Not known'
    return f'{value:,.2f}' if value >= 0.01 or value == 0 else f'{value:.2g}'
