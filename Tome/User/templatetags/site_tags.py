from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from django import template

from User.social_auth import configured_providers


register = template.Library()


@register.filter
def amount(value):
    """Show a coin amount without trailing zeros: 128.50000000 -> 128.5."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return value
    if not number.is_finite():
        return value
    text = f'{number:,.8f}'
    return text.rstrip('0').rstrip('.')


@register.filter
def uses_two_step(user):
    """Whether forms that ask for this account's password should ask for its two-step code too."""
    from User.password_check import two_step_of
    return two_step_of(user) is not None


@register.filter
def unix_time(value):
    """Turn the Unix timestamps returned by a node into a datetime."""
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


@register.simple_tag
def social_providers():
    """The outside accounts people can sign in with on this server."""
    return configured_providers()
