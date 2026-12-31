"""Asking another copy of DeFi Tome something, and getting the answer within seconds.

It goes over the relays in EVRLIGHT_RELAYS, so neither copy needs a public address. A question and its answer are
JSON, encrypted for the other copy (NIP-44), in events that ordinary relays pass on and don't keep.

    calls.ask(site, 'arcade', {'do': 'deal'})       # returns a dict, or raises CallError

    @calls.answers('arcade')                         # in a module that an AppConfig imports in ready()
    def arcade(site, body):                          # site: the public key of the copy that asks
        return {...}                                 # or raise Refused('why')

What to count on:

- Questions are answered in the process that runs Lightning/worker.py. With Docker that is not the one with the web
  pages, so what an answer depends on belongs in the database.
- A question is worked out once, however often it arrives. That is remembered in memory for as long as a question is
  accepted, and after a restart older questions are refused. Whatever moves coins should still save a number of its
  own from the body under a unique key.
- A question can be 96 KB of JSON and an answer 384 KB.
- After CallError with is_known False, nobody can say whether it was done.
"""
import json
import logging
import select
import socket
import threading
import time
import uuid
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import requests
import websocket
from django.db import close_old_connections

from Lightning import nostr, relays
from Lightning.errors import LightningError
from Lightning.relay_site import KIND_CALL
from Settings.networks import site_network
from Tome.rpc_client import using_network_mode

from . import shared_swaps

logger = logging.getLogger(__name__)

VERSION = 1
PART_CHARS = 24_000  # of JSON in one event, so that every relay takes it
MAX_PARTS, MAX_QUESTION_PARTS = 16, 4
ROUTE_SECONDS = 600  # how long the relay that worked for a copy is the only one that is used for it
KEEP_SECONDS = 60  # how old a question may be, and how long its answer is remembered
ASK_AGAIN_SECONDS = 4  # it may have got lost while a relay was being connected
IDLE_SECONDS = 120  # connections of a copy that only asks are closed after this
MAX_UNFINISHED = 200
MAX_REMEMBERED = 5000

WORKERS = 4
MAX_AT_ONCE, MAX_AT_ONCE_ALL = 12, 40
MAX_A_MINUTE, MAX_A_MINUTE_ALL = 600, 1500

POLL_SECONDS, POLL_FAST_SECONDS, FAST_FOR_SECONDS = 1, 0.4, 10
CONNECT_SECONDS, MESSAGE_SECONDS, PING_SECONDS = 8, 10, 30
MAX_PAUSE = 60  # before trying a relay again

NOT_REACHED = 'The other site did not answer. It may be off, or very busy.'


class CallError(Exception):
    """No answer, or a refusal. The text can be shown to the person."""

    def __init__(self, text, is_known=False):
        super().__init__(text)
        self.is_known = is_known  # the other copy said so itself, and did nothing


class Refused(Exception):
    """Raised by whoever answers. The other copy gets the text."""


_answerers = {}


def answers(service):
    """Register the function that answers questions for a service: (site, body) -> dict."""
    def register(function):
        _answerers[service] = function
        return function
    return register


# ---------- Connections that stay open ----------

class _Line(threading.Thread):
    """The connection to one relay. Everything on it happens in this thread."""

    def __init__(self, url, me, received, tidy):
        super().__init__(name='calls', daemon=True)
        self.url, self.me, self.received, self.tidy = url, me, received, tidy
        self.outbox = deque(maxlen=500)  # (until when, event)
        self.is_wanted = True
        self.is_up = False
        self.busy_until = 0

    def send(self, events):
        until = time.monotonic() + KEEP_SECONDS
        self.outbox.extend((until, event) for event in events)
        self.wake()

    def close(self):
        self.is_wanted = False
        self.wake()

    def _next(self):
        while self.outbox:
            until, event = self.outbox.popleft()
            if until > time.monotonic():
                return event
        return None

    def _filters(self, **more):
        return [{'kinds': [KIND_CALL], '#p': [self.me], 'since': int(time.time()) - KEEP_SECONDS, **more}]

    def run(self):
        pause = 1
        while self.is_wanted:
            began = time.monotonic()
            try:
                self.work()
            except Exception as exc:  # whatever a relay does wrong must stay with that relay
                logger.info('Calls: relay %s: %s', self.url, exc or type(exc).__name__)
            self.is_up = False
            if not self.is_wanted:
                return
            # A connection that held for a while is made again at once.
            pause = 1 if time.monotonic() - began > MAX_PAUSE else min(pause * 2, MAX_PAUSE)
            self.tidy()
            self.rest(pause)


class _SocketLine(_Line):
    """A relay with a WebSocket: events arrive by themselves."""

    def __init__(self, *args):
        super().__init__(*args)
        self.bell, self.button = socket.socketpair()
        self.bell.setblocking(False)
        self.button.setblocking(False)

    def run(self):
        with self.bell, self.button:
            super().run()

    def wake(self):
        try:
            self.button.send(b'.')
        except OSError:  # it is full, so it rings already
            pass

    def rest(self, seconds):
        until = time.monotonic() + seconds
        while self.is_wanted and (left := until - time.monotonic()) > 0:
            select.select([self.bell], [], [], left)
            self._hush()

    def _hush(self):
        try:
            self.bell.recv(4096)
        except OSError:
            pass

    def work(self):
        connection = relays._connect(self.url, time.monotonic() + CONNECT_SECONDS)
        try:
            self._talk(connection, connection.sock)
        finally:
            connection.shutdown()

    def _talk(self, connection, limited):
        def say(message):
            limited.deadline = time.monotonic() + MESSAGE_SECONDS
            connection.send(json.dumps(message, separators=(',', ':')))

        filters = self._filters()
        visit = relays._Visit(self.url, [], filters, 0)  # reads and checks what comes in
        say(['REQ', relays.SUBSCRIPTION, *filters])
        self.is_up = True
        heard = time.monotonic()
        while self.is_wanted:
            self.tidy()
            while (event := self._next()) is not None:
                visit.unanswered.add(event['id'])
                say(['EVENT', event])
            pending = getattr(limited.sock, 'pending', None)
            if not (pending and pending()):
                ready, _, _ = select.select([limited.sock, self.bell], [], [], PING_SECONDS)
                if self.bell in ready:
                    self._hush()
                if limited.sock not in ready:
                    if time.monotonic() - heard > 3 * PING_SECONDS:
                        raise ConnectionError('it went quiet')
                    if not ready:
                        limited.deadline = time.monotonic() + MESSAGE_SECONDS
                        connection.ping()
                    continue
            limited.deadline = time.monotonic() + MESSAGE_SECONDS
            opcode, data = connection.recv_data(control_frame=True)
            heard = time.monotonic()
            if opcode == websocket.ABNF.OPCODE_CLOSE:
                raise ConnectionError('it hung up')
            if opcode != websocket.ABNF.OPCODE_TEXT:
                continue
            visit.read(data)
            visit.accepted.clear()
            if any(map(relays.is_too_much, visit.refusals.values())):
                relays.outbox(self.url).slow_down()
            visit.refusals.clear()
            if visit.is_reading is False and not visit.has_answered:
                raise ConnectionError('it does not let us listen')
            for event in list(visit.events.values()):
                self.received(event, self.url)
            visit.events.clear()


class _SiteLine(_Line):
    """The relay of another copy of this site (Lightning/relay_site.py): it has to be asked again and again."""

    def __init__(self, *args):
        super().__init__(*args)
        self.bell = threading.Event()
        self.after = None

    def wake(self):
        self.bell.set()

    def rest(self, seconds):
        self.bell.wait(seconds)
        self.bell.clear()

    def work(self):
        with requests.Session() as session:
            while self.is_wanted:
                self.tidy()
                events = []
                while len(events) < 50 and (event := self._next()) is not None:
                    events.append(event)
                filters = self._filters(**({'after': self.after} if self.after else {}))
                visit = relays._Visit(self.url, events, filters, time.monotonic() + MESSAGE_SECONDS, session)
                visit.ask_site()
                if visit.has_failed:
                    self.send(events)
                    raise ConnectionError('no answer')
                self.is_up = True
                self.after = visit.after or self.after
                for event in sorted(visit.events.values(), key=lambda event: event['created_at']):
                    self.received(event, self.url)
                if not self.outbox:
                    self.rest(POLL_FAST_SECONDS if time.monotonic() < self.busy_until else POLL_SECONDS)


# ---------- Questions and answers ----------

class _Call:
    """A question asked here."""

    def __init__(self, site):
        self.site, self.done, self.answer = site, threading.Event(), None


class _Board:
    """All questions and answers of this process."""

    def __init__(self):
        self.lock = threading.RLock()
        self.lines, self.calls = {}, {}
        self.routes = {}  # site -> (address of the relay that worked, until)
        self.key, self.me = None, None
        self.used_until = 0
        self.listening_since = None  # by the clock on the wall, or None when this process does not answer
        self.seen = OrderedDict()  # event id -> until
        self.parts = OrderedDict()  # (site, number, is it a question) -> (until, how many, {number: text})
        self.answered = OrderedDict()  # (site, number) -> [until, answer or None, when it was sent]
        self.times = {}  # site or None -> when it asked, in the last minute
        self.at_work = {}  # site -> how many questions
        self.pool = None

    # Connections

    def open(self):
        """Connect to every relay. Needs the database, so it is never called by a line itself."""
        key = shared_swaps.site_key()
        urls = relays._relays()
        with self.lock:
            if key != self.key:
                self._close()
                self.key, self.me = key, nostr.public_key(key)
            for url in [url for url in self.lines if url not in urls]:
                self.lines.pop(url).close()
            for url in urls:
                if url not in self.lines:
                    kind = _SiteLine if url.startswith('http') else _SocketLine
                    self.lines[url] = kind(url, self.me, self.received, self.tidy)
                    self.lines[url].start()

    def _close(self):
        for line in self.lines.values():
            line.close()
        self.lines = {}

    def tidy(self):
        """Close the connections when nobody has used them for a while. The lines call this themselves."""
        with self.lock:
            if self.listening_since is None and not self.calls and time.monotonic() > self.used_until:
                self._close()

    def _best_lines(self, site):
        """The relay that worked for a copy, or else those of our own kind, so that public ones get less to do."""
        up = {url: line for url, line in self.lines.items() if line.is_up and not relays.outbox(url).is_paused()}
        url, until = self.routes.get(site, ('', 0))
        if url in up and time.monotonic() < until:
            return [up[url]]
        return [line for line in up.values() if isinstance(line, _SiteLine)] or list(self.lines.values())

    def send(self, site, head, value, url=None, everywhere=False):
        """Encrypt JSON for another copy, in as many parts as it takes. url: the relay to use, if it still works."""
        text = json.dumps(value, separators=(',', ':'))  # plain ASCII, so characters are bytes
        parts = [text[at:at + PART_CHARS] for at in range(0, len(text), PART_CHARS)]
        if len(parts) > (MAX_QUESTION_PARTS if 'q' in head else MAX_PARTS):
            raise ValueError('That is too long to send to another copy.')
        events = [nostr.make_event(self.key, KIND_CALL, nostr.encrypt(self.key, site, json.dumps({
            'v': VERSION, **head, 'n': number, 'of': len(parts), 'text': part,
        }, separators=(',', ':'))), [['p', site]]) for number, part in enumerate(parts)]
        with self.lock:
            if everywhere:
                lines = list(self.lines.values())
            elif url in self.lines and self.lines[url].is_up:
                lines = [self.lines[url]]
            else:
                lines = self._best_lines(site)
        for line in lines:
            line.busy_until = time.monotonic() + FAST_FOR_SECONDS
            line.send(events)

    # What comes in, in the thread of a line

    def received(self, event, url=None):
        now = time.monotonic()
        with self.lock:
            _forget(self.seen, now, lambda until: until)
            if event['id'] in self.seen:
                return  # another relay was faster
            self.seen[event['id']] = now + 2 * KEEP_SECONDS + 5
        site = event['pubkey']
        try:
            message = json.loads(nostr.decrypt(self.key, site, event['content']))
        except (LightningError, ValueError, RecursionError):
            return
        if not isinstance(message, dict) or message.get('v') != VERSION:
            return
        is_question = 'q' in message
        number, part, count, text = (message.get(name) for name in ('q' if is_question else 'a', 'n', 'of', 'text'))
        most = MAX_QUESTION_PARTS if is_question else MAX_PARTS
        if not nostr.is_hex(number, 32) or not isinstance(text, str) or len(text) > PART_CHARS:
            return
        if type(part) is not int or type(count) is not int or not 0 <= part < count <= most:
            return
        if is_question:
            if self.listening_since is None or not isinstance(message.get('to'), str) or type(message.get('at')) is not int:
                return
            head = message['to'], message['at']
        else:
            call = self.calls.get(number)
            if call is None or call.site != site:
                return
            head = None
        whole = self._put_together((site, number, is_question, head), part, count, text, now)
        if whole is None:
            return
        try:
            value = json.loads(whole)
        except (ValueError, RecursionError):
            return
        if not isinstance(value, dict):
            return
        if is_question:
            self._take(site, number, *head, value, url)
        else:
            with self.lock:
                self.routes[site] = url, now + ROUTE_SECONDS
            call.answer = value
            call.done.set()

    def _put_together(self, name, part, count, text, now):
        if count == 1:
            return text
        with self.lock:
            _forget(self.parts, now, lambda entry: entry[0])
            entry = self.parts.get(name)
            if entry is None:
                if sum(other[0] == name[0] for other in self.parts) >= MAX_AT_ONCE or len(self.parts) >= MAX_UNFINISHED:
                    return None
                entry = self.parts[name] = now + KEEP_SECONDS, count, {}
            if entry[1] != count:
                return None
            entry[2][part] = text
            if len(entry[2]) < count:
                return None
            del self.parts[name]
        return ''.join(entry[2][number] for number in range(count))

    # Answering

    def _take(self, site, number, service, at, body, url=None):
        """Work a question out, unless that was done before or there are too many."""
        name, now, clock = (site, number), time.monotonic(), time.time()
        with self.lock:
            _forget(self.answered, now, lambda entry: entry[0])
            known = self.answered.get(name)
            if known:
                _end, answer, sent = known
                if answer is None or now - sent < ASK_AGAIN_SECONDS / 2:
                    return  # it is being worked out, or this came along with the first one
                known[2] = now
                url = None  # it seems to have got lost there
            elif at < clock - KEEP_SECONDS or at <= self.listening_since:
                # Maybe it was done before this process started. So no answer, rather than doing it twice.
                return
            elif at > clock + KEEP_SECONDS:
                answer = {'no': 'The clocks of the two sites differ too much.'}
            elif service not in _answerers:
                answer = {'no': 'The other site has a version that can\'t do this.'}
            elif not self._has_room(site, now):
                answer = {'no': 'The other site gets too many requests right now. Try again in a minute.'}
            else:
                self.answered[name] = [_until(now, at, clock), None, 0]
                while len(self.answered) > MAX_REMEMBERED:
                    self.answered.popitem(last=False)
                self.at_work[site] = self.at_work.get(site, 0) + 1
                self.pool = self.pool or ThreadPoolExecutor(WORKERS, thread_name_prefix='calls-answer')
                self.pool.submit(self._work_out, name, service, body, url)
                return
        self._reply(site, number, answer, url)

    def _has_room(self, site, now):
        if self.at_work.get(site, 0) >= MAX_AT_ONCE or sum(self.at_work.values()) >= MAX_AT_ONCE_ALL:
            return False
        for who in list(self.times):
            while self.times[who] and self.times[who][0] < now - 60:
                self.times[who].popleft()
            if not self.times[who]:
                del self.times[who]
        if len(self.times.get(site, ())) >= MAX_A_MINUTE or len(self.times.get(None, ())) >= MAX_A_MINUTE_ALL:
            return False
        for who in (site, None):
            self.times.setdefault(who, deque()).append(now)
        return True

    def _work_out(self, name, service, body, url=None):
        site, number = name
        try:
            close_old_connections()
            with using_network_mode(site_network()):
                answer = {'ok': _answerers[service](site, body)}
            if len(json.dumps(answer, separators=(',', ':'))) > MAX_PARTS * PART_CHARS:
                raise ValueError('The answer is too long.')
        except Refused as exc:
            answer = {'no': str(exc)[:300]}
        except Exception:
            logger.exception('Calls: a question for %s failed.', service)
            answer = {'failed': 'The other site has a problem. Try again later.'}
        finally:
            close_old_connections()
            with self.lock:
                self.at_work[site] -= 1
                if not self.at_work[site]:
                    del self.at_work[site]
        with self.lock:
            if name in self.answered:
                self.answered[name][1:] = answer, time.monotonic()
        self._reply(site, number, answer, url)

    def _reply(self, site, number, answer, url=None):
        try:
            self.send(site, {'a': number}, answer, url, everywhere=url is None)
        except (LightningError, ValueError):
            logger.warning('Calls: an answer could not be sent.', exc_info=True)


def _until(now, at, clock):
    """Remember an answer until its question is too old to be accepted again."""
    return now + max(at - clock, 0) + KEEP_SECONDS + 5


def _forget(entries, now, until):
    """Drop what has ended. Entries are about in the order in which they end."""
    while entries and until(next(iter(entries.values()))) < now:
        entries.popitem(last=False)


_board = _Board()


def ask(site, service, body, timeout=12):
    """Ask another copy and wait for its answer: a dict. Raises CallError."""
    if not relays.is_configured():
        raise CallError('Sharing with other sites is off here.', is_known=True)
    if not nostr.is_hex(site, 64):
        raise CallError('That is not another DeFi Tome site.', is_known=True)
    number, call, end = uuid.uuid4().hex, _Call(site), time.monotonic() + timeout
    head = {'q': number, 'to': service, 'at': int(time.time())}
    _board.used_until = end + IDLE_SECONDS
    _board.calls[number] = call
    try:
        _board.open()
        is_again = False
        while (left := end - time.monotonic()) > 0 and not call.done.is_set():
            _board.send(site, head, body, everywhere=is_again)
            is_again = True
            call.done.wait(min(left, ASK_AGAIN_SECONDS))
    except (LightningError, ValueError) as exc:
        raise CallError('That could not be sent to the other site.', is_known=True) from exc
    finally:
        _board.calls.pop(number, None)
    if call.answer is None:
        raise CallError(NOT_REACHED)
    if isinstance(call.answer.get('ok'), dict):
        return call.answer['ok']
    is_refusal = isinstance(call.answer.get('no'), str)
    text = call.answer['no'] if is_refusal else 'The other site has a problem. Try again later.'
    raise CallError(''.join(char for char in text if char.isprintable())[:300], is_known=is_refusal)


def listen():
    """Answer other copies from now on. Called again and again by whoever does the work of this site."""
    if not _answerers or not relays.is_configured():
        return
    _board.open()
    if _board.listening_since is None:
        _board.listening_since = int(time.time())


def stop_listening():
    """Another process does the work now, or none."""
    _board.listening_since = None


@contextmanager
def answering():
    """Answer other copies during a block, for scripts that don't run the worker."""
    listen()
    try:
        yield
    finally:
        stop_listening()
