"""A small relay for other copies of DeFi Tome, at /relay/ on every site.

It is one of the notice boards in EVRLIGHT_RELAYS (relays.py), and does what a Nostr relay does: it keeps
signed notes for a while and hands them out to whoever asks. The messages are the same as those of other
relays. They travel in one web request instead of a WebSocket, because neither runserver nor waitress can
serve one, and so nothing else has to run or be opened. Other Nostr apps can't connect to it.

Anyone can send something here. So it only takes the notes that copies of this site and EvrLight apps use,
checks each signature, and keeps them in memory, within the limits below. After a restart the copies send
theirs again within five minutes. All requests must reach the same process, as with runserver and waitress.
"""
import json
import threading
import time
from collections import OrderedDict, defaultdict, deque

from django.conf import settings
from django.http import HttpResponse, HttpResponseNotAllowed
from django.views.decorators.csrf import csrf_exempt

from . import nostr, relays

KIND_DATA, KIND_DELETE = 30078, 5
KIND_CALL = 24044  # a question or an answer (DeFi/calls.py), in Nostr's range for events that are only passed on
KINDS = (KIND_CALL, nostr.KIND_MESSAGE, nostr.KIND_OFFER, nostr.KIND_STATUS, KIND_DATA, KIND_DELETE)
TOPIC_START = 'defi-tome-'  # of KIND_DATA, which every kind of app uses
KEEP_SECONDS = {nostr.KIND_MESSAGE: 10 * 60, KIND_CALL: 60}
KEEP_OTHERS_SECONDS = 60 * 60
AHEAD_SECONDS = 600

MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_EVENT_BYTES = 60 * 1024
MAX_EVENTS_IN_REQUEST = 500
MAX_FILTERS = 10
MAX_TAGS, MAX_VALUES = 20, 300
MAX_ANSWERS = 500
MAX_ANSWER_BYTES = 4 * 1024 * 1024
MAX_STORED_BYTES = 48 * 1024 * 1024
MAX_FROM_ONE_KEY = 600  # and as many calls again
# From one address on the internet, in one minute. A copy that answers
# calls asks once or twice a second, and several can share an address.
MAX_REQUESTS, MAX_NEW_EVENTS = 600, 1500


class Store:
    """The notes this relay has, oldest first by arrival."""

    def __init__(self):
        self.lock = threading.Lock()
        self.events = OrderedDict()  # id -> (event, size, keep until, place)
        self.latest = {}  # (author, kind, d) -> id, for notes that replace the one before
        self.by_author = defaultdict(OrderedDict)
        self.size = 0
        self.place = 0  # goes up with every note, also after a restart

    def _drop(self, event_id):
        event, size, _until, _place = self.events.pop(event_id)
        self.size -= size
        mine = self.by_author[_owner(event)]
        mine.pop(event_id, None)
        if not mine:
            del self.by_author[_owner(event)]
        name = _name(event)
        if self.latest.get(name) == event_id:
            del self.latest[name]

    def add(self, event, now):
        """Keep a checked event. Returns why not, or ''."""
        size = len(json.dumps(event))
        with self.lock:
            if event['id'] in self.events:
                return 'duplicate: already here'
            name = _name(event)
            if name and name in self.latest:
                before = self.events[self.latest[name]][0]
                if (before['created_at'], event['id']) > (event['created_at'], before['id']):
                    return 'duplicate: a newer note is here'
                self._drop(before['id'])
            # Whoever sends too much only pushes out their own notes, unless everything is full.
            if len(self.by_author.get(_owner(event), ())) >= MAX_FROM_ONE_KEY:
                self._drop(next(iter(self.by_author[_owner(event)])))
            until = now + KEEP_SECONDS.get(event['kind'], KEEP_OTHERS_SECONDS)
            self.place = max(self.place + 1, int(now * 1000))
            self.events[event['id']] = (event, size, until, self.place)
            self.by_author[_owner(event)][event['id']] = True
            self.size += size
            if name:
                self.latest[name] = event['id']
            for old in [key for key, (_event, _size, end, _place) in self.events.items() if end <= now]:
                self._drop(old)
            while self.size > MAX_STORED_BYTES:
                self._drop(next(iter(self.events)))
        return ''

    def find(self, filters, now):
        """What matches one of the filters, newest first, and the place of the newest note there is.

        Each filter's limit counts by itself. "after" is our own addition: only what came in after that place.
        """
        with self.lock:
            last = self.place
            entries = [(event, place) for event, _size, until, place in self.events.values() if until > now]
        entries.sort(key=lambda entry: (-entry[0]['created_at'], entry[0]['id']))
        found = {}
        for wanted in filters:
            left = min(wanted.get('limit', MAX_ANSWERS), MAX_ANSWERS)
            for event, place in entries:
                if left <= 0:
                    break
                if place > wanted.get('after', 0) and relays._matches(event, wanted):
                    found[event['id']] = event
                    left -= 1
        return sorted(found.values(), key=lambda event: (-event['created_at'], event['id']))[:MAX_ANSWERS], last


class Limit:
    """How much each address did in the last minute."""

    def __init__(self):
        self.lock = threading.Lock()
        self.done = {}

    def allows(self, who, count, most, now):
        with self.lock:
            if len(self.done) > 10_000:
                self.done = {key: times for key, times in self.done.items() if times and times[-1][0] > now - 60}
            times = self.done.setdefault(who, deque())
            while times and times[0][0] <= now - 60:
                times.popleft()
            if sum(amount for _at, amount in times) + count > most:
                return False
            times.append((now, count))
            return True


store, limit = Store(), Limit()
is_served_here = False  # whether the process that does the background work also serves the web pages


def is_own(url):
    """Whether this address is the relay of this very process."""
    return is_served_here and url == settings.PUBLIC_SITE_URL.rstrip('/') + '/relay/'


def _first(event, name):
    return next((tag[1] for tag in event['tags'] if len(tag) > 1 and tag[0] == name), '')


def _owner(event):
    """Whose room an event takes up. Calls have their own, so that they never push out what a copy lists."""
    return event['pubkey'], event['kind'] == KIND_CALL


def _name(event):
    """What a newer note of the same author takes the place of, or None if both are kept."""
    if event['kind'] == nostr.KIND_OFFER:
        return event['pubkey'], event['kind'], ''
    if event['kind'] in (nostr.KIND_STATUS, KIND_DATA):
        return event['pubkey'], event['kind'], _first(event, 'd')
    return None


def _refusal(event, now):
    """Why this event has no place here, or ''."""
    if not isinstance(event, dict) or len(json.dumps(event)) > MAX_EVENT_BYTES:
        return 'invalid: too long'
    if not nostr.verify_event(event):
        return 'invalid: the signature or the form is wrong'
    if event['kind'] not in KINDS or len(event['tags']) > MAX_TAGS:
        return 'blocked: this relay is only for copies of DeFi Tome and EvrLight apps'
    if event['kind'] == KIND_DATA and not _first(event, 't').startswith(TOPIC_START):
        return 'blocked: this relay is only for copies of DeFi Tome and EvrLight apps'
    if not now - KEEP_SECONDS.get(event['kind'], KEEP_OTHERS_SECONDS) < event['created_at'] <= now + AHEAD_SECONDS:
        return 'invalid: too old, or from the future'
    return ''


def _is_filter(wanted):
    if not isinstance(wanted, dict):
        return False
    for name, values in wanted.items():
        if name in ('since', 'until', 'limit', 'after'):
            if type(values) is not int:
                return False
        elif name in ('ids', 'authors', 'kinds') or len(name) == 2 and name[0] == '#':
            kind = int if name == 'kinds' else str
            if not isinstance(values, list) or len(values) > MAX_VALUES or not all(type(value) is kind for value in values):
                return False
        else:
            return False
    return True


def _visitor(request):
    # Behind the Cloudflare tunnel, everybody comes from this computer. Cloudflare sets this header itself.
    return request.headers.get('CF-Connecting-IP', '')[:45] or request.META.get('REMOTE_ADDR', '')


def answer(messages, who='', now=None):
    """The relay's answers to a list of messages, as a Nostr relay gives them."""
    now = time.time() if now is None else now
    events = [message[1] for message in messages if message[0] == 'EVENT']
    is_allowed = not events or limit.allows(('events', who), len(events), MAX_NEW_EVENTS, now)
    for event in events:
        event_id = event.get('id') if isinstance(event, dict) else None
        reason = _refusal(event, now) if is_allowed else 'rate-limited: slow down'
        if not reason:
            reason = store.add({name: event[name] for name in nostr.EVENT_FIELDS}, now)
        yield ['OK', event_id if isinstance(event_id, str) else '', not reason, reason]
    left = MAX_ANSWER_BYTES
    for message in messages:
        if message[0] == 'REQ':
            found, last = store.find(message[2:], now)
            for event in found:
                left -= len(event['content']) + 500
                if left < 0:
                    last = 0  # not everything was sent, so the next question starts at the same place
                    break
                yield ['EVENT', message[1], event]
            yield ['EOSE', message[1], last]


def _read(body):
    """The messages of a request, or None when their form is wrong."""
    try:
        messages = json.loads(body)
    except (ValueError, RecursionError):
        return None
    if not isinstance(messages, list) or len(messages) > MAX_EVENTS_IN_REQUEST + 1:
        return None
    questions = 0
    for message in messages:
        if not isinstance(message, list) or len(message) < 2:
            return None
        if message[0] == 'REQ':
            questions += 1
            if not isinstance(message[1], str) or len(message[1]) > 64 or len(message) > MAX_FILTERS + 2:
                return None
            if questions > 1 or not all(map(_is_filter, message[2:])):
                return None
        elif message[0] != 'EVENT' or len(message) != 2:
            return None
    return messages


@csrf_exempt
def relay(request):
    """Take in notes and hand out others. No cookie and no account has a part in it."""
    if not relays.is_configured():
        return HttpResponse('Sharing is off on this site.', status=404, content_type='text/plain')
    if request.method == 'GET':
        return HttpResponse(
            'This is the relay of a DeFi Tome site. Other copies send and fetch their notes here with POST.',
            content_type='text/plain',
        )
    if request.method != 'POST':
        return HttpResponseNotAllowed(['GET', 'POST'])
    who = _visitor(request)
    if not limit.allows(('requests', who), 1, MAX_REQUESTS, time.time()):
        return HttpResponse('Slow down.', status=429, content_type='text/plain')
    try:
        size = int(request.META.get('CONTENT_LENGTH') or 0)
    except ValueError:
        size = 0
    if not 0 < size <= MAX_REQUEST_BYTES:
        return HttpResponse('Too long.', status=413, content_type='text/plain')
    messages = _read(request.body)
    if messages is None:
        return HttpResponse('That could not be read.', status=400, content_type='text/plain')
    lines = [json.dumps(line, separators=(',', ':'), ensure_ascii=False) for line in answer(messages, who)]
    response = HttpResponse('\n'.join(lines) + '\n', content_type='application/x-ndjson; charset=utf-8')
    response['Cache-Control'] = 'no-store'
    return response
