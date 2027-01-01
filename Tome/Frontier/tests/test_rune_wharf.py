"""Runes on their way between a town and a wallet."""
from unittest.mock import patch

from django.urls import reverse

from Frontier import deeds, open as opening, rune_wharf, runes, wharf
from Frontier.clock import HOUR
from Frontier.models import EVR as EVR_UNIT, Deed, Rune, RunePassage
from Frontier.turn import take_turn
from Media.asset_metadata import read_asset_metadata
from Media.kubo_api import StorageUnavailable
from Chain.actions import fail_action
from Chain.chain import EVR, ChainError, to_sats
from Chain.models import ChainAction
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from .network import NetworkCase
from .test_open import MIXED
from .test_pages import PageCase


@deeds.deed('test_rune')
def _rune(turn, data):
    lasts = runes.LEVELS[data['level']].lasts
    return Rune.objects.create(
        land=turn.land, settler=turn.settler, kind=data['kind'], level=data['level'], left=lasts, full=lasts, maker_id=data['maker'], made_at=turn.now)


class Runes:
    """What both kinds of tests need: a town, and a rune of anna."""

    def set_up_rune(self):
        self.stored = []

        def keep(document):
            self.stored.append(document)
            return self.store(document)
        for target, stand_in in {'store_asset_metadata': keep}.items():
            patcher = patch(f'Frontier.rune_wharf.{target}', stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch('Frontier.rune_wharf.KuboAPIUploader.upload_bytes', self.upload)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.quib = self.grown(self.anna)
        for user in (self.anna, self.ben):
            self.ledger[user.username, EVR] = to_sats(100)
            wharf.bring(self.land, user, EVR_UNIT, '10')
        self.confirm()

    def rune(self, user=None, kind='harvest', level=2):
        settler = self.land.settlers.get(user=user or self.anna)
        data = {'kind': kind, 'level': level, 'maker': self.quib.pk}
        with take_turn(self.land, settler, deed=('test_rune', data)) as turn:
            return _rune(turn, data)


class RuneWharfTests(Runes, NetworkCase):
    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED)
        self.set_up_rune()

    def refuses(self, text, do, *args):
        with self.assertRaisesMessage(ChainError, text):
            do(*args)

    def test_evr_comes_and_goes(self):
        self.assertEqual((self.in_town(self.land, self.anna, EVR_UNIT), self.held(self.land.pot.address, EVR)), (10, 20))
        self.check_books(self.land)
        wharf.take(self.land, self.anna, EVR_UNIT, '4')
        self.confirm()
        self.assertEqual((self.in_town(self.land, self.anna, EVR_UNIT), self.held(self.land.pot.address, EVR)), (6, 16))
        self.check_books(self.land)
        self.refuses('', wharf.take, self.land, self.anna, EVR_UNIT, '6.1')

    def test_out_to_a_wallet_and_in_by_somebody_else(self):
        rune, evr = self.rune(), self.held('anna', EVR)
        passage = rune_wharf.take_out(self.land, self.anna, rune.pk)
        rune.refresh_from_db()
        self.assertEqual((rune.status, rune.settler.user, self.held('anna', rune.asset)), (Rune.LEAVING, self.anna, 1))
        self.assertRegex(rune.asset, r'#RUNE-[0-9A-F]{8}$')
        self.assertGreaterEqual(evr - self.held('anna', EVR), 5)
        self.refuses('on its way', rune_wharf.take_out, self.land, self.anna, rune.pk)
        document = self.stored[-1]
        self.assertEqual(read_asset_metadata(document, rune.asset).problems, ())
        self.assertEqual((document['name'], document['quib_frontier']['percent'], document['quib_frontier']['hours']), ('Rare Harvest rune', 15, 400))
        self.confirm()
        rune.refresh_from_db()
        self.assertEqual((rune.status, rune.settler), (Rune.OUT, None))
        self.assertIsNotNone(RunePassage.objects.get(pk=passage.pk).settled_at)
        # Sold on the market.
        self.ledger['anna', rune.asset], self.ledger['ben', rune.asset] = 0, to_sats(1)
        self.refuses('not in your wallet', rune_wharf.bring_in, self.land, self.anna, rune.asset)
        asset = rune.asset
        rune_wharf.bring_in(self.land, self.ben, asset)
        self.assertEqual(self.held('ben', asset), 0)
        self.refuses('not a rune of this town', rune_wharf.bring_in, self.land, self.ben, asset)
        self.confirm()
        rune.refresh_from_db()
        self.assertEqual((rune.status, rune.settler.user, rune.asset), (Rune.HERE, self.ben, ''))
        # It is as new, so it can leave again, under another name.
        rune_wharf.take_out(self.land, self.ben, str(rune.pk))
        rune.refresh_from_db()
        self.assertNotEqual(rune.asset, asset)

    def test_it_says_what_it_is_and_pays_its_maker_where_tolls_work(self):
        from types import SimpleNamespace
        from Chain.chain import AtomicTransaction
        issued, original = [], AtomicTransaction.issue_asset

        def spy(build, *args, **kwargs):
            issued.append(dict(kwargs))
            kwargs.pop('toll', None), kwargs.pop('toll_address', None)
            return original(build, *args, **kwargs)
        rune = self.rune()
        with patch.object(AtomicTransaction, 'issue_asset', spy), patch('Frontier.rune_wharf.tolls_work', return_value=True), \
                patch('Frontier.rune_wharf.user_party', lambda user: SimpleNamespace(change=f'home-{user.username}')):
            rune_wharf.take_out(self.land, self.anna, rune.pk)
        self.assertEqual((issued[-1]['toll'], issued[-1]['toll_address']), (rune_wharf.RUNE_TOLL, 'home-anna'))
        document = self.stored[-1]
        self.assertIn('goes to the owner of the artisan', document['description'])
        self.assertEqual(document['evrmore_asset']['type'], 'Unique asset')
        self.assertIn('quib_frontier', document['evrmore_asset']['proof'])
        self.assertIn('evrmore', document['keywords'])

    def test_no_toll_where_tolls_do_not_work(self):
        from Chain.chain import AtomicTransaction
        issued, original = [], AtomicTransaction.issue_asset

        def spy(build, *args, **kwargs):
            issued.append(dict(kwargs))
            return original(build, *args, **kwargs)
        with patch.object(AtomicTransaction, 'issue_asset', spy), patch('Frontier.rune_wharf.tolls_work', return_value=False):
            rune_wharf.take_out(self.land, self.anna, self.rune().pk)
        self.assertNotIn('toll', issued[-1])
        self.assertNotIn('artisan that made it', self.stored[-1]['description'])

    def test_what_cannot_leave(self):
        rune = self.rune()
        self.refuses('not in your bag', rune_wharf.take_out, self.land, self.ben, rune.pk)
        for wrong in (None, 'x', -1, 1.5, [], '9' * 40, 10 ** 30):
            with self.subTest(wrong), self.assertRaises(ChainError):
                rune_wharf.take_out(self.land, self.anna, wrong)
        Rune.objects.filter(pk=rune.pk).update(left=rune.full - HOUR)
        self.refuses('never used', rune_wharf.take_out, self.land, self.anna, rune.pk)
        Rune.objects.filter(pk=rune.pk).update(left=rune.full)
        self.ledger['anna', EVR] = to_sats(4)
        self.refuses('for the new asset', rune_wharf.take_out, self.land, self.anna, rune.pk)
        self.ledger['anna', EVR] = to_sats(40)
        with patch('Frontier.rune_wharf.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.refuses('Nothing was paid', rune_wharf.take_out, self.land, self.anna, rune.pk)
        self.assertEqual(self.held('anna', EVR), 40)
        self.refuses('not a rune of this town', rune_wharf.bring_in, self.land, self.anna, 'ROOT#RUNE-00000000')
        self.refuses('not a rune of this town', rune_wharf.bring_in, self.land, self.anna, '')

    def test_failures_are_taken_back(self):
        rune = self.rune()
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', rune_wharf.take_out, self.land, self.anna, rune.pk)
        rune.refresh_from_db()
        self.assertEqual((rune.status, rune.asset, rune.settler.user), (Rune.HERE, '', self.anna))
        self.answers = [BroadcastUncertain('lost')]
        rune_wharf.take_out(self.land, self.anna, rune.pk)
        fail_action(ChainAction.objects.latest('id'), 'lost')
        rune.refresh_from_db()
        self.assertEqual(rune.status, Rune.HERE)
        rune_wharf.take_out(self.land, self.anna, rune.pk)
        self.confirm()
        rune.refresh_from_db()
        self.answers = [BroadcastUncertain('lost')]
        rune_wharf.bring_in(self.land, self.anna, rune.asset)
        fail_action(ChainAction.objects.latest('id'), 'lost')
        rune.refresh_from_db()
        self.assertEqual((rune.status, rune.settler), (Rune.OUT, None))

    def test_sold_in_town_while_it_leaves(self):
        rune, publish = self.rune(), rune_wharf._publish

        def slow(*args):
            Rune.objects.filter(pk=rune.pk).update(settler=self.land.settlers.get(user=self.ben))
            return publish(*args)
        with patch('Frontier.rune_wharf._publish', slow):
            self.refuses('not yours any more', rune_wharf.take_out, self.land, self.anna, rune.pk)
        self.assertFalse(RunePassage.objects.exists())

    def test_a_paused_town(self):
        rune = self.rune()
        opening.pause(self.land)
        rune_wharf.take_out(self.land, self.anna, rune.pk)
        self.confirm()
        rune.refresh_from_db()
        self.assertEqual(rune.status, Rune.OUT)
        self.land.refresh_from_db()
        self.refuses('paused', rune_wharf.bring_in, self.land, self.anna, rune.asset)

    def test_all_of_it_is_in_the_record(self):
        rune = self.rune()
        rune_wharf.take_out(self.land, self.anna, rune.pk)
        self.confirm()
        rune.refresh_from_db()
        rune_wharf.bring_in(self.land, self.anna, rune.asset)
        self.confirm()
        found = [body for body in Deed.objects.filter(land=self.land).order_by('number').values_list('body', flat=True) if '"rune_moves"' in body]
        self.assertEqual(len(found), 4)
        self.assertIn('"txid"', found[1])
        self.assertIn('"txid"', found[3])


class RunePageTests(Runes, PageCase):
    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED)
        self.set_up_rune()

    def test_the_wharf(self):
        self.client.force_login(self.anna)
        rune = self.rune()
        page = self.get('frontier_wharf', self.land.pk)
        self.assertContains(page, 'Rare Harvest rune')
        self.assertContains(page, 'images/frontier/rune_harvest_2.png')
        self.assertContains(page, reverse('frontier_rune_out', args=[self.land.pk]))
        rune_wharf.take_out(self.land, self.anna, rune.pk)
        self.assertContains(self.get('frontier_wharf', self.land.pk), 'data-wharf="waiting"')
        self.confirm()
        rune.refresh_from_db()
        with patch('Frontier.rune_wharf.wallet_runes', return_value=[rune]):
            page = self.get('frontier_wharf', self.land.pk)
        self.assertContains(page, 'Sell it on the market')
        self.assertContains(page, reverse('frontier_rune_in', args=[self.land.pk]))
