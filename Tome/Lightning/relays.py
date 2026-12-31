"""Sending and fetching events through the relays in EVRLIGHT_RELAYS.

A relay is a public notice board run by somebody else. It can be slow, broken or dishonest,
so every answer has a size limit, a time limit and a signature check, and one bad relay
never stops the others.
"""
import json
import logging
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import certifi
import requests
import websocket
from django.conf import settings

from .nostr import EVENT_FIELDS, verify_event

logger = logging.getLogger(__name__)

LOCAL_HOSTS = ('localhost', '127.0.0.1', '::1')
SUBSCRIPTION = 'tome'
MAX_MESSAGE_BYTES = 64 * 1024
# For one relay, for one exchange.
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_EVENTS = 1000
# A relay that could not be used is left alone for a while when there are others. Each round would wait for it.
REST_SECONDS = 120
_resting = {}  # address: until when, by the clock of this process


@dataclass
class Exchange:
    """What came back: genuine events, newest first, and the ids of ours that a relay took."""

    events: list = field(default_factory=list)
    accepted: set = field(default_factory=set)
    # The relays that answered to the end.
    answered: set = field(default_factory=set, compare=False)


def _allowed(url):
    """Only encrypted connections, except to a relay on this same computer."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # raises ValueError if it is not a port number
    except ValueError:
        return False
    if not host or parts.username is not None:
        return False
    return parts.scheme in ('wss', 'https') or (parts.scheme in ('ws', 'http') and host in LOCAL_HOSTS)


def _relays():
    urls = list(dict.fromkeys(settings.EVRLIGHT_RELAYS))
    for url in urls:
        if not _allowed(url):
            logger.warning('Skipping the relay %r: its address must start with wss:// or https://', url)
    return [url for url in urls if _allowed(url)]


def _relays_to_ask():
    now, urls = time.monotonic(), _relays()
    return [url for url in urls if _resting.get(url, 0) <= now] or urls


def is_configured():
    return bool(_relays())


class _LimitedSocket:
    """A socket that gives up at a deadline, and after so many bytes, however slowly they come."""

    def __init__(self, sock, deadline):
        self.sock = sock
        self.deadline = deadline
        self.bytes_left = MAX_TOTAL_BYTES

    def _use_time_left(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError('timed out')
        self.sock.settimeout(left)

    def recv(self, size):
        if self.bytes_left <= 0:
            raise ConnectionError('the relay sent too much')
        self._use_time_left()
        data = self.sock.recv(min(size, self.bytes_left))
        self.bytes_left -= len(data)
        return data

    def send(self, data):
        self._use_time_left()
        return self.sock.send(data)

    def __getattr__(self, name):
        return getattr(self.sock, name)


def _connect(url, deadline):
    parts = urlsplit(url)
    secure = parts.scheme == 'wss'
    timeout = max(deadline - time.monotonic(), 0.01)
    sock = socket.create_connection((parts.hostname, parts.port or (443 if secure else 80)), timeout=timeout)
    try:
        if secure:
            context = ssl.create_default_context()
            context.load_verify_locations(certifi.where())
            sock = context.wrap_socket(sock, server_hostname=parts.hostname)
        connection = websocket.WebSocket()
        connection.connect(url, socket=_LimitedSocket(sock, deadline), redirect_limit=0, suppress_origin=True)
        return connection
    except BaseException:
        sock.close()
        raise


def _matches(event, wanted):
    """Whether an event is one we asked for. A relay can send anything."""
    if event['kind'] not in wanted.get('kinds', [event['kind']]):
        return False
    if event['pubkey'] not in wanted.get('authors', [event['pubkey']]):
        return False
    if event['id'] not in wanted.get('ids', [event['id']]):
        return False
    if not wanted.get('since', 0) <= event['created_at'] <= wanted.get('until', event['created_at']):
        return False
    return all(
        any(tag[0] == name[1:] and tag[1] in values for tag in event['tags'] if len(tag) > 1)
        for name, values in wanted.items() if name.startswith('#')
    )


class _Visit:
    """One conversation with one relay. What it has found so far can be read at any time."""

    def __init__(self, url, outgoing, filters, deadline, session=requests):
        self.url = url
        self.outgoing = outgoing
        self.filters = filters
        self.deadline = deadline
        self.session = session  # for a relay that is asked again and again
        self.after = None  # where to go on next time, if the relay said so
        self.events = {}
        self.accepted = set()
        self.seen = 0
        self.unanswered = {event['id'] for event in outgoing}
        self.is_reading = bool(filters)
        self.has_answered = False
        self.has_failed = False

    def run(self):
        if urlsplit(self.url).scheme in ('https', 'http'):
            self.ask_site()
            return
        connection = None
        try:
            connection = _connect(self.url, self.deadline)
            for event in self.outgoing:
                connection.send(json.dumps(['EVENT', event], separators=(',', ':'), ensure_ascii=False))
            if self.filters:
                connection.send(json.dumps(['REQ', SUBSCRIPTION, *self.filters], separators=(',', ':')))
            while (self.unanswered or self.is_reading) and self.seen < MAX_EVENTS:
                opcode, data = connection.recv_data()
                if opcode == websocket.ABNF.OPCODE_CLOSE:
                    break
                self.read(data)
        except Exception as exc:  # whatever a relay does wrong must stay with that relay
            self.has_failed = True
            logger.warning('Relay %s: %s', self.url, exc or type(exc).__name__)
        finally:
            if connection:
                connection.shutdown()

    def ask_site(self):
        """The same conversation with the relay of another copy of this site (relay_site.py), in one web request."""
        messages = [['EVENT', event] for event in self.outgoing]
        if self.filters:
            messages.append(['REQ', SUBSCRIPTION, *self.filters])
        try:
            with self.session.post(
                self.url, json=messages, timeout=max(self.deadline - time.monotonic(), 0.01), stream=True,
                allow_redirects=False,
            ) as response:
                if response.status_code != 200:
                    raise ConnectionError(f'HTTP {response.status_code}')
                size = 0
                for line in response.iter_lines(chunk_size=16_384):
                    size += len(line)
                    if size > MAX_TOTAL_BYTES or self.seen >= MAX_EVENTS or time.monotonic() > self.deadline:
                        raise ConnectionError('the relay sent too much or was too slow')
                    if line:
                        self.read(line)
        except Exception as exc:  # whatever a relay does wrong must stay with that relay
            self.has_failed = True
            logger.warning('Relay %s: %s', self.url, exc or type(exc).__name__)

    def read(self, data):
        if len(data) > MAX_MESSAGE_BYTES:
            self.seen += 1
            return
        try:
            message = json.loads(data.decode('utf-8'))
        except (ValueError, RecursionError):
            return
        if not isinstance(message, list) or len(message) < 2 or not isinstance(message[1], str):
            return
        kind, subject = message[0], message[1]
        if kind == 'OK' and len(message) > 2:
            if subject in self.unanswered:
                self.unanswered.discard(subject)
                reason = message[3] if len(message) > 3 and isinstance(message[3], str) else ''
                if message[2] is True or reason.startswith('duplicate:'):
                    self.accepted.add(subject)
                else:
                    logger.warning('Relay %s refused an event: %.200r', self.url, reason)
        elif subject != SUBSCRIPTION:
            return
        elif kind == 'EVENT' and len(message) > 2:
            self.seen += 1
            event = message[2]
            if verify_event(event) and any(_matches(event, wanted) for wanted in self.filters):
                self.events[event['id']] = {name: event[name] for name in EVENT_FIELDS}
        elif kind in ('EOSE', 'CLOSED'):
            self.is_reading = False
            self.has_answered = kind == 'EOSE'
            if len(message) > 2 and type(message[2]) is int:
                self.after = message[2]


def exchange(events_to_publish, filters, timeout=8):
    """Publish our events and fetch the stored ones that match, on every relay at the same time.

    Never raises because of a relay. Two relays can hold different versions of an offer,
    so callers must keep the newest from each author.
    """
    if not (events_to_publish or filters):
        return Exchange()
    deadline = time.monotonic() + timeout
    visits = [_Visit(url, list(events_to_publish), list(filters), deadline) for url in _relays_to_ask()]
    threads = [threading.Thread(target=visit.run, name='relay', daemon=True) for visit in visits]
    for thread in threads:
        thread.start()
    for thread in threads:
        # Looking up a host name has no time limit of its own, so a thread can be left behind.
        thread.join(max(deadline + 0.5 - time.monotonic(), 0))
    found = {}
    accepted = set()
    for visit, thread in zip(visits, threads, strict=True):
        if visit.has_failed or thread.is_alive():
            _resting[visit.url] = time.monotonic() + REST_SECONDS
        found.update(visit.events.copy())
        accepted |= visit.accepted.copy()
    events = sorted(found.values(), key=lambda event: (-event['created_at'], event['id']))
    return Exchange(events, accepted, {visit.url for visit in visits if visit.has_answered})
