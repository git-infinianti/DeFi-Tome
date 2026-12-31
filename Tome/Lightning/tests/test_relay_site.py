import json
import time

from django.test import TestCase, override_settings
from django.urls import reverse
from unittest.mock import patch

from Lightning import nostr, relay_site, relays

ANNA, BEN = nostr.new_key(), nostr.new_key()
NOW = 1_800_000_000


def note(content='x', at=NOW, key=ANNA, kind=relay_site.KIND_DATA, d='a', topic='defi-tome-swap'):
    return nostr.make_event(key, kind, content, [['d', d], ['t', topic]], at)


class RelaySiteTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(relay_site, 'store', relay_site.Store()))
        self.enterContext(patch.object(relay_site, 'limit', relay_site.Limit()))
        self.enterContext(override_settings(EVRLIGHT_RELAYS=['http://127.0.0.1:1/relay/']))

    def put(self, *events, now=NOW, who='a'):
        """What the relay says to each one: '' when it is kept."""
        return [reason for _ok, _id, _taken, reason in relay_site.answer([['EVENT', event] for event in events], who, now)]

    def get(self, now=NOW, **wanted):
        lines = list(relay_site.answer([['REQ', 's', wanted]], 'a', now))
        self.assertEqual(lines[-1][0], 'EOSE')
        return [line[2] for line in lines[:-1]]

    def test_keeps_and_finds_newest_first(self):
        first, second = note('1', NOW - 5), note('2', d='b')
        self.assertEqual(self.put(first, second), ['', ''])
        self.assertEqual(self.get(kinds=[relay_site.KIND_DATA]), [second, first])
        self.assertEqual(self.get(**{'#t': ['defi-tome-swap'], 'limit': 1}), [second])
        self.assertEqual(self.get(**{'#t': ['defi-tome-pools']}), [])
        self.assertEqual(self.get(authors=[nostr.public_key(BEN)]), [])

    def test_a_newer_note_takes_the_place_of_the_older_one(self):
        old, new = note('old', NOW - 5), note('new')
        self.put(new)
        self.assertTrue(self.put(old)[0].startswith('duplicate:'))
        self.assertTrue(self.put(new)[0].startswith('duplicate:'))
        self.assertEqual(self.get(), [new])
        self.put(theirs := note('theirs', key=BEN))
        self.assertCountEqual(self.get(), [new, theirs])

    def test_refuses_what_does_not_belong_here(self):
        forged = {**note(), 'content': 'changed'}
        for event in (
            forged, {}, 'text', None, note(topic='cats'), note(kind=1), note(at=NOW - 4000), note(at=NOW + 700),
            note('x' * 62_000),
        ):
            self.assertRegex(self.put(event)[0], '^(invalid|blocked):')
        self.assertEqual(self.get(), [])

    def test_messages_and_calls_go_sooner(self):
        message = nostr.make_event(ANNA, nostr.KIND_MESSAGE, 'x', [['p', 'f' * 64]], NOW)
        call = nostr.make_event(ANNA, relay_site.KIND_CALL, 'x', [['p', 'f' * 64]], NOW)
        self.put(message, call, kept := note())
        self.assertEqual(self.get(now=NOW + 70, limit=9), sorted([message, kept], key=lambda event: event['id']))
        self.assertEqual(self.get(now=NOW + 700), [kept])
        self.assertEqual(self.get(now=NOW + 4000), [])

    def test_one_author_can_not_push_others_out(self):
        theirs = note(key=BEN)
        self.put(theirs)
        with patch.object(relay_site, 'MAX_FROM_ONE_KEY', 3):
            self.put(*(note(d=str(number), at=NOW - 10 + number) for number in range(5)))
            calls = [nostr.make_event(ANNA, relay_site.KIND_CALL, str(number), [], NOW) for number in range(5)]
            self.put(*calls)
        kept = self.get()
        self.assertIn(theirs, kept)
        self.assertEqual(sorted(event['tags'][0][1] for event in kept if event['kind'] == relay_site.KIND_DATA and event != theirs), ['2', '3', '4'])
        self.assertEqual(sum(event['kind'] == relay_site.KIND_CALL for event in kept), 3)

    def test_memory_has_an_end(self):
        with patch.object(relay_site, 'MAX_STORED_BYTES', 30_000):
            self.put(*(note('x' * 9000, d=str(number)) for number in range(6)))
        self.assertLessEqual(relay_site.store.size, 30_000)
        self.assertEqual({event['tags'][0][1] for event in self.get()}, {'3', '4', '5'})
        self.assertEqual(relay_site.store.size, sum(entry[1] for entry in relay_site.store.events.values()))

    def test_only_what_is_new_since_the_last_time(self):
        self.put(note(d='1'))
        *_found, end = relay_site.answer([['REQ', 's', {}]], 'a', NOW)
        self.put(new := note(d='2', at=NOW - 30))
        self.assertEqual(self.get(after=end[2]), [new])

    def test_too_many_notes_from_one_visitor(self):
        with patch.object(relay_site, 'MAX_NEW_EVENTS', 2):
            self.assertEqual(self.put(note(d='1'), note(d='2')), ['', ''])
            self.assertEqual(self.put(note(d='3')), ['rate-limited: slow down'])
            self.assertEqual(self.put(note(d='3'), who='b'), [''])
            self.assertEqual(self.put(note(d='4'), now=NOW + 61), [''])

    # The address itself

    def post(self, value, **headers):
        body = value if isinstance(value, bytes) else json.dumps(value)
        return self.client.post(reverse('relay'), body, content_type='application/json', headers=headers)

    def test_one_request_carries_both_ways(self):
        event = note(at=int(time.time()))
        response = self.post([['EVENT', event], ['REQ', 's', {'kinds': [relay_site.KIND_DATA]}]])
        lines = [json.loads(line) for line in response.content.splitlines()]
        self.assertEqual(lines[0], ['OK', event['id'], True, ''])
        self.assertEqual(lines[1], ['EVENT', 's', event])
        self.assertEqual(lines[2][:2], ['EOSE', 's'])
        self.assertFalse(response.cookies)

    def test_requests_that_make_no_sense(self):
        for value in (
            b'', b'{', {}, [1], [['REQ']], [['CLOSE', 's']], [['REQ', 's', 5]], [['REQ', 's', {'kinds': ['x']}]],
            [['REQ', 's', {'#t': 'x'}]], [['REQ', 's', {'search': 'x'}]], [['REQ', 's'], ['REQ', 's']],
            [['REQ', 's', *[{}] * 11]], [['EVENT', {}, 1]], [['EVENT', {}]] * 502,
        ):
            self.assertIn(self.post(value).status_code, (400, 413), value)
        with patch.object(relay_site, 'MAX_REQUEST_BYTES', 10):
            self.assertEqual(self.post([['REQ', 's', {}]]).status_code, 413)

    def test_visitors_are_told_apart_behind_cloudflare(self):
        with patch.object(relay_site, 'MAX_REQUESTS', 1):
            self.assertEqual(self.post([], **{'CF-Connecting-IP': '1.1.1.1'}).status_code, 200)
            self.assertEqual(self.post([], **{'CF-Connecting-IP': '1.1.1.1'}).status_code, 429)
            self.assertEqual(self.post([], **{'CF-Connecting-IP': '2.2.2.2'}).status_code, 200)

    def test_a_person_who_looks_and_a_site_without_sharing(self):
        self.assertContains(self.client.get(reverse('relay')), 'relay of a DeFi Tome site')
        with self.settings(EVRLIGHT_RELAYS=[]):
            self.assertFalse(relays.is_configured())
            self.assertEqual(self.post([]).status_code, 404)
