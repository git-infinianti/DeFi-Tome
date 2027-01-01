"""
Limits on the API, so that a stranger can't flood the node through it.

Each visitor may ask a set number of questions a minute, and a question may
ask for a page of at most MAX_PAGE results. What went wrong on the node stays
in the log; visitors see a plain message.
"""
import ipaddress
import logging
import time
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse

logger = logging.getLogger(__name__)

MAX_PAGE = 100
MAX_NAME_LENGTH = 100
NODE_TROUBLE = 'The node could not answer this. Try again later.'


class BadQuery(ValueError):
    """A query parameter the API won't pass on to the node. Its text is safe to show."""


def visitor(request):
    """The visitor's own address, also behind the Cloudflare tunnel, which runs on the same computer."""
    seen = request.META.get('REMOTE_ADDR', '')
    try:
        if ipaddress.ip_address(seen).is_loopback:
            return request.META.get('HTTP_CF_CONNECTING_IP', seen)[:45]
    except ValueError:
        pass
    return seen


def _too_often(bucket, who, per_minute):
    key = f'api-limit:{bucket}:{who}:{int(time.time() // 60)}'
    cache.add(key, 0, 90)
    try:
        return cache.incr(key) > per_minute
    except ValueError:
        return False


def rate_limited(bucket, setting):
    """
    Refuse a visitor who has asked more than the number of questions a minute
    in the named setting. All views with the same bucket share one count.
    """
    def decorate(view):
        @wraps(view)
        def limited(request, *args, **kwargs):
            per_minute = getattr(settings, setting)
            if per_minute and _too_often(bucket, visitor(request), per_minute):
                response = JsonResponse({
                    'success': False,
                    'error': f'Too many requests. The limit is {per_minute} a minute.',
                }, status=429)
                response['Retry-After'] = '60'
                return response
            return view(request, *args, **kwargs)
        return limited
    return decorate


def whole_number(request, name, default=None, lowest=0, highest=None):
    """A whole-number query parameter, or default when it's left out."""
    text = request.GET.get(name)
    if text is None or text == '':
        return default
    try:
        number = int(text)
    except ValueError:
        raise BadQuery(f'{name} must be a whole number.')
    if number < lowest or (highest is not None and number > highest):
        span = f'from {lowest} to {highest}' if highest is not None else f'{lowest} or more'
        raise BadQuery(f'{name} must be {span}.')
    return number


def short_name(value, name):
    if len(value) > MAX_NAME_LENGTH:
        raise BadQuery(f'{name} can be at most {MAX_NAME_LENGTH} characters long.')
    return value


def bad_query(problem):
    return JsonResponse({'success': False, 'error': str(problem)}, status=400)


def node_trouble(view_name):
    """Log what went wrong on the node, and tell the visitor only that it did."""
    logger.exception('The API view %s could not get an answer from the node.', view_name)
    return JsonResponse({'success': False, 'error': NODE_TROUBLE}, status=500)
