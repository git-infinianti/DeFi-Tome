"""Rare results and what becomes of them. Uses the small ledger of the other tests, and secrets that are known to win."""
import copy
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from django.core.cache import cache
from django.template import Context, Template
from django.urls import reverse

from Practice.actions import fail_action
from Practice.chain import EVR, NodeUnavailable, Party, PracticeError, to_sats
from Quibloom.test_coin import AHEAD, FEE
from User.testing import confirm_password_recently

from . import pixels, play, trophies, trophy_art
from .games import BY_SLUG, GAMES
from .models import Trophy
from .tests_bank import BankTestCase

WORD = 'a word'
# Game -> the secret of a book whose first round wins a trophy, and the moves for that.
WINS = {
    'blackjack': (37, ['']), 'lucky-lanterns': (2847, ['']), 'night-garden': (1360, ['']), 'tide-pool': (2105, ['']),
    'starfall': (1592, ['']), 'light-drop': (136, ['high']), 'scratch': (114, ['']), 'video-poker': (30, ['', [0, 1, 2, 3, 4]]),
    'three-card': (3821, ['', 'raise']), 'high-low': (258, ['', 'lower', 'lower']),
}


class TrophyTestCase(BankTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.files, self.pictures = {}, []
        for target, stand_in in {
            'Lucky.trophies.spendable_outputs': self.outputs,
            'Lucky.trophies.user_party': lambda user: Party({user.username: 'key'}, user.username),
            'Lucky.trophies.user_addresses': lambda user: [user.username],
            'Lucky.trophies.call': self.call,
            'Lucky.trophies.store_asset_metadata': self.store_file,
            'Lucky.trophies.KuboAPIUploader.upload_bytes': self.upload,
            'Lucky.trophies.KuboAPIUploader.download_json': lambda _kubo, cid: self.files[cid],
            'Practice.page.refresh_actions': lambda user: None,
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.house = self.open_house()
        self.give(self.house, 1000)
        self.ledger['anna', EVR] = to_sats(20)

    def store_file(self, document):
        cid = f'win{len(self.files) + 1}'
        self.files[cid] = document
        return cid

    def upload(self, content, **_options):
        self.pictures.append(content)
        return SimpleNamespace(cid='QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG')

    def win(self, slug='blackjack', user=None):
        number, moves = WINS[slug]
        seat = self.seat(self.house, user)
        play.reveal(self.house, seat)
        seat.books.filter(revealed_at=None).delete()
        machine = None
        if BY_SLUG[slug].kind == 'slots':
            machine = self.house.machines.filter(game=slug).first() or self.machine(self.house, slug)
        with patch('Lucky.play.new_secret', return_value=f'{number:064x}'):
            round, result = play.start(self.house, self.seat(self.house, user), slug, to_sats(10), moves[0], WORD, machine and machine.pk)
        for made, move in enumerate(moves[1:], start=1):
            round, result = play.move(self.house, self.seat(self.house, user), round.pk, made, move)
        return Trophy.objects.get(round=round)

    def mint(self, trophy, user=None):
        made = trophies.mint(self.house, Trophy.objects.get(pk=trophy.pk), user or self.anna)
        # The ledger gives new assets no metadata by itself.
        self.cids[made.asset] = made.metadata_cid
        return made


class PictureTests(TrophyTestCase):
    def test_every_game_has_its_own_picture_and_the_same_facts_give_the_same_bytes(self):
        seen = set()
        for slug in WINS:
            trophy = self.win(slug)
            facts = trophies.facts(trophy)
            data = trophy_art.picture(facts)
            self.assertEqual(data, trophy_art.picture(copy.deepcopy(facts)))
            rows = pixels.read(data)
            self.assertEqual((len(rows), len(rows[0])), (512, 512))
            self.assertEqual(len(pixels.read(trophy_art.icon(facts))), 32)
            seen.add(data)
        self.assertEqual(len(seen), len(WINS))

    def test_level_decides_the_frame(self):
        facts = trophies.facts(self.win())
        self.assertEqual(len({trophy_art.picture({**facts, 'level': level}) for level in range(4)}), 4)

    def test_every_picture_of_a_slot_machine_is_there(self):
        for game in GAMES:
            self.assertIn(game.slug, trophy_art.SKIES)
            for name in getattr(game, 'art', {}).values():
                self.assertEqual(len(trophy_art.sprite(name)), 32)

    def test_multiples_are_never_rounded_up(self):
        from fractions import Fraction
        self.assertEqual([trophy_art._times(Fraction(*one)) for one in ((500, 1), (5, 2), (2629, 10), (99999, 1000))], ['500x', '2.5x', '262.9x', '99.9x'])


class MakingTests(TrophyTestCase):
    def test_making_one(self):
        trophy = self.win()
        self.assertEqual((trophy.status, trophy.level), ('won', 0))
        cost = trophies.cost(self.house, self.anna)
        self.assertEqual((cost['issue'], cost['enough']), (5, True))
        made = self.mint(trophy)
        self.assertEqual(made.status, 'making')
        self.assertRegex(made.asset, r'^PRACTICE#WIN-[0-9A-F]{8}$')
        # Anna pays, and has it in her wallet.
        self.assertEqual((self.payers[-1], self.ledger['anna', made.asset]), ('anna', to_sats(1)))
        self.assertEqual(self.ledger['anna', EVR], to_sats(15) - to_sats(FEE))
        self.assertIsNotNone(made.round.book.revealed_at)
        self.confirm()
        trophies.settle()
        made.refresh_from_db()
        self.assertEqual(made.status, 'made')
        with self.assertRaisesMessage(PracticeError, 'made already'):
            self.mint(made)

    def test_the_record_can_be_checked_by_anyone(self):
        made = self.mint(self.win('video-poker'))
        metadata = self.files[made.metadata_cid]
        self.assertNotIn('anna', str(metadata))
        self.assertEqual((metadata['symbol'], metadata['type']), (made.asset, 'Game trophy'))
        record = metadata['casino_win']
        self.assertEqual(trophies.check_win(record, made.asset)[0], True)
        for change in (
            {'secret': '00' * 32}, {'word': 'other'}, {'number': 2}, {'paid': record['paid'] + 1}, {'level': 1}, {'title': 'Better'},
            {'moves': ['', []]}, {'game': 'nothing'}, {'number': None}, {'bet': 'x'},
        ):
            self.assertIs(trophies.check_win({**record, **change}, made.asset)[0], False, change)
        self.assertIs(trophies.check_win(record, 'PRACTICE#WIN-00000000')[0], False)
        self.assertIs(trophies.check_win(None, made.asset)[0], False)
        # Not the fault of the trophy.
        self.assertIsNone(trophies.check_win({**record, 'games': 'older'}, made.asset)[0])

    def test_the_check_reads_the_asset(self):
        made = self.mint(self.win())
        self.assertIs(trophies.check_asset(self.house, made)[0], True)
        self.cids[made.asset] = 'another'
        self.assertIs(trophies.check_asset(self.house, made)[0], False)

    def test_one_that_never_happened_can_be_made_again(self):
        made = self.mint(self.win())
        name = made.asset
        fail_action(made.action, 'no')
        made.refresh_from_db()
        self.assertEqual((made.status, made.action, made.asset), ('won', None, name))
        self.units.pop(name, None)
        # Another payment, because the ledger only counts transactions.
        self.assertEqual(self.mint(made).asset, name)
        self.assertEqual(len(self.pictures), 1)

    def test_others_ahead_with_the_owner_token(self):
        self.answers = [AHEAD]
        self.assertEqual(self.mint(self.win()).status, 'making')

    def test_refusals(self):
        trophy = self.win()
        with self.assertRaisesMessage(PracticeError, 'Only the player who won'):
            self.mint(trophy, self.ben)
        with patch('Lucky.trophies.KuboAPIUploader.upload_bytes', side_effect=httpx.ConnectError('off')), \
                self.assertRaisesMessage(PracticeError, 'Nothing was paid'):
            self.mint(trophy)
        self.ledger['anna', EVR] = to_sats(1)
        with self.assertRaises(PracticeError):
            self.mint(trophy)
        trophy.refresh_from_db()
        self.assertEqual(trophy.status, 'won')

    def test_not_while_a_round_is_open_in_the_same_book(self):
        trophy = self.win()
        play.start(self.house, self.seat(self.house), 'high-low', to_sats(10), '', '')
        with self.assertRaisesMessage(PracticeError, 'Finish your open round first'):
            self.mint(trophy)
        trophy.round.book.refresh_from_db()
        self.assertIsNone(trophy.round.book.revealed_at)

    def test_an_open_round_of_a_later_book_is_in_nobodys_way(self):
        trophy = self.win()
        play.reveal(self.house, self.seat(self.house))
        play.start(self.house, self.seat(self.house), 'high-low', to_sats(10), '', WORD)
        self.assertEqual(self.mint(trophy).status, 'making')


class PageTests(TrophyTestCase):
    def setUp(self):
        super().setUp()
        self.trophy = self.win()
        self.client.force_login(self.anna)

    def url(self, name='lucky_trophy'):
        return reverse(name, args=[self.trophy.pk])

    def test_only_its_player_sees_it_before_it_is_made(self):
        self.assertContains(self.client.get(self.url()), 'Pay up to 5.')
        gallery = reverse('lucky_trophies', args=[self.house.pk])
        self.assertContains(self.client.get(gallery), self.trophy.title)
        for user in (self.ben, None):
            self.client.force_login(user) if user else self.client.logout()
            self.assertEqual(self.client.get(self.url()).status_code, 404)
            self.assertEqual(self.client.get(self.url('lucky_trophy_picture')).status_code, 404)
            self.assertNotContains(self.client.get(gallery), self.trophy.title)

    def test_making_it_asks_for_the_password(self):
        response = self.client.post(self.url('lucky_make_trophy'))
        self.assertContains(response, 'have your trophy made')
        self.trophy.refresh_from_db()
        self.assertEqual(self.trophy.status, 'won')
        confirm_password_recently(self.client)
        self.assertRedirects(self.client.post(self.url('lucky_make_trophy')), self.url())
        self.trophy.refresh_from_db()
        self.assertEqual(self.trophy.status, 'making')
        self.cids[self.trophy.asset] = self.trophy.metadata_cid
        self.confirm()
        self.client.logout()
        page = self.client.get(self.url())
        self.assertContains(page, 'The record is complete')
        self.assertContains(page, self.trophy.asset)
        self.assertNotContains(page, 'anna')
        self.assertNotContains(page, 'Sell or swap it')
        picture = self.client.get(self.url('lucky_trophy_picture'))
        self.assertEqual((picture['Content-Type'], picture.content[:4]), ('image/png', b'\x89PNG'))
        self.assertContains(self.client.get(reverse('lucky_trophies', args=[self.house.pk])), self.trophy.title)

    def test_nobody_else_can_have_it_made(self):
        self.client.force_login(self.ben)
        confirm_password_recently(self.client)
        self.assertEqual(self.client.post(self.url('lucky_make_trophy')).status_code, 404)
        self.assertEqual(self.client.get(self.url('lucky_make_trophy')).status_code, 405)

    def test_pages_work_without_the_network(self):
        with patch('Lucky.trophies.spendable_outputs', side_effect=NodeUnavailable('The node is off.')):
            self.assertContains(self.client.get(self.url()), 'The node is off.')
        made = self.mint(self.trophy)
        self.confirm()
        with patch('Lucky.trophies.call', side_effect=NodeUnavailable('The node is off.')):
            self.assertContains(self.client.get(self.url()), 'read the public record')
        self.assertContains(self.client.get(self.url()), 'Sell or swap it')
        self.assertEqual(made.pk, self.trophy.pk)

    def test_an_open_round_is_named_before_paying(self):
        play.start(self.house, self.seat(self.house), 'high-low', to_sats(10), '', '')
        self.assertContains(self.client.get(self.url()), 'Finish your open round first')

    def test_the_shelf(self):
        shelf = Template('{% load lucky_trophies %}{% trophies_of user %}')
        self.assertIn(self.trophy.title, shelf.render(Context({'user': self.anna})))
        self.assertEqual(shelf.render(Context({'user': self.ben})).strip(), '')
