import base64
import hashlib
import json
import socketserver
import threading
import time

from django.test import SimpleTestCase, override_settings

from Lightning import nostr, relays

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
        mine, again = offer('mine'), offer('again')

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
