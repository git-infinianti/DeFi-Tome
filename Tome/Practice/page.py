"""What every practice page shares: the network, error messages and the notice on top."""
from functools import wraps

from django.contrib import messages
from django.shortcuts import render

from .actions import refresh_actions
from .chain import NodeUnavailable, PracticeError, explain, practice_network
from .issuer import get_issuer
from .models import ChainAction


def practice_view(view):
    """Run a view on the test network, after checking on the visitor's unfinished actions."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        with practice_network():
            if request.method == 'GET' and request.user.is_authenticated:
                refresh_actions(request.user)
            return view(request, *args, **kwargs)
    return wrapped


def practice_page(request, template, load):
    """Render a page whose numbers come from the network.

    load: returns the template context. When the node does not answer, the page is shown
    without it and says so, with node_problem set.
    """
    issuer = get_issuer()
    context = {
        'issuer': issuer,
        'is_ready': bool(issuer and (
            issuer.action is None or issuer.action.status == ChainAction.STATUS_CONFIRMED
        )),
        'open_actions': (
            ChainAction.objects.filter(user=request.user, status__in=ChainAction.OPEN_STATUSES)
            if request.user.is_authenticated else ()
        ),
    }
    try:
        context.update(load())
    except NodeUnavailable as exc:
        context['node_problem'] = str(exc)
    return render(request, template, context)


def attempt(request, function, *args, **kwargs):
    """Run something that may be refused, and tell the visitor why. Returns None if it was."""
    try:
        return function(*args, **kwargs)
    except Exception as exc:
        if not isinstance(exc, PracticeError):
            # A programming error must not look like a refusal by the network.
            from Tome.rpc_client import BroadcastBlockedError, KeyExposureError
            if not isinstance(exc, (BroadcastBlockedError, KeyExposureError)):
                raise
        messages.error(request, explain(exc))
        return None


def announce(request, action, text):
    """Say that a transaction was sent, or that nobody knows yet."""
    if action.status == ChainAction.STATUS_SENDING:
        messages.warning(request, f'{text} The network has not answered yet, so check your history in a few minutes.')
    else:
        messages.success(request, f'{text} It is final after the next block, in about a minute.')
