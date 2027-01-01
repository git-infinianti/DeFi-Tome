from django import template

from Casino.models import SharedGame
from Exchange import fees
from Exchange.models import Company, Notice
from Practice.chain import EVR

register = template.Library()


@register.simple_tag
def open_companies():
    """The companies that people can invest in now."""
    return list(Company.objects.here().filter(status=Company.OPEN))


@register.inclusion_tag('exchange/_lobby.html')
def exchange_lobby(companies):
    """Quib Exchange in the arcade lobby."""
    from Casino import shared_games
    return {'companies': companies, 'elsewhere': shared_games.open_elsewhere().filter(kind=SharedGame.EXCHANGE).count()}


@register.inclusion_tag('exchange/_market.html')
def company_of_market(pair, is_here):
    """The company behind the coin of a market, on the page of the market. Trades with other sites have no fee."""
    return {'company': fees.company_of(pair) if pair and is_here and pair.quote_token == EVR else None}


@register.inclusion_tag('exchange/_notices.html', takes_context=True)
def exchange_notices(context):
    """What somebody has to know about their companies, on every page until they close it."""
    request = context.get('request')
    user = getattr(request, 'user', None)
    found = Notice.objects.filter(user=user, seen_at=None).select_related('company')[:3] if user and user.is_authenticated else ()
    return {'notices': found, 'csrf_token': context.get('csrf_token')}
