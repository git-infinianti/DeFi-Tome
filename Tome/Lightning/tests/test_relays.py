import base64
import hashlib
import json
import os
import socketserver
import subprocess
import sys
import threading
import time

from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from Lightning import nostr, relay_site, relays

KEY = '0' * 63 + '1'
OFFERS = [{'kinds': [nostr.KIND_OFFER]}]


def offer(content='x', created_at=100, kind=nostr.KIND_OFFER, tags=()):
    return nostr.make_event(KEY, kind, content, tags, created_at)


class _Connection(socketserver.StreamRequestHandler):
    """Just enough of the WebSocket protocol to play a relay."""

    def handle(self):
        headers = {}
        self.rfile.readline()
        while (line := self.rfile.readline().strip()):
            name, _, value = line.decode().partition(':')
            headers[name.lower()] = value.strip()
        self.server.connections += 1
        if self.server.handshake:
            self.server.handshake(self)
            return
        magic = headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
        accept = base64.b64encode(hashlib.sha1(magic.encode()).digest()).decode()
        self.wfile.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                          f'Sec-WebSocket-Accept: {accept}\r\n\r\n').encode())
        while (message := self.receive()) is not None:
            self.server.received.append(message)
            self.server.answer(self, message)

    def receive(self):
        head = self.rfile.read(2)
        if len(head) < 2 or head[0] & 15 == 8:
            return None
        length = head[1] & 127
        if length > 125:
            length = int.from_bytes(self.rfile.read(2 if length == 126 else 8), 'big')
        mask = self.rfile.read(4)
        data = self.rfile.read(length)
        return json.loads(bytes(byte ^ mask[at % 4] for at, byte in enumerate(data)))

    def send(self, message):
        data = message if isinstance(message, bytes) else json.dumps(message).encode()
        size = bytes([len(data)]) if len(data) < 126 else b'\x7f' + len(data).to_bytes(8, 'big')
        self.wfile.write(b'\x81' + size + data)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        """The tests hang up on relays on purpose."""


def polite(stored=()):
    """A relay that works: it takes every event, and sends what it has stored."""
    def answer(connection, message):
        if message[0] == 'EVENT':
            connection.send(['OK', message[1]['id'], True, ''])
        elif message[0] == 'REQ':
            for item in stored:
                connection.send(item if isinstance(item, bytes) else ['EVENT', message[1], item])
            connection.send(['EOSE', message[1]])
    return answer


class RelayTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(self.settings(EVRLIGHT_RELAYS=[]))
        # Every bad relay here is logged, which is expected.
        relays.logger.disabled = True
        self.addCleanup(setattr, relays.logger, 'disabled', False)

    def relay(self, answer, handshake=None):
        server = _Server(('127.0.0.1', 0), _Connection)
        server.answer, server.handshake = answer, handshake
        server.received, server.connections = [], 0
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        server.url = f'ws://127.0.0.1:{server.server_address[1]}'
        return server

    def exchange(self, *servers, publish=(), filters=OFFERS, timeout=3):
        urls = [getattr(server, 'url', server) for server in servers]
        with self.settings(EVRLIGHT_RELAYS=urls):
            return relays.exchange(publish, filters, timeout)

    def test_publishes_and_fetches(self):
        mine, old, new = offer('mine é'), offer('old', 1), offer('new', 9)
        server = self.relay(polite([old, new]))
        result = self.exchange(server, publish=[mine])
        self.assertEqual(result.events, [new, old])
        self.assertEqual(result.accepted, {mine['id']})
        self.assertEqual(server.received, [['EVENT', mine], ['REQ', 'tome', *OFFERS]])

    def test_only_publishing_does_not_wait_for_stored_events(self):
        mine = offer()
        server = self.relay(polite())
        self.assertEqual(self.exchange(server, publish=[mine], filters=[]).accepted, {mine['id']})
        self.assertEqual(server.received, [['EVENT', mine]])

    def test_nothing_to_do_connects_to_nobody(self):
        server = self.relay(polite())
        self.assertEqual(self.exchange(server, filters=[]), relays.Exchange())
        self.assertEqual(server.connections, 0)

    def test_bad_signature_is_dropped(self):
        good = offer()
        forged = {**offer('real'), 'content': 'forged'}
        self.assertEqual(self.exchange(self.relay(polite([forged, good]))).events, [good])

    def test_a_forged_copy_does_not_hide_the_real_one(self):
        good = offer()
        forged = {**good, 'content': 'forged'}
        result = self.exchange(self.relay(polite([forged])), self.relay(polite([good, forged])))
        self.assertEqual(result.events, [good])

    def test_events_nobody_asked_for_are_dropped(self):
        wanted = offer(tags=[['p', 'me']], created_at=50)
        others = [offer(kind=1), offer(created_at=5), offer(tags=[['p', 'you']], created_at=50), offer(created_at=50)]
        filters = [{'kinds': [nostr.KIND_OFFER], '#p': ['me'], 'since': 10, 'authors': [wanted['pubkey']], 'limit': 5}]
        self.assertEqual(self.exchange(self.relay(polite([*others, wanted])), filters=filters).events, [wanted])

    def test_nonsense_is_ignored(self):
        good = offer()
        nonsense = [b'', b'{', b'[]', b'{}', b'[1,2]', b'["EVENT"]', b'["EVENT","tome"]', b'["EVENT",[],{}]',
                    b'["OK",null,true]', b'["OK","unknown",true]', b'["NOTICE","hi"]', b'["EVENT","tome",null]',
                    b'["EVENT","tome",' + b'[' * 30000, b'9' * 6000, b'["EOSE","other"]', b'[["x"],"tome",1]']
        result = self.exchange(self.relay(polite([*nonsense, good])))
        self.assertEqual(result, relays.Exchange([good], set()))

    def test_oversized_message_is_skipped(self):
        good = offer()
        huge = offer('x' * relays.MAX_MESSAGE_BYTES)
        self.assertEqual(self.exchange(self.relay(polite([huge, good]))).events, [good])

    def test_a_relay_that_announces_an_enormous_message_is_cut_off(self):
        sent = []

        def answer(connection, message):
            connection.wfile.write(b'\x81\x7f' + (2 ** 40).to_bytes(8, 'big'))
            while True:
                sent.append(connection.wfile.write(b'x' * 65536))

        self.addCleanup(setattr, relays, 'MAX_TOTAL_BYTES', relays.MAX_TOTAL_BYTES)
        relays.MAX_TOTAL_BYTES = 200_000
        started = time.monotonic()
        self.assertEqual(self.exchange(self.relay(answer), timeout=20).events, [])
        self.assertLess(time.monotonic() - started, 5)

    def test_a_relay_with_endless_events_is_cut_off(self):
        good = offer()

        def answer(connection, message):
            while True:
                connection.send(['EVENT', 'tome', good])

        started = time.monotonic()
        self.assertEqual(self.exchange(self.relay(answer), timeout=20).events, [good])
        self.assertLess(time.monotonic() - started, 10)

    def test_a_relay_that_never_answers_keeps_what_the_others_sent(self):
        good = offer()
        silent = self.relay(lambda connection, message: None)
        started = time.monotonic()
        result = self.exchange(silent, self.relay(polite([good])), publish=[good], timeout=0.6)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual((result.events, result.accepted), ([good], {good['id']}))

    def test_a_relay_that_drips_its_first_answer_is_cut_off(self):
        def drip(connection):
            for _ in range(100):
                connection.wfile.write(b'H')
                time.sleep(0.1)

        started = time.monotonic()
        self.assertEqual(self.exchange(self.relay(None, handshake=drip), timeout=0.6), relays.Exchange())
        self.assertLess(time.monotonic() - started, 2)

    def test_events_that_arrived_before_the_time_ran_out_are_kept(self):
        good = offer()
        server = self.relay(lambda connection, message: connection.send(['EVENT', 'tome', good]))
        self.assertEqual(self.exchange(server, timeout=0.5).events, [good])

    def test_a_relay_that_refuses_the_event(self):
        mine, again = (offer(kind=nostr.KIND_STATUS, tags=[['d', name]]) for name in ('mine', 'again'))

        def answer(connection, message):
            if message[0] == 'EVENT':
                reason = 'duplicate: have it' if message[1] == again else 'blocked: no'
                connection.send(['OK', message[1]['id'], False, reason])
            else:
                connection.send(['CLOSED', message[1], 'auth-required: no'])

        result = self.exchange(self.relay(answer), publish=[mine, again])
        self.assertEqual(result, relays.Exchange([], {again['id']}))
        both = self.exchange(self.relay(answer), self.relay(polite()), publish=[mine, again])
        self.assertEqual(both.accepted, {mine['id'], again['id']})

    def test_one_dead_relay_among_two(self):
        good = offer()
        dead = self.relay(polite())
        dead.shutdown()
        dead.server_close()
        self.assertEqual(self.exchange(dead, self.relay(polite([good]))).events, [good])

    def test_a_dead_relay_is_left_alone_while_another_works(self):
        dead = self.relay(lambda connection, message: None, handshake=lambda connection: None)
        good = self.relay(lambda connection, message: connection.send(['EOSE', message[1]]))
        for _ in range(3):
            self.assertEqual(len(self.exchange(dead, good).answered), 1)
        self.assertEqual((dead.connections, good.connections), (1, 3))
        # Alone, it is asked again each time.
        self.exchange(dead)
        self.assertEqual(dead.connections, 2)

    def test_a_redirect_is_not_followed(self):
        target = self.relay(polite([offer()]))

        def redirect(connection):
            connection.wfile.write(f'HTTP/1.1 302 Found\r\nLocation: {target.url}\r\n\r\n'.encode())

        self.assertEqual(self.exchange(self.relay(None, handshake=redirect)).events, [])
        self.assertEqual(target.connections, 0)

    def test_only_encrypted_relays_except_on_this_computer(self):
        for url in ('wss://relay.example', 'wss://relay.example:7000/x', 'ws://localhost:1',
                    'ws://127.0.0.1', 'ws://[::1]:1', 'https://site.example/relay/', 'http://127.0.0.1:8000/relay/'):
            self.assertTrue(relays._allowed(url), url)
        for url in ('ws://relay.example', 'ws://10.0.0.1', 'ws://localhost.example', 'ws://localhost@relay.example',
                    'http://relay.example', 'https://a@relay.example', 'ftp://relay.example', 'relay.example', 'wss://', 'wss://relay.example:x', 'wss://[', ''):
            self.assertFalse(relays._allowed(url), url)

    def test_is_configured(self):
        self.assertFalse(relays.is_configured())
        with override_settings(EVRLIGHT_RELAYS=['ws://relay.example']):
            self.assertFalse(relays.is_configured())
            self.assertEqual(relays.exchange([], OFFERS), relays.Exchange())
        with override_settings(EVRLIGHT_RELAYS=['ws://relay.example', 'wss://relay.example']):
            self.assertTrue(relays.is_configured())


def note(name, content='x', at=None):
    return nostr.make_event(KEY, 30078, content, [['d', name], ['t', 'defi-tome-swap']], at or time.time())


class OutboxTests(SimpleTestCase):
    """What a relay of other people gets, and when."""

    def setUp(self):
        self.now = 1000.0
        self.enterContext(patch.object(relays.time, 'monotonic', side_effect=lambda: self.now))
        self.box = relays._Outbox('wss://relay.example')

    def send(self, *events, refuse=()):
        """Line events up, and answer for the relay. Returns the contents that were sent."""
        self.box.put(events)
        taken = self.box.take()
        refusals = {event['id']: 'rate-limited: slow down' for _until, event in taken if event['content'] in refuse}
        self.box.finish(taken, {event['id'] for _until, event in taken} - set(refusals), refusals)
        return [event['content'] for _until, event in taken]

    def test_a_few_at_a_time(self):
        names = [str(number) for number in range(25)]
        self.assertEqual(self.send(*(note(name, name) for name in names)), names[:10])
        self.assertEqual(self.send(), [])
        self.now += 30
        self.assertEqual(self.send(), names[10:15])
        self.now += 60
        self.assertEqual(self.send(), names[15:])

    def test_our_own_kind_of_relay_gets_everything_at_once(self):
        self.box = relays._Outbox('https://site.example/relay/')
        self.assertEqual(len(self.send(*(note(str(number)) for number in range(50)))), 50)
        self.assertEqual(len(self.send(note('1'))), 1)  # it may have been restarted

    def test_the_same_note_only_after_a_while(self):
        self.assertEqual(self.send(note('a')), ['x'])
        self.now += 300
        again = note('a', at=time.time() + 300)
        self.assertEqual(self.box.put([again]), {again['id']})
        self.assertEqual(self.send(again), [])
        self.assertEqual(self.send(note('a', 'changed')), ['changed'])
        self.now += 600
        self.assertEqual(self.send(note('a', 'changed')), ['changed'])

    def test_refused_notes_go_later_and_the_pause_grows(self):
        self.assertEqual(self.send(note('a', 'a'), note('b', 'b'), refuse=['b']), ['a', 'b'])
        self.assertEqual(self.send(note('c', 'c')), [])
        self.now += 61
        self.assertEqual(self.send(refuse=['b', 'c']), ['b', 'c'])
        self.now += 61
        self.assertEqual(self.send(), [])
        self.now += 60
        self.assertCountEqual(self.send(note('c', 'newer')), ['b', 'newer'])  # not the older one
        self.assertEqual(self.box.pause, relays.PAUSE_SECONDS)

    def test_somebody_waits_for_a_message(self):
        self.send(note('a', 'a'), refuse=['a'])
        message = nostr.make_event(KEY, nostr.KIND_MESSAGE, 'secret', [['p', 'f' * 64]])
        self.assertEqual(self.send(message), ['secret'])

    def test_what_waited_too_long_is_dropped(self):
        self.send(note('a', 'a'), refuse=['a'])
        self.now += relays.KEEP_NOTE_SECONDS + 1
        self.assertEqual(self.send(), [])

    def test_a_relay_that_could_not_be_reached(self):
        self.box.put([note('a', 'a')])
        self.box.finish(self.box.take(), set(), {})
        self.assertFalse(self.box.is_paused())
        self.assertEqual(self.send(), ['a'])

    def test_a_warning_is_shown_once(self):
        self.enterContext(patch.dict(relays._complaints, clear=True))
        with self.assertLogs(relays.logger, 'WARNING') as logs:
            for _ in range(5):
                relays._complain('wss://a', 'too much', 'x')
            relays._complain('wss://b', 'too much', 'x')
        self.assertEqual(len(logs.output), 2)


class CatchUpTests(SimpleTestCase):
    def test_every_relay_gets_what_it_missed(self):
        """The relay of a site is not there yet when the site starts, and other relays took the note."""
        self.enterContext(patch.dict(relays._outboxes, clear=True))
        self.enterContext(patch.dict(relays._resting, clear=True))
        first, late = 'http://127.0.0.1:1/relay/', 'http://127.0.0.1:2/relay/'
        is_late_up, got = False, []

        def ask(visit):
            if visit.url == late and not is_late_up:
                visit.has_failed = True
                return
            got.append((visit.url, [event['id'] for event in visit.outgoing]))
            visit.accepted = {event['id'] for event in visit.outgoing}

        event = note('a')
        with self.settings(EVRLIGHT_RELAYS=[first, late]), patch.object(relays._Visit, 'ask_site', ask):
            self.assertEqual(relays.exchange([event], OFFERS).accepted, {event['id']})
            is_late_up = True
            relays._resting.clear()
            relays.exchange([], OFFERS)
        self.assertEqual(got, [(first, [event['id']]), (first, []), (late, [event['id']])])

    def test_the_site_reaches_its_own_relay_directly(self):
        url = 'https://site.example/relay/'
        self.enterContext(patch.dict(relays._outboxes, clear=True))
        self.enterContext(patch.object(relay_site, 'store', relay_site.Store()))
        self.enterContext(self.settings(EVRLIGHT_RELAYS=[url], PUBLIC_SITE_URL='https://site.example'))
        event = note('a')
        with patch.object(relays.requests, 'post', side_effect=ConnectionError('no')) as post:
            with patch.object(relay_site, 'is_served_here', True):
                result = relays.exchange([event], [{'kinds': [30078]}])
            self.assertEqual((result.events, result.accepted), ([event], {event['id']}))
            post.assert_not_called()
            self.assertFalse(relay_site.is_own(url))  # another process has the web pages


class SettingTests(SimpleTestCase):
    def relays(self, setting):
        code = 'from Tome import settings; print(*settings.EVRLIGHT_RELAYS)'
        done = subprocess.run(
            [sys.executable, '-c', code], cwd=settings.BASE_DIR, env={**os.environ, 'DJANGO_DEBUG': 'True', 'EVRLIGHT_RELAYS': setting},
            capture_output=True, text=True, check=True,
        )
        return done.stdout.split()

    def test_the_main_relay_is_there_unless_it_was_left_out_on_purpose(self):
        main, *others = self.relays('')
        self.assertEqual((main, len(others)), ('https://defitome.com/relay/', 3))
        self.assertEqual(self.relays('wss://nos.lol,wss://relay.primal.net'), [main, 'wss://nos.lol', 'wss://relay.primal.net'])
        self.assertEqual(self.relays('wss://mine.example,wss://nos.lol'), ['wss://mine.example', 'wss://nos.lol'])
        self.assertEqual(self.relays('off'), [])
