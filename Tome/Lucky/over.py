"""Games on a copy of DeFi Tome that has no address of its own, played through the relays.

A browser can't reach such a copy. So the player's own site (page) asks it for each page and each move over the relays, and
that copy (answer) lets its own pages answer, as if a browser had asked. What a guest may do there, and everything about
money, is what it is for guests who come by themselves: see guests.py and guest_wallet.py.

  the player's side     /arcade/over/<key of the copy>/arcade/...   is what /arcade/... is on that copy
  the side of the game  answer(site, request) -> the answer, as a dict

Neither trusts the other. The copy with the game only opens its games, only for guests, and each of them only for the site that
they came through. The player's site shows nothing of what comes back before clean.py went over it, and pays nothing by itself.
"""
import base64
import binascii
import json
import logging
import re
import secrets
from html import unescape
from io import BytesIO
from urllib.parse import urlencode, urlsplit

from django.contrib.auth.decorators import login_required
from django.contrib.staticfiles import finders
from django.core.handlers.base import BaseHandler
from django.core.handlers.wsgi import WSGIRequest
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_http_methods

from DeFi import calls

from . import clean, guests, letters

logger = logging.getLogger(__name__)

SERVICE = 'arcade'
# What a copy calls itself in the pages it makes for another one. It has no address that anybody could open.
NOWHERE = 'https://copy.invalid'
PATH = re.compile(r'/arcade/(?!quibloom/manage/|frontier/manage/|exchange/|dealer/|admin/|elsewhere/|over/|lucky/manage/)[A-Za-z0-9/._-]{0,200}')
FRAME = re.compile(r'/arcade/(lucky/(?P<house>\d{1,9})/app|quibloom/(?P<garden>\d{1,9})/frame|frontier/(?P<land>\d{1,9})/game)/')
FIELDS = {'method', 'path', 'query', 'type', 'body', 'cookies'}
COOKIES = ('sessionid', 'messages')
FORM, JSON = 'application/x-www-form-urlencoded', 'application/json'
MAX_QUERY, MAX_BODY, MAX_COOKIE = 16_000, 40_000, 6_000
MAX_ANSWER = 180_000
SESSION_KEY = 'arcade_over'
MAX_SITES = 20
CAME_KEY = 'came_over'
PATIENCE = 14  # less than the games wait for an answer


# ---------- The side of the game ----------

class _Request(WSGIRequest):
    """A request that came over the relays. over: the key of the site that it came from."""

    def __init__(self, over, environ):
        super().__init__(environ)
        self.over = over
        # The other site checks that its own page sent the form, and only that site knows the session.
        self._dont_enforce_csrf_checks = True

    def get_host(self):
        return urlsplit(NOWHERE).hostname


_handler = None


def _respond(request):
    global _handler
    if _handler is None:
        handler = BaseHandler()
        handler.load_middleware()
        _handler = handler
    return _handler.get_response(request)


def _is_asked_right(asked):
    if not isinstance(asked, dict) or set(asked) != FIELDS or asked['method'] not in ('GET', 'POST') or asked['type'] not in ('', FORM, JSON):
        return False
    if not all(isinstance(asked[name], str) for name in ('path', 'query', 'body')) or len(asked['query']) > MAX_QUERY or len(asked['body']) > MAX_BODY:
        return False
    if not PATH.fullmatch(asked['path']) or '..' in asked['path'] or '//' in asked['path'] or not asked['query'].isascii() or not asked['query'].isprintable():
        return False
    cookies = asked['cookies']
    return isinstance(cookies, dict) and set(cookies) <= set(COOKIES) and all(
        isinstance(value, str) and len(value) <= MAX_COOKIE and re.fullmatch(r'[\x21-\x7e]*', value) and ';' not in value for value in cookies.values())


@calls.answers(SERVICE)
def answer(site, asked):
    """Let the pages of this copy answer what a player of another one asked. site: the key of that copy, which signed for it."""
    if not _is_asked_right(asked):
        return {'status': 400}
    body = asked['body'].encode()
    request = _Request(site, {
        'REQUEST_METHOD': asked['method'], 'SCRIPT_NAME': '', 'PATH_INFO': asked['path'], 'QUERY_STRING': asked['query'],
        'CONTENT_TYPE': asked['type'], 'CONTENT_LENGTH': str(len(body)), 'wsgi.input': BytesIO(body), 'wsgi.url_scheme': 'https',
        'SERVER_NAME': urlsplit(NOWHERE).hostname, 'SERVER_PORT': '443', 'HTTP_ACCEPT': 'application/json, text/html',
        'HTTP_COOKIE': '; '.join(f'{name}={value}' for name, value in asked['cookies'].items()),
    })
    response = _respond(request)
    told = {'status': response.status_code, 'cookies': {
        name: response.cookies[name].coded_value if response.cookies[name]['max-age'] != 0 else '' for name in COOKIES if name in response.cookies
    }}
    try:
        kind, content = response.headers.get('Content-Type', '').split(';')[0], response.content
    finally:
        response.close()
    if 'Location' in response.headers:
        told['to'] = response.headers['Location']
    elif kind == 'application/json':
        told['json'] = content.decode()
    elif kind == 'image/png':
        told['png'] = base64.b64encode(content).decode()
    elif kind == 'text/html':
        told.update(_page_of(content.decode()))
    if len(json.dumps(told)) > MAX_ANSWER:
        return {'status': 413, 'cookies': told['cookies']}
    return told


def _page_of(text):
    """What a page of ours says, without the header, the menu and the footer that the other site has too."""
    head, _, rest = text.partition('<body')
    main = re.search(r'<main id="content"[^>]*>(.*)</main>', rest, re.S)
    if main is None:
        return {}
    title = re.search(r'<title>(.*?)</title>', head, re.S)
    scripts = re.findall(r'<script src="[^"]*"[^>]*></script>', head)
    return {
        'title': unescape(title[1]).removesuffix(' | DeFi Tome').strip()[:80] if title else '',
        'css': [name for name in re.findall(r'/static/css/([a-z-]+\.css)', head) if clean.STYLE.fullmatch(name)],
        'main': ''.join(scripts) + main[1],
    }


def may_come(request):
    """For GuestMiddleware: whether a request that came over the relays may go on. Nobody signs in to an account that way."""
    site = getattr(request, 'over', None)
    if site is None:
        # A session from over the relays is of no use in a browser.
        return not request.session.get(CAME_KEY)
    if not request.user.is_authenticated:
        return True
    return guests.guest_of(request.user) is not None and request.session.get(CAME_KEY) == site


# ---------- The side of the player ----------

class NoAnswer(Exception):
    """The other copy said nothing in time."""


def _ask(site, asked):
    try:
        return calls.ask(site, SERVICE, asked, timeout=PATIENCE)
    except calls.CallError as exc:
        raise NoAnswer(str(exc)) from exc


def _said_wrong(told):
    return not isinstance(told, dict) or type(told.get('status')) is not int or not isinstance(told.get('cookies', {}), dict)


def _kept(request, site):
    return (request.session.get(SESSION_KEY) or {}).get(site, {})


def _keep(request, site, new):
    """Hold on to the session that the other copy gave this player. It never gets to their browser."""
    kept = _kept(request, site)
    now = {**kept, **{
        name: value for name, value in new.items() if name in COOKIES and isinstance(value, str) and len(value) <= MAX_COOKIE
    }}
    now = {name: value for name, value in now.items() if value}
    if now != kept:
        sites = {key: value for key, value in (request.session.get(SESSION_KEY) or {}).items() if key != site}
        request.session[SESSION_KEY] = {**dict(list(sites.items())[-MAX_SITES + 1:]), site: now}


def _links(request, site):
    origin = letters.clean_url(request.build_absolute_uri('/'), any_scheme=True)
    return clean.Links(letters.door(letters.NOSTR + site), NOWHERE, [origin] if origin else [])


def _wants_json(request):
    return 'application/json' in request.headers.get('Accept', '')


def _trouble(request, site, status, words):
    if _wants_json(request):
        return JsonResponse({'ok': False, 'problem': words}, status=status)
    return render(request, 'lucky/over_trouble.html', {'site': letters.NOSTR + site, 'words': words, 'was_sent': request.method == 'POST'}, status=status)


@login_required
@require_http_methods(['GET', 'POST'])
@never_cache
@csrf_protect
@ensure_csrf_cookie
@xframe_options_sameorigin
def page(request, site, path):
    """One page, picture, answer or form of a copy that only the relays reach."""
    path = f'/{path}'
    if not re.fullmatch('[0-9a-f]{64}', site) or not PATH.fullmatch(path) or '..' in path or '//' in path or guests.guest_of(request.user):
        raise Http404
    links = _links(request, site)
    frame = FRAME.fullmatch(path)
    if frame:
        return _frame(request, site, links, frame)
    is_json = request.content_type == JSON
    if request.method == 'GET':
        kind, body = '', ''
    elif is_json:
        kind = JSON
        try:
            body = request.body.decode()
        except UnicodeDecodeError:
            return HttpResponseBadRequest()
    else:
        # A password of this site is never for another one.
        kind, body = FORM, urlencode([
            (name, value) for name, values in request.POST.lists() for value in values
            if name != 'csrfmiddlewaretoken' and 'password' not in name.lower()
        ])
    if len(body) > MAX_BODY or len(request.META.get('QUERY_STRING', '')) > MAX_QUERY:
        return HttpResponseBadRequest()
    try:
        told = _ask(site, {
            'method': request.method, 'path': path, 'query': request.META.get('QUERY_STRING', ''), 'type': kind, 'body': body,
            'cookies': _kept(request, site),
        })
    except NoAnswer:
        return _trouble(request, site, 504, 'That copy of DeFi Tome doesn\'t answer. It may be off, or the relays are slow right now.')
    if _said_wrong(told):
        return _trouble(request, site, 502, 'That copy of DeFi Tome sent an answer that this site can\'t read.')
    _keep(request, site, told.get('cookies', {}))
    return _show(request, site, links, told)


def _show(request, site, links, told):
    status = told['status'] if told['status'] in (200, 400, 401, 403, 404, 405, 409, 429) else 200 if 200 <= told['status'] < 400 else 502
    if 'to' in told:
        address = links.to(told['to']) if isinstance(told['to'], str) else None
        if not address:
            return _trouble(request, site, 502, 'That copy of DeFi Tome led to a page that can\'t be opened from here.')
        return redirect(address)
    if isinstance(told.get('json'), str):
        try:
            data = clean.clean_data(json.loads(told['json']), links, _token(request))
        except (ValueError, RecursionError):
            return _trouble(request, site, 502, 'That copy of DeFi Tome sent an answer that this site can\'t read.')
        return JsonResponse(data, safe=False, status=status, headers={'X-Content-Type-Options': 'nosniff'})
    if isinstance(told.get('png'), str):
        try:
            picture = base64.b64decode(told['png'], validate=True)
        except (ValueError, binascii.Error):
            picture = b''
        if not picture.startswith(b'\x89PNG\r\n\x1a\n'):
            raise Http404
        return HttpResponse(picture, content_type='image/png', headers={'X-Content-Type-Options': 'nosniff'})
    if isinstance(told.get('main'), str):
        return _page(request, site, links, told, status)
    if told['status'] == 404:
        return _trouble(request, site, 404, 'This isn\'t there any more.')
    return _trouble(request, site, 502, 'That copy of DeFi Tome could not show this page.')


def _token(request):
    from django.middleware.csrf import get_token
    return get_token(request)


def _page(request, site, links, told, status):
    body, scripts = clean.clean_html(told['main'], links, _token(request))
    styles = [name for name in dict.fromkeys(told.get('css') or []) if isinstance(name, str) and clean.STYLE.fullmatch(name) and finders.find(f'css/{name}')]
    text = render_to_string('lucky/over.html', {
        'title': str(told.get('title', ''))[:80], 'site': letters.NOSTR + site, 'body': mark_safe(body), 'styles': styles[:8],  # noqa: S308 (clean.py wrote it)
        'scripts': [name for name in scripts if finders.find(f'js/{name}')][:8],
    }, request)
    # Only the scripts of our own template run, whatever clean.py may have missed.
    nonce, before, after = secrets.token_urlsafe(16), *_around(text, body)
    text = ''.join((_with_nonce(before, nonce), body, _with_nonce(after, nonce)))
    return HttpResponse(text, status=status, headers={'Content-Security-Policy': (
        f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com 'self'; "
        "img-src 'self'; connect-src 'self'; frame-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'self'"
    )})


def _around(text, body):
    before, _, after = text.partition(body) if body else (text, '', '')
    return before, after


def _with_nonce(text, nonce):
    return text.replace('<script', f'<script nonce="{nonce}"')


def _frame(request, site, links, frame):
    """The game itself is our own, the same as on the other copy. Only what it asks goes there."""
    if frame['garden']:
        base = f'{links.door}/arcade/quibloom/{frame["garden"]}/api'
        return render(request, 'quibloom/frame.html', {'state_url': f'{base}/state/', 'act_url': f'{base}/act/'})
    if frame['land']:
        base = f'{links.door}/arcade/frontier/{frame["land"]}'
        return render(request, 'frontier/frame.html', {'land': {'title': 'Quib Frontier'}, 'site': {
            'urls': {'state': f'{base}/api/state/', 'act': f'{base}/api/act/'},
            'pages': {
                'wharf': f'{base}/wharf/', 'caravan': f'{base}/caravan/', 'how': f'{base}/how/', 'arcade': reverse('dec_poker_lobby'),
                # A guest whose visit ran out comes in again with a new pass.
                'login': reverse('game_elsewhere', args=[site, 'frontier', frame['land']]),
            },
        }})
    base = f'{links.door}/arcade/lucky/{frame["house"]}'
    urls = {name: f'{base}/api/{name}/' for name in ('state', 'start', 'move', 'reveal', 'floor', 'adult', 'quib', 'daily', 'tables')}
    from .app import _place
    return render(request, 'lucky/frame.html', {
        'house': {'title': 'The casino'}, 'site': {'urls': {**urls, 'spin': f'{base}/daily/spin/'}, 'at': _place(request)},
    })
