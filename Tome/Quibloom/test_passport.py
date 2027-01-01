"""The passport of a quib: its whole life, each stamp with the record that proves it (passport.py)."""
import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from Chain.models import ChainAction
from Frontier.models import Deed, EVR
from Frontier.tests.test_daycare import DAY, MINUTE, DaycareCase
from Quibery.models import Entry, Seal, Vault

from . import art, passport
from .models import Payout, ProofEntry, Quib, QuibMove
from .test_views import PageTestCase

METADATA = {
    'name': 'A quib', 'description': 'One of a kind.', 'issuer': 'Quibloom on defitome.com', 'keywords': 'evrmore, unique, quibloom',
    'evrmore_asset': {'kind': 'Unique asset', 'use': 'A pet of Quibloom.', 'proof': 'quibloom: the draw, which anyone can do again.'},
    'quibloom': {'draw': 'here'},
}


class PassportTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.meadow = self.garden()
        self.ipfs = patch('Quibloom.passport.KuboAPIUploader.download_json', side_effect=ValueError('IPFS is off.'))
        self.ipfs_read = self.ipfs.start()
        self.addCleanup(self.ipfs.stop)

    def passport(self, quib, **query):
        response = self.client.get(reverse('quibloom_passport', args=[quib.pk]), query)
        self.assertEqual(response.status_code, 200)
        return response

    def test_anyone_can_read_it_and_it_names_nobody(self):
        quib = self.quib(self.meadow)
        self.client.logout()
        page = self.passport(quib).content.decode()
        for text in (art.title(quib.traits), quib.asset, 'Its first owner', 'They paid for it.', 'Made', 'The transaction'):
            self.assertIn(text, page)
        self.assertNotIn('anna', page)
        # Each stamp leads to the network.
        txid = quib.moves.get().action.txid
        self.assertIn(reverse('transaction_detail', args=[txid]), page)

    def test_its_page_links_to_it(self):
        quib = self.quib(self.meadow)
        self.assertIn(reverse('quibloom_passport', args=[quib.pk]), self.page('quibloom_quib', quib.pk))

    def test_a_quib_nobody_paid_for_has_none(self):
        quib = self.quib(self.meadow, status=Quib.STATUS_OFFERED)
        self.assertEqual(self.client.get(reverse('quibloom_passport', args=[quib.pk])).status_code, 404)

    def test_an_egg_gives_nothing_away(self):
        quib = self.quib(self.meadow, status=Quib.STATUS_OUT, hatched=False)
        quib.image_cid = 'QmPicture'
        quib.save()
        page = self.passport(quib).content.decode()
        self.assertIn('An egg', page)
        for secret in (art.title(quib.traits), quib.secret, 'QmPicture', 'QmQuib', 'What its metadata says'):
            self.assertNotIn(secret, page)
        self.ipfs_read.assert_not_called()

    def test_owners_are_counted_in_the_order_they_had_it(self):
        quib = self.quib(self.meadow, status=Quib.STATUS_OUT)
        self.move(quib, QuibMove.KIND_TAKE_OUT)
        ben = User.objects.create_user('ben', password='pw')
        other = self.garden('Brook')
        quib.keeper = other.keepers.create(user=ben)
        quib.garden = other
        quib.save()
        self.move(quib, QuibMove.KIND_BRING_IN)
        found = passport.life(quib)
        self.assertEqual(found['owners'], 2)
        owners = [stamp.title for stamp in found['stamps'] if stamp.chapter == 'owners']
        self.assertEqual(owners, ['Its first owner', 'Its second owner'])
        games = [stamp.title for stamp in found['stamps'] if stamp.chapter == 'games']
        self.assertEqual(games, ['Taken out of Meadow to a wallet', 'Brought into Brook'])
        page = self.passport(quib).content.decode()
        self.assertNotIn('ben', page)
        self.assertIn('every transfer there is on the network', page)

    def test_a_move_that_did_not_go_through_is_left_out(self):
        quib = self.quib(self.meadow, status=Quib.STATUS_OUT)
        self.move(quib, QuibMove.KIND_TAKE_OUT, status=ChainAction.STATUS_FAILED)
        self.assertEqual([stamp.chapter for stamp in passport.life(quib)['stamps']], ['born', 'owners'])

    def test_grown_up_in_quibloom_with_the_payout_that_proves_it(self):
        quib = self.quib(self.meadow)
        payout = Payout.objects.create(keeper=quib.keeper, amount=1, action=self.action(), proof_cid='QmPayout', proof={})
        ProofEntry.objects.create(keeper=quib.keeper, kind=ProofEntry.KIND_GROWN, amount_sats=10, payout=payout,
                                  data={'form': 'bloomquib', 'care_until': 1_800_000_000, 'quib': quib.asset, 'pace': 100})
        found = passport.life(quib)
        self.assertEqual(found['raised'], 'Grew up in Meadow')
        raised = next(stamp for stamp in found['stamps'] if stamp.chapter == 'raised')
        self.assertIn('Bloomquib', raised.detail)
        self.assertEqual(raised.proofs[0].url, reverse('quibloom_proof', args=[payout.pk]))
        self.assertIn(passport.ipfs_url('QmPayout'), self.passport(quib).content.decode())

    def test_a_keepers_mark_counts_its_care(self):
        quib = self.quib(self.meadow)
        ProofEntry.objects.create(keeper=quib.keeper, kind=ProofEntry.KIND_CARE, amount_sats=10, data={'quib': quib.asset, 'pet': {}})
        mark = ChainAction.objects.create(
            user=self.user, kind='keeper_mark', summary='Mark', status=ChainAction.STATUS_CONFIRMED, txid='ab' * 32,
            details={'badge': '#PRACTICE_KEEP/#STEADY', 'proof_cid': 'QmMark', 'days': 90},
        )
        # A mark of somebody else, who never looked after it, does not count.
        ChainAction.objects.create(
            user=User.objects.create_user('ben'), kind='keeper_mark', summary='Mark', status=ChainAction.STATUS_CONFIRMED, txid='cd' * 32,
            details={'badge': '#PRACTICE_KEEP/#ELDER', 'proof_cid': 'QmOther', 'days': 365},
        )
        marks = [stamp for stamp in passport.life(quib)['stamps'] if stamp.chapter == 'marks']
        self.assertEqual([stamp.title for stamp in marks], ['Its care counted toward Steady keeper'])
        self.assertEqual([proof.value for proof in marks[0].proofs], [mark.txid, '#PRACTICE_KEEP/#STEADY', 'QmMark'])

    def test_quibery_desks_with_their_record_and_the_seal_they_helped_earn(self):
        quib = self.quib(self.meadow, status=Quib.STATUS_OUT)
        vault = Vault.objects.create(network_mode='testnet', user=self.user)
        now = int(timezone.now().timestamp())
        Entry.objects.create(vault=vault, number=1, kind='seat', data={'desk': 'teller', 'quib': quib.asset, 'at': now - 120}, hash='1' * 64)
        Seal.objects.create(vault=vault, rank=1, asset='PRACTICE#SEAL-1', metadata_cid='QmSeal', head='1' * 64, action=self.action())
        Entry.objects.create(vault=vault, number=2, kind='unseat', data={'desk': 'teller', 'quib': quib.asset, 'at': now + 60, 'why': 'moved'},
                             hash='2' * 64, before='1' * 64)
        # Made after it left the desk: not its work.
        later = Seal.objects.create(vault=vault, rank=2, asset='PRACTICE#SEAL-2', head='2' * 64, action=self.action())
        Seal.objects.filter(pk=later.pk).update(created_at=timezone.now() + timedelta(minutes=5))
        desks = [stamp for stamp in passport.life(quib)['stamps'] if stamp.chapter == 'desks']
        self.assertEqual([stamp.title for stamp in desks],
                         ['Sat down at the teller\'s desk', 'Helped earn a Quibery seal of rank 1', 'Left the teller\'s desk'])
        self.assertEqual(desks[0].proofs[0].value, '1' * 64)
        self.assertEqual(passport.life(quib)['owners'], 1)

    def test_what_its_metadata_says(self):
        quib = self.quib(self.meadow)
        self.ipfs_read.side_effect = None
        self.ipfs_read.return_value = {**METADATA, 'symbol': quib.asset}
        page = self.passport(quib).content.decode()
        for text in ('Quibloom on defitome.com', 'A pet of Quibloom.', 'Unique asset', 'In it'):
            self.assertIn(text, page)

    def test_when_ipfs_is_off_it_says_so_and_links_the_metadata(self):
        quib = self.quib(self.meadow)
        page = self.passport(quib).content.decode()
        self.assertIn('can\'t be read right now', page)
        self.assertIn(passport.ipfs_url('QmQuib'), page)

    def test_as_json_with_whole_links(self):
        quib = self.quib(self.meadow)
        cache.clear()
        document = json.loads(self.passport(quib, file=1).content)
        self.assertEqual((document['kind'], document['asset'], document['owners']), ('quib passport', quib.asset, 1))
        born = next(chapter for chapter in document['chapters'] if chapter['key'] == 'born')
        proof = born['stamps'][0]['proofs'][0]
        self.assertEqual(proof['kind'], 'tx')
        self.assertTrue(proof['url'].startswith('http://testserver/'))
        self.assertEqual([chapter['key'] for chapter in document['chapters']], [key for key, _title, _about in passport.CHAPTERS])


class PassportTownTests(DaycareCase):
    """A quib raised in the daycare of a town, and the grown quib that raised it, each with the deeds of the town."""

    def test_raised_in_the_daycare_and_by_whom(self):
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        nurse = self.caretaker(ben)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        self.wait(7 * DAY)
        self.do(ann, 'gather', resident=baby.pk, good='berry', hours=1)
        self.wait(2 * 3600)
        self.assertGreater(self.has(ben, EVR), 0)
        quib, nurse_quib = Quib.objects.get(pk=baby.quib_id), Quib.objects.get(pk=nurse.quib_id)

        found = passport.life(quib)
        self.assertEqual(found['raised'], f'Grew up in the daycare of {self.land.title}')
        chapters = {chapter['key']: [stamp.title for stamp in chapter['stamps']] for chapter in found['chapters']}
        self.assertIn(f'Arrived in {self.land.title}', chapters['towns'])
        self.assertIn(f'Worked in {self.land.title}', chapters['towns'])
        self.assertEqual(chapters['daycare'][0], f'Came to the daycare of {self.land.title}')
        self.assertIn(f'Got a caretaker in {self.land.title}', chapters['daycare'])
        grown = next(stamp for stamp in found['stamps'] if stamp.chapter == 'raised')
        self.assertEqual(grown.other['url'], reverse('quibloom_passport', args=[nurse_quib.pk]))
        deed = grown.proofs[0]
        self.assertEqual(deed.kind, 'deed')
        self.assertTrue(Deed.objects.filter(land=self.land, digest=deed.value).exists())
        self.assertEqual(deed.url, reverse('frontier_record', args=[self.land.pk]))

        raised = [stamp for stamp in passport.life(nurse_quib)['stamps'] if stamp.chapter == 'daycare']
        self.assertEqual([stamp.title for stamp in raised], [f'Raised a quibling in {self.land.title}'])
        self.assertEqual(raised[0].other['url'], reverse('quibloom_passport', args=[quib.pk]))

    def test_every_town_stamp_names_a_deed_of_that_turn(self):
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        self.caretaker(ben)
        self.do(ann, 'daycare_pay', resident=baby.pk, days=7)
        self.wait(7 * DAY + MINUTE)
        quib = Quib.objects.get(pk=baby.quib_id)
        for stamp in passport.life(quib)['stamps']:
            if stamp.chapter in ('towns', 'daycare', 'raised'):
                deeds = [proof for proof in stamp.proofs if proof.kind == 'deed']
                self.assertTrue(deeds, stamp.title)
                for proof in deeds:
                    if proof.value:
                        self.assertTrue(Deed.objects.filter(land=self.land, digest=proof.value).exists())

    def test_the_page_of_a_town_quib(self):
        ann, ben = self.player(evr=10), self.player()
        baby = self.young(ann)
        self.caretaker(ben)
        quib = Quib.objects.get(pk=baby.quib_id)
        with patch('Quibloom.passport.KuboAPIUploader.download_json', side_effect=ValueError('off')):
            response = self.client.get(reverse('quibloom_passport', args=[quib.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn(f'Came to the daycare of {self.land.title}', response.content.decode())
