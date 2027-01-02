from decimal import Decimal, InvalidOperation

from django import template
from Settings.evr_price import display_amount

register = template.Library()


@register.filter
def usd_reference(evr, market):
    """Convert an indicative EVR quote for display only."""
    try:
        rate = market.get('usd_rate')
        value = Decimal(str(evr))
        if rate is None or not value.is_finite() or value < 0:
            return None
        return display_amount(rate * value)
    except (TypeError, AttributeError, InvalidOperation, ValueError):
        return None
