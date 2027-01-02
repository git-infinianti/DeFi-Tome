"""Opening a town on the network, running it, and what goes wrong on the way."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from Frontier import clock, market, open as opening, wharf
from Frontier.models import BERRY, COIN, CRYSTAL, TIMBER, UNITS, Event, Land, Shipment
from Frontier.open import EXISTING, PlanError
from Media.asset_metadata import read_asset_metadata
from Media.kubo_api import StorageUnavailable
from Chain.ledger_testing import fake_storage
from Chain.actions import fail_action
from Chain.chain import EVR, AtomicTransaction, ChainError, to_sats
from Chain.models import ChainAction
from Quibloom.models import Outage
from Quibloom.test_coin import APPLES, FEE
from Tome.rpc_client import using_network_mode
from Wallet.models import WalletAddress
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from .network import GEMS, NetworkCase

MIXED = {COIN: {'from': EXISTING, 'coin': APPLES, 'deposit': '1000'}, CRYSTAL: {'from': EXISTING, 'coin': GEMS, 'deposit': '500000'}}


class OpeningTests(NetworkCase):
    def town(self, wares=None, title='Harbour Town', **options):
        return opening.create_land(self.staff, title, wares or {}, options)

    def test_four_new_assets(self):
        land = self.town()
        self.assertEqual((land.status, land.problem, land.ware_set.exclude(action=None).count()), ('setting_up', '', 4))
        self.assertEqual(self.held('staff', EVR), 1000 - 4 * (100 + FEE))
        opening.refresh_land(land)
        self.assertEqual(land.status, 'setting_up')
        self.confirm()
        opening.refresh_land(land)
        land = Land.objects.get(pk=land.pk)
        self.assertEqual((land.status, [ware.asset for ware in land.wares.values()]), (
            'open', ['PRACTICE/QUIBCOIN', 'PRACTICE/BERRY', 'PRACTICE/TIMBER', 'PRACTICE/CRYSTAL']))
        self.check_books(land)
        self.assertEqual([self.pot(land, unit) for unit in UNITS], [1_000_000, *[10_000_000] * 3])
        # The parts of the game had their turn.
        self.assertIsNotNone(market.spot(land, BERRY))
        self.assertEqual(land.events.filter(kind='opened').count(), 1)

    def test_the_metadata_follows_the_spec(self):
        land = self.town(wares={BERRY: {'about': 'Sweet ones.'}})
        self.assertEqual(len(self.metadata), 4)
        for ware, document in zip(land.wares.values(), self.metadata):
            read = read_asset_metadata(document, ware.asset)
            self.assertEqual((read.problems, set(read.extra)), ((), {'practice', 'evrmore_asset'}))
            self.assertEqual((document['evrmore_asset']['type'], document['evrmore_asset']['game']), ('Sub asset', 'Quib Frontier'))
            terms = document['practice']
            self.assertEqual((terms['rules_hash'], terms['pot'], terms['town']), (land.rules_hash, land.pot.address, 'Harbour Town'))
            self.assertNotIn('staff', str(document))
        self.assertEqual(self.metadata[1]['description'], 'Sweet ones.')
        self.assertIn('Harbour Town', self.metadata[0]['description'])
        self.assertEqual(opening.rules_hash(terms['options'], terms['coins']), land.rules_hash)

    def test_new_assets_follow_the_setting_for_new_coins(self):
        from Settings import coin_supply
        issued, original = [], AtomicTransaction.issue_asset

        def issue(build, *args, **kwargs):
            original(build, *args, **kwargs)
            issued.append(build.issue['reissuable'])
        with patch.object(AtomicTransaction, 'issue_asset', issue):
            land = self.town()
            self.assertEqual((issued, [terms['practice']['more_can_be_made'] for terms in self.metadata]), ([True] * 4, [True] * 4))
            self.assertTrue(all(land.ware_set.values_list('reissuable', flat=True)))
            with fake_storage():
                coin_supply.set_fixed(True, self.staff)
            issued.clear()
            self.town(title='Fixed Town', wares={unit: {'name': f'F{unit}'[:8]} for unit in UNITS})
            self.assertEqual((issued, [terms['practice']['more_can_be_made'] for terms in self.metadata[4:]]), ([True, False, False, False], [True, False, False, False]))

    def test_coins_that_exist(self):
        land = self.open_town(wares=MIXED)
        self.assertEqual((land.status, land.wares[COIN].units, land.wares[CRYSTAL].units, land.wares[COIN].is_new), ('open', 2, 0, False))
        self.assertEqual((self.held('staff', APPLES), self.held('staff', GEMS)), (0, 400_000))
        self.assertEqual(self.pot(land), 1000)
        self.check_books(land)

    def test_import_commits_identity_deposit_and_preserves_control_and_previous_metadata(self):
        self.cids[APPLES] = 'before'
        self.published['before'] = {'name': 'Apples', 'symbol': APPLES, 'description': 'Original details', 'custom': {'keep': 1}, 'practice': {'old_term': 'yes'}}
        self.supply[APPLES] = 7777
        price = opening.cost(self.staff, opening.read_plan(self.staff, 'Import Town', MIXED, {}).wares)
        self.assertEqual(price['metadata'], 100)
        with patch('Frontier.open.tolls_work', return_value=True):
            self.assertEqual(opening.cost(self.staff, opening.read_plan(self.staff, 'Import Town', MIXED, {}).wares)['metadata'], 1)
        land = self.town(MIXED, title='Import Town')
        ware = land.wares[COIN]
        built = self.signed[ware.action.txid]
        self.assertEqual((built.issue['name'], built.issue['quantity'], built.issue['cid']), (APPLES, 0, ware.metadata_cid))
        self.assertEqual(self.held('staff', f'{APPLES}!'), 1)
        self.assertEqual(self.held(land.pot.address, APPLES), 1000)
        self.assertEqual(self.supply[APPLES], 7777)
        self.assertEqual(self.held('staff', EVR), 1000 - 300 - 4 * FEE)
        self.assertEqual(self.cids[APPLES], ware.metadata_cid)
        self.assertEqual(ware.previous_metadata_cid, 'before')
        found = self.metadata[0]
        self.assertEqual((found['description'], found['custom'], found['practice']['old_term']), ('Original details', {'keep': 1}, 'yes'))
        self.assertEqual((found['practice']['previous_metadata'], found['practice']['pot'], found['practice']['rules_hash']), ('before', land.pot.address, land.rules_hash))
        self.assertEqual(found['practice']['supply'], '7777')
        self.confirm()
        self.assertEqual(opening.refresh_land(land).status, 'open')
        self.check_books(land)

    def test_import_refusal_never_transfers_its_money_or_control(self):
        self.answers = [TransactionRejected('no')]
        with self.assertRaises(ChainError):
            self.town(MIXED)
        self.assertEqual(self.held('staff', APPLES), 1000)
        self.assertEqual(self.held('staff', f'{APPLES}!'), 1)
        self.assertEqual(self.held('staff', EVR), 1000)
        self.assertNotIn(APPLES, self.cids)

    def test_site_retains_the_imported_currency_admin_token(self):
        self.site.user.username = 'system'
        self.site.user.save(update_fields=['username'])
        self.ledger['staff', f'{APPLES}!'] = 0
        self.ledger['treasury', f'{APPLES}!'] = to_sats(1)
        with patch('Exchange.companies.call', return_value={'treasury': 1}), patch('Exchange.founding.call', return_value={'treasury': 1}):
            land = self.open_town(wares=MIXED)
        self.assertEqual(self.held('treasury', f'{APPLES}!'), 1)
        self.assertEqual(self.held('staff', f'{APPLES}!'), 0)
        self.assertEqual(self.held(land.pot.address, f'{APPLES}!'), 0)
        self.assertEqual(self.pot(land), 1000)

    def test_changed_metadata_blocks_retry_without_spending(self):
        with patch('Frontier.open._send', side_effect=RuntimeError('server stopped')), self.assertRaises(RuntimeError):
            self.town(MIXED)
        land = Land.objects.get()
        self.cids[APPLES] = 'changed'
        with self.assertRaisesMessage(ChainError, 'metadata or control changed'):
            opening.continue_opening(land)
        self.assertEqual(self.held('staff', APPLES), 1000)
        self.assertEqual(self.held('staff', EVR), 1000)
        self.assertEqual(self.held('staff', f'{APPLES}!'), 1)
        self.assertFalse(land.ware_set.exclude(action=None).exists())

    def test_a_refusal_halfway_goes_on_without_paying_twice(self):
        self.answers = [None, TransactionRejected('no')]
        land = self.town()
        self.assertIn('did not accept', land.problem)
        self.assertEqual((land.status, land.ware_set.exclude(action=None).count(), len(self.payers)), ('setting_up', 1, 1))
        self.assertFalse(opening.give_up(land))
        paid = self.held('staff', EVR)
        self.confirm()
        opening.continue_opening(land)
        self.assertEqual((land.ware_set.exclude(action=None).count(), self.held('staff', EVR)), (4, paid - 3 * (100 + FEE)))
        opening.continue_opening(land)
        self.assertEqual(self.held('staff', EVR), paid - 3 * (100 + FEE))
        self.confirm()
        self.assertEqual(opening.refresh_land(land).status, 'open')
        self.check_books(land)

    def test_nothing_sent_is_nothing_opened(self):
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', self.town)
        land = Land.objects.get()
        self.assertEqual((land.status, self.held('staff', EVR)), ('failed', 1000))
        # Its name and the names of its goods are free again.
        self.assertEqual(self.open_town().status, 'open')

    def test_a_crash_halfway(self):
        send = opening._send

        def crash(land, ware, user):
            if ware.unit == TIMBER:
                raise RuntimeError('the server stopped')
            return send(land, ware, user)
        with patch('Frontier.open._send', crash), self.assertRaises(RuntimeError):
            self.town()
        land = Land.objects.get()
        self.assertEqual(land.ware_set.exclude(action=None).count(), 2)
        opening.continue_opening(land)
        self.confirm()
        self.assertEqual((opening.refresh_land(land).status, len(self.payers)), ('open', 4))
        self.check_books(land)

    def test_a_lost_answer_waits(self):
        self.answers = [None, BroadcastUncertain('lost')]
        land = self.town()
        # The admin has to know that there is more to send.
        self.assertIn('not answered yet about Berry, so the rest was not sent', land.problem)
        self.assertEqual((land.status, land.ware_set.exclude(action=None).count()), ('setting_up', 2))
        self.refuses('not answered yet about Berry', opening.continue_opening, land)
        # It never happened, so it is sent again.
        fail_action(land.ware_set.get(unit=BERRY).action, 'lost')
        opening.continue_opening(land)
        self.confirm()
        self.assertEqual(opening.refresh_land(land).status, 'open')
        self.check_books(land)

    def test_a_lost_answer_about_the_last_one_leaves_nothing_to_do(self):
        self.answers = [None, None, None, BroadcastUncertain('lost')]
        land = self.town()
        self.assertEqual((land.problem, land.ware_set.exclude(action=None).count()), ('', 4))
        self.confirm()
        self.assertEqual(ChainAction.objects.filter(status='sending').count(), 1)

    def test_two_go_on_at_once(self):
        self.answers = [None, TransactionRejected('no')]
        land = self.town()
        build = AtomicTransaction.build

        def slow(transaction):
            with patch('Chain.chain.AtomicTransaction.build', build):
                opening.continue_opening(Land.objects.get(pk=land.pk))
            return build(transaction)
        with patch('Chain.chain.AtomicTransaction.build', slow):
            self.refuses('already sent', opening.continue_opening, land)
        self.confirm()
        self.assertEqual((opening.refresh_land(land).status, self.held('staff', EVR)), ('open', 1000 - 4 * (100 + FEE)))
        self.check_books(land)

    def test_opened_once_by_two_at_once(self):
        land = self.town()
        self.confirm()
        lock = opening.lock

        def slow(other):
            with patch('Frontier.open.lock', lock):
                opening.refresh_land(Land.objects.get(pk=land.pk))
            return lock(other)
        with patch('Frontier.open.lock', slow):
            opening.refresh_land(land)
        self.assertEqual((land.status, Event.objects.filter(kind='opened').count()), ('open', 1))
        self.check_books(land)

    def test_the_evr_is_checked_for_all_of_it(self):
        self.ledger['staff', EVR] = to_sats(400)
        self.refuses('takes about 400.05 EVR in all', self.town)
        self.assertEqual((Land.objects.count(), self.metadata), (0, []))
        price = opening.cost(self.staff, opening.read_plan(self.staff, 'Other', MIXED, {}).wares)
        self.assertEqual((price['new'], price['issue'], price['metadata'], price['enough']), (2, 200, 100, True))

    def test_without_file_storage_nothing_is_sent(self):
        with patch('Frontier.open.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.refuses('Nothing was sent', self.town)
        self.assertEqual((Land.objects.count(), self.payers), (0, []))

    def test_what_is_refused(self):
        self.open_town(title='First')
        for field, text, wares, title in (
            ('title', 'already is a town', {}, 'first'), ('title', 'at most 60', {}, ''),
            ('coin', 'EVR can\'t be used', {COIN: {'from': EXISTING, 'coin': EVR, 'deposit': 5}}, 'x'),
            ('coin', 'does not exist', {COIN: {'from': EXISTING, 'coin': 'NOTHING', 'deposit': 5}}, 'x'),
            ('deposit', 'at most 1000', {COIN: {'from': EXISTING, 'coin': APPLES, 'deposit': 5000}}, 'x'),
            ('deposit', 'more than zero', {COIN: {'from': EXISTING, 'coin': APPLES}}, 'x'),
            ('name', 'already exists', {COIN: {}}, 'x'), ('name', 'letters', {COIN: {'name': '1'}}, 'x'),
            ('supply', 'whole number', {COIN: {'name': 'NEW', 'supply': '-4'}}, 'x'), ('units', 'whole number', {COIN: {'name': 'NEW', 'units': '9'}}, 'x'),
            (BERRY, 'chosen twice', {COIN: {'from': EXISTING, 'coin': APPLES, 'deposit': 5}, BERRY: {'from': EXISTING, 'coin': APPLES, 'deposit': 5},
                                     TIMBER: {'name': 'T2'}, CRYSTAL: {'name': 'C2'}}, 'x'),
        ):
            with self.subTest(text), self.assertRaisesRegex(PlanError, text) as caught:
                self.town(wares=wares, title=title)
            self.assertEqual(caught.exception.field, field)
        self.assertEqual(Land.objects.count(), 1)

    def test_options_that_do_not_work_are_found_before_paying(self):
        with self.assertRaises(PlanError):
            self.town(price_berry='x')
        with patch('Frontier.market.begin', side_effect=opening.TownError('There is too little.')):
            self.refuses('can\'t start like this: There is too little', self.town)
        self.assertEqual((Land.objects.count(), self.payers), (0, []))

    def test_a_rehearsal_leaves_nothing(self):
        addresses = WalletAddress.objects.count()
        first_day = opening.rehearse(self.staff, opening.read_plan(self.staff, 'Dream', {}, {}))
        self.assertEqual(sum(unit.get(BERRY, 0) for unit in first_day.values()), to_sats(10_000_000))
        self.assertEqual((Land.objects.count(), WalletAddress.objects.count()), (0, addresses))


class RunningTests(NetworkCase):
    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED)

    def test_a_pause_stops_the_clock_and_outages_in_it_count_once(self):
        start = datetime(2027, 1, 1, tzinfo=timezone.utc)
        Land.objects.filter(pk=self.land.pk).update(created_at=start)
        moment = [start + timedelta(hours=10)]
        with patch('Frontier.clock.uptime.now', lambda network: moment[0]), patch('Quibloom.uptime.ensure'), \
                patch('Frontier.open.timezone.now', lambda: moment[0]), patch('Frontier.clock.timezone.now', lambda: moment[0]):
            def now():
                return clock.now(Land.objects.get(pk=self.land.pk))
            before = now()
            opening.pause(self.land)
            opening.pause(self.land)
            moment[0] += timedelta(hours=5)
            Outage.objects.create(network_mode='testnet', start=start + timedelta(hours=11), end=start + timedelta(hours=13))
            self.assertEqual((now(), self.land.status), (before, 'paused'))
            opening.reopen(self.land)
            opening.reopen(self.land)
            self.assertEqual((now(), self.land.status, self.land.paused_seconds), (before, 'open', 3 * 3600))
            moment[0] += timedelta(hours=1)
            self.assertEqual(now(), before + 3600)
            # An outage that began before the pause.
            Outage.objects.create(network_mode='testnet', start=moment[0], end=moment[0] + timedelta(hours=4))
            moment[0] += timedelta(hours=2)
            opening.pause(self.land)
            moment[0] += timedelta(hours=4)
            opening.reopen(self.land)
            self.assertEqual(now(), before + 3600)

    def test_an_admin_adds_to_the_town(self):
        chest, wild = self.in_town(self.land, 'chest'), self.in_town(self.land, 'wild', CRYSTAL)
        self.add('staff', APPLES, to_sats(50))
        opening.supply(self.land, self.staff, COIN, '20.5')
        opening.supply(self.land, self.staff, CRYSTAL, 7)
        self.assertEqual(self.in_town(self.land, 'chest'), chest)
        self.confirm()
        self.confirm()
        self.assertEqual((self.in_town(self.land, 'chest') - chest, self.in_town(self.land, 'wild', CRYSTAL) - wild), (to_sats('20.5') / 10 ** 8, 7))
        self.check_books(self.land)
        for wrong in ((COIN, 100), (COIN, '0.001'), (CRYSTAL, '0.5'), ('gold', 5), (COIN, 'x')):
            with self.subTest(wrong), self.assertRaises(ChainError):
                opening.supply(self.land, self.staff, *wrong)
        self.answers = [BroadcastUncertain('lost')]
        opening.supply(self.land, self.staff, COIN, 1)
        fail_action(ChainAction.objects.latest('id'), 'lost')
        self.confirm()
        self.check_books(self.land)
        self.assertEqual(Shipment.objects.filter(settled_at=None).count(), 1)

    def test_all_of_it_stays_on_its_own_network(self):
        with using_network_mode('mainnet'):
            self.assertFalse(Land.objects.here().exists())
            self.add('staff', APPLES, to_sats(5))
            action = opening.supply(self.land, self.staff, COIN, 5).action
            self.assertEqual(action.network_mode, 'testnet')
            ChainAction.objects.filter(pk=action.pk).update(status='confirmed')
            wharf.settle()
            self.check_books(self.land)
