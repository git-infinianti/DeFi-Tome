import json
import threading
import time
from unittest.mock import patch
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server
from socketserver import ThreadingMixIn

from django.test import SimpleTestCase

from DeFi import calls
from Lightning import nostr, relay_site, relays
from Lightning.tests.test_relays import _Connection, _Server

ANNA, BEN = nostr.new_key(), nostr.new_key()


class _Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


class _Threaded(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def passing_on():
    """A relay with a WebSocket that keeps nothing and passes on what comes in."""
    people, lock = [], threading.Lock()

    def answer(connection, message):
        with lock:
            if message[0] == 'REQ':
                people.append((connection, message[1], message[2:]))
                connection.send(['EOSE', message[1]])
                return
            connection.send(['OK', message[1]['id'], True, ''])
            for other, name, filters in people:
                if any(relays._matches(message[1], wanted) for wanted in filters):
                    other.send(['EVENT', name, message[1]])
    return answer


class CallTests(SimpleTestCase):
    """Two copies in one process: each has its own board, key and connections."""

    def setUp(self):
        self.enterContext(patch.object(calls, '_answerers', {}))
        self.enterContext(patch.object(calls, 'site_network', return_value='testnet'))
        self.enterContext(patch('Settings.middleware.site_network', return_value='testnet'))
        self.enterContext(patch.object(calls, 'using_network_mode'))
        self.enterContext(patch.object(relay_site, 'store', relay_site.Store()))
        self.enterContext(patch.object(relay_site, 'limit', relay_site.Limit()))
        self.enterContext(patch.object(calls, 'POLL_SECONDS', 0.05))
        self.enterContext(patch.object(calls, 'POLL_FAST_SECONDS', 0.05))
        self.enterContext(patch.object(calls, 'ASK_AGAIN_SECONDS', 0.6))
        calls.logger.disabled = relays.logger.disabled = True
        self.addCleanup(setattr, calls.logger, 'disabled', False)
        self.addCleanup(setattr, relays.logger, 'disabled', False)
        self.asked = []

    def web_relay(self):
        from django.core.handlers.wsgi import WSGIHandler
        server = make_server('127.0.0.1', 0, WSGIHandler(), _Threaded, _Quiet)
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_address[1]}/relay/'

    def socket_relay(self):
        server = _Server(('127.0.0.1', 0), _Connection)
        server.answer, server.handshake, server.received, server.connections = passing_on(), None, [], 0
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f'ws://127.0.0.1:{server.server_address[1]}'

    def copies(self, *urls):
        """The copy that asks is the one of this module, and the other one answers."""
        self.enterContext(self.settings(EVRLIGHT_RELAYS=list(urls), ALLOWED_HOSTS=['*']))
        boards = {}
        for key in (ANNA, BEN):
            with patch('DeFi.shared_swaps.site_key', return_value=key):
                board = boards[key] = calls._Board()
                board.used_until = time.monotonic() + 100
                board.open()
            self.addCleanup(self.close, board)
        boards[BEN].listening_since = int(time.time()) - 5
        self.enterContext(patch.object(calls, '_board', boards[ANNA]))
        self.enterContext(patch('DeFi.shared_swaps.site_key', return_value=ANNA))
        self.anna, self.ben = boards[ANNA], boards[BEN]

    def close(self, board):
        lines = list(board.lines.values())
        board._close()
        for line in lines:
            line.join(3)
        if board.pool:
            board.pool.shutdown()

    def ask(self, body=None, service='arcade', timeout=5):
        return calls.ask(nostr.public_key(BEN), service, body or {}, timeout)

    def answer(self, function):
        def remember(site, body):
            self.asked.append((site, body))
            return function(body)
        calls.answers('arcade')(remember)

    def refusal(self, *args, **more):
        with self.assertRaises(calls.CallError) as caught:
            self.ask(*args, **more)
        return caught.exception

    def test_over_the_relay_of_a_site(self):
        self.copies(self.web_relay())
        self.answer(lambda body: {'twice': body['n'] * 2, 'é': 'ü'})
        self.assertEqual(self.ask({'n': 4}), {'twice': 8, 'é': 'ü'})
        self.assertEqual(self.asked, [(nostr.public_key(ANNA), {'n': 4})])

    def test_over_a_websocket_on_one_connection(self):
        self.copies(self.socket_relay())
        self.answer(lambda body: body)
        for number in range(5):
            self.assertEqual(self.ask({'n': number}), {'n': number})
        self.assertEqual(len(self.asked), 5)

    def test_public_relays_are_left_alone_while_a_site_can_carry_it(self):
        web, public = self.web_relay(), self.socket_relay()
        self.copies(web, public)
        self.answer(lambda body: body)
        deadline = time.monotonic() + 5
        while not all(line.is_up for board in (self.anna, self.ben) for line in board.lines.values()):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        sent = []
        lines = [board.lines[public] for board in (self.anna, self.ben)]
        for line in lines:
            line.send = lambda events, line=line: (sent.extend(events), type(line).send(line, events))
        for number in range(3):
            self.assertEqual(self.ask({'n': number}), {'n': number})
        self.assertEqual(sent, [])
        # The other copy doesn't use that relay: after a moment the question goes everywhere, and later ones the right way.
        self.ben.lines.pop(web).close()
        self.assertEqual(self.ask({'n': 9}), {'n': 9})
        self.assertEqual(self.anna.routes[nostr.public_key(BEN)][0], public)
        started = time.monotonic()
        self.assertEqual(self.ask({'n': 10}), {'n': 10})
        self.assertLess(time.monotonic() - started, calls.ASK_AGAIN_SECONDS)

    def test_a_long_answer_over_both_runs_once(self):
        self.copies(self.web_relay(), self.socket_relay())
        self.answer(lambda body: {'long': 'x' * 200_000, 'got': len(body['long'])})
        answer = self.ask({'long': 'y' * 60_000})
        self.assertEqual((len(answer['long']), answer['got']), (200_000, 60_000))
        time.sleep(0.3)
        self.assertEqual(len(self.asked), 1)

    def test_a_question_that_comes_again_gets_the_same_answer(self):
        self.copies(self.web_relay())
        numbers = iter(range(100))

        def slow(body):
            time.sleep(1.5)  # longer than it takes to ask again
            return {'number': next(numbers)}
        self.answer(slow)
        self.assertEqual(self.ask(), {'number': 0})
        self.assertEqual(len(self.asked), 1)
        # The answer got lost, and the question comes once more.
        name = next(iter(self.ben.answered))
        self.ben.answered[name][2] -= 10
        call = self.anna.calls[name[1]] = calls._Call(nostr.public_key(BEN))
        self.anna.send(nostr.public_key(BEN), {'q': name[1], 'to': 'arcade', 'at': int(time.time())}, {})
        self.assertTrue(call.done.wait(5))
        self.assertEqual(call.answer, {'ok': {'number': 0}})
        self.assertEqual(len(self.asked), 1)

    def test_refusals_and_faults(self):
        self.copies(self.web_relay())

        def refuse(body):
            raise calls.Refused('The table is full.') if body.get('full') else RuntimeError('secret detail')
        self.answer(refuse)
        error = self.refusal({'full': 1})
        self.assertEqual((str(error), error.is_known), ('The table is full.', True))
        error = self.refusal()
        self.assertNotIn('secret', str(error))
        self.assertFalse(error.is_known)
        self.assertIn('can\'t do this', str(self.refusal(service='nothing')))
        with self.assertRaises(calls.CallError):
            self.ask({'long': 'x' * 200_000})

    def test_nobody_there(self):
        self.copies(self.web_relay())
        self.ben.listening_since = None
        self.answer(dict)
        error = self.refusal(timeout=0.8)
        self.assertEqual((str(error), error.is_known), (calls.NOT_REACHED, False))
        self.assertEqual(self.asked, [])

    def test_many_at_once(self):
        self.copies(self.web_relay())
        self.answer(lambda body: {'n': body['n']})
        found = []
        threads = [threading.Thread(target=lambda n=n: found.append((n, self.ask({'n': n})['n']))) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(found), [(n, n) for n in range(8)])

    def take(self, at, number='a' * 32):
        with patch.object(self.ben, '_reply') as reply, patch.object(self.ben, '_work_out') as work:
            self.ben._take('site', number, 'arcade', at, {})
            time.sleep(0.05)
        return work.called, reply.call_args and reply.call_args[0][2]

    def test_old_questions_and_those_from_before_a_restart(self):
        self.copies(self.web_relay())
        self.answer(dict)
        now = int(time.time())
        self.assertEqual(self.take(now - 100), (False, None))
        self.assertEqual(self.take(self.ben.listening_since), (False, None))
        called, answer = self.take(now + 200)
        self.assertFalse(called)
        self.assertIn('clocks', answer['no'])
        self.assertEqual(self.take(now), (True, None))
        self.assertEqual(self.take(now), (False, None))  # it is being worked out

    def test_one_copy_can_not_take_all_the_time(self):
        self.copies(self.web_relay())
        self.answer(dict)
        now = int(time.time())
        with patch.object(calls, 'MAX_AT_ONCE', 2):
            answers = [self.take(now, f'{number:032x}') for number in range(3)]
        self.assertEqual([called for called, _answer in answers], [True, True, False])
        self.assertIn('too many', answers[2][1]['no'])

    def test_an_answer_from_somebody_else_does_not_count(self):
        self.copies(self.web_relay())
        call = self.anna.calls['b' * 32] = calls._Call('f' * 64)
        self.ben.send(nostr.public_key(ANNA), {'a': 'b' * 32}, {'ok': {}})
        self.assertFalse(call.done.wait(0.5))

    def test_nonsense_is_ignored(self):
        self.copies(self.web_relay())
        self.answer(dict)
        good = {'v': 1, 'q': 'c' * 32, 'to': 'arcade', 'at': int(time.time()), 'n': 0, 'of': 1, 'text': '{}'}
        with patch.object(self.ben, '_take') as take:
            for change in (
                {}, {'v': 2}, {'q': 'x'}, {'n': 1}, {'n': -1}, {'of': 1000}, {'of': '1'}, {'text': 5}, {'text': '['},
                {'text': '[]'}, {'to': None}, {'at': 'now'}, {'n': True, 'of': 2},
            ):
                text = json.dumps({**good, **change})
                self.ben.received(nostr.make_event(
                    ANNA, calls.KIND_CALL, nostr.encrypt(ANNA, nostr.public_key(BEN), text), [['p', nostr.public_key(BEN)]],
                ))
            self.ben.received(nostr.make_event(ANNA, calls.KIND_CALL, 'not encrypted', []))
        self.assertEqual(take.call_count, 1)

    def test_connections_close_when_nobody_uses_them(self):
        self.copies(self.web_relay(), self.socket_relay())
        lines = list(self.anna.lines.values())
        self.anna.used_until = 0
        self.anna.tidy()
        for line in lines:
            line.join(3)
            self.assertFalse(line.is_alive())
        self.ben.used_until = 0
        self.ben.tidy()
        self.assertEqual(len(self.ben.lines), 2)  # it answers

    def test_sharing_is_off(self):
        error = self.refusal()
        self.assertTrue(error.is_known)
