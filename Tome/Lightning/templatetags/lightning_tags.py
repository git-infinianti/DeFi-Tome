from django import template

from Lightning.market import trade_context

register = template.Library()


@register.inclusion_tag('lightning/_trade.html', takes_context=True)
def bitcoin_trade(context, asset, title=''):
    """Buttons to buy and sell a coin or item for bitcoin. Shows nothing when it can't be traded that way.

    With a title it is a panel of its own.
    """
    return {'trade': trade_context(context['request'].user, asset), 'title': title}


@register.inclusion_tag('lightning/_coins.html', takes_context=True)
def bitcoin_coins(context, *groups):
    """The same for the coins of several games, each coin once."""
    names = dict.fromkeys(name for group in groups for name in group if name)
    trades = [trade_context(context['request'].user, name) for name in names]
    return {'trades': [trade for trade in trades if trade]}
