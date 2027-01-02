"""Coins, goods and quibs between wallets and a town, with everything that can go wrong on the way."""
import copy
import json
from unittest.mock import patch

from Frontier import build as building, open as opening, wharf
from Frontier.models import BERRY, COIN, Land, Line, Passage, Quibling, Resident, Settler, Shipment
from Frontier.turn import take_turn
from Media.kubo_api import StorageUnavailable
from Chain.actions import fail_action
from Chain.chain import EVR, AtomicTransaction, ChainError, to_sats
from Chain.models import ChainAction
from Quibloom import care, proof, quibs
from Quibloom.models import Quib
from Quibloom.test_coin import APPLES, CID, FEE
from Tome.rpc_client import using_network_mode
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from .network import NetworkCase
from .test_open import MIXED


class WharfCase(NetworkCase):
    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED)

    def last(self):
        return ChainAction.objects.latest('id')

    def carried(self, user=None):
        settler = Settler.objects.get(land=self.land, user=user or self.anna)
        return settler.carried, settler.carried_line

    def gift(self, source, target, unit, amount, kind='gift'):
        """Something that happened in the town."""
        with take_turn(self.land) as turn:
            turn.move(source, target, unit, to_sats(amount))
            turn.note(kind)

    def owner(self, user=None):
        return Settler.objects.get(land=self.land, user=user or self.anna).owner

    def message(self):
        """What the last transfer that was signed carries."""
        *_rest, message, _expires = list(self.signed.values())[-1].moves[0]
        return message


class ShipmentTests(WharfCase):
    def test_coins_come_in_once_they_are_in_a_block(self):
        self.give_wallet(self.anna, self.land, COIN, 40)
        shipment = wharf.bring(self.land, self.anna, COIN, '12.25')
        self.assertEqual((self.in_town(self.land, self.anna), self.held('anna', APPLES), self.payers), (0, to_sats('27.75') / 10 ** 8, ['anna']))
        wharf.settle()
        self.assertEqual(self.in_town(self.land, self.anna), 0)
        for _again in range(3):
            self.confirm()
        self.assertEqual(self.in_town(self.land, self.anna) * 100, 1225)
        shipment.refresh_from_db()
        self.assertIsNotNone(shipment.settled_at)
        self.check_books(self.land)

    def test_two_settle_at_once(self):
        self.give_wallet(self.anna, self.land, COIN, 5)
        wharf.bring(self.land, self.anna, COIN, 5)
        ChainAction.objects.update(status='confirmed')
        one = Shipment.objects.select_related('land', 'settler').get()
        for _twice in range(2):
            wharf._settle(one)
        self.assertEqual(self.in_town(self.land, self.anna), 5)
        self.check_books(self.land)

    def test_what_cannot_come_in(self):
        self.give_wallet(self.anna, self.land, COIN, 4)
        for unit, amount, text in (
            (COIN, 5, 'you have 4 in your wallet'), (COIN, 0, 'more than zero'), (COIN, '0.001', 'decimal'), (COIN, 'x', 'number'),
            ('gold', 1, 'Choose the coin'), ([], 1, 'Choose the coin'), (None, 1, 'Choose the coin'),
        ):
            self.refuses(text, wharf.bring, self.land, self.anna, unit, amount)
        self.ledger['anna', EVR] = 0
        self.refuses('you have none', wharf.bring, self.land, self.anna, COIN, 1)
        opening.pause(self.land)
        self.refuses('paused', wharf.bring, self.land, self.anna, COIN, 1)
        self.assertEqual((self.payers, Shipment.objects.count()), ([], 0))

    def test_a_payment_that_failed_never_counts(self):
        self.give_wallet(self.anna, self.land, COIN, 5)
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', wharf.bring, self.land, self.anna, COIN, 5)
        self.answers = [BroadcastUncertain('lost')]
        wharf.bring(self.land, self.anna, COIN, 5)
        self.assertEqual(self.last().status, 'sending')
        fail_action(self.last(), 'lost')
        self.confirm()
        self.assertEqual((self.in_town(self.land, self.anna), self.held('anna', APPLES)), (0, 5))
        self.check_books(self.land)

    def test_coins_go_out_with_a_statement(self):
        self.arrive(self.anna, self.land, COIN, 30)
        self.gift('wild', self.owner(), BERRY, 7, 'collected')
        self.payers.clear()
        shipment = wharf.take(self.land, self.anna, COIN, '10.5')
        self.assertEqual((self.payers, self.message()), (['anna'], CID))
        self.assertEqual((self.in_town(self.land, self.anna), self.held('anna', APPLES)), (to_sats('19.5') / 10 ** 8, to_sats('10.5') / 10 ** 8))
        document = json.loads(json.dumps(self.stored[-1]))
        self.assertEqual((document, shipment.statement_cid), (shipment.statement, CID))
        self.assertEqual(document['start'], {})
        self.assertEqual([one[2:] for one in document['events']], [
            ['shipment_in', [[COIN, '30', 'the network']]], ['collected', [[BERRY, '7', 'wild']]]])
        self.assertEqual((document['sent']['amount'], document['end']), ('10.5', {BERRY: '7', COIN: '19.5'}))
        self.assertTrue(wharf.check_statement(document)[0], wharf.check_statement(document))
        self.assertNotIn('anna@', json.dumps(document))
        self.check_books(self.land)
        # The next one starts where this one ended.
        self.refuses('still on its way', wharf.take, self.land, self.anna, BERRY)
        self.confirm()
        self.gift(self.owner(), 'chest', COIN, 1)
        second = wharf.take(self.land, self.anna, BERRY)
        self.assertEqual((second.statement['start'], second.statement['previous']), (document['end'], CID))
        self.assertEqual([one[2] for one in second.statement['events']], ['shipment_out', 'gift'][1:])
        self.assertEqual((second.sats, second.statement['end']), (to_sats(7), {COIN: '18.5'}))
        self.assertTrue(wharf.check_statement(second.statement)[0])
        self.check_books(self.land)

    def test_no_name_of_another_player_is_told(self):
        self.arrive(self.anna, self.land, COIN, 3)
        self.arrive(self.ben, self.land, COIN, 3)
        self.gift(self.owner(self.ben), self.owner(), COIN, 1)
        document = wharf.take(self.land, self.anna, COIN).statement
        self.assertEqual(document['events'][-1][3], [[COIN, '1', 'a player']])
        for name in ('ben', 'settler', self.owner(self.ben)):
            self.assertNotIn(name, json.dumps(document))

    def test_only_what_the_coin_can_be_divided_into(self):
        self.arrive(self.anna, self.land, COIN, 3)
        with take_turn(self.land) as turn:
            turn.move(self.owner(), 'chest', COIN, 1)
            turn.note('gift')
        self.refuses('at most 2.99', wharf.take, self.land, self.anna, COIN, 3)
        self.refuses('decimal', wharf.take, self.land, self.anna, COIN, '1.001')
        self.assertEqual(wharf.take(self.land, self.anna, COIN).sats, 299_000_000)
        self.assertEqual(self.in_town(self.land, self.anna) * 10 ** 8, 999_999)
        self.confirm()
        self.refuses('no APPLES here', wharf.take, self.land, self.anna, COIN)
        self.check_books(self.land)

    def test_a_failed_shipment_puts_everything_back(self):
        self.arrive(self.anna, self.land, COIN, 10)
        wharf.take(self.land, self.anna, COIN, 1)
        self.confirm()
        self.gift('chest', self.owner(), COIN, 2)
        before = self.carried(), self.in_town(self.land, self.anna)
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', wharf.take, self.land, self.anna, COIN, 4)
        self.assertEqual((self.carried(), self.in_town(self.land, self.anna)), before)
        self.answers = [BroadcastUncertain('lost')]
        wharf.take(self.land, self.anna, COIN, 4)
        self.assertNotEqual(self.carried(), before[0])
        self.refuses('still on its way', wharf.take, self.land, self.anna, COIN, 4)
        # Things go on in the meantime.
        self.gift('chest', self.owner(), COIN, 3)
        for _again in range(2):
            fail_action(self.last(), 'lost')
        self.assertEqual((self.carried(), self.in_town(self.land, self.anna)), (before[0], before[1] + 3))
        shipment = wharf.take(self.land, self.anna, COIN)
        self.assertEqual([one[2] for one in shipment.statement['events']], ['gift', 'shipment_out', 'shipment_back', 'shipment_out', 'gift', 'shipment_back'])
        self.assertTrue(wharf.check_statement(shipment.statement)[0])
        self.assertEqual(shipment.sats, to_sats(14))
        self.check_books(self.land)

    def test_taking_twice_at_once(self):
        self.arrive(self.anna, self.land, COIN, 10)
        build = AtomicTransaction.build

        def slow(transaction):
            with patch('Chain.chain.AtomicTransaction.build', build):
                wharf.take(self.land, self.anna, COIN, 10)
            return build(transaction)
        with patch('Chain.chain.AtomicTransaction.build', slow):
            self.refuses('still on its way', wharf.take, self.land, self.anna, COIN, 10)
        self.assertEqual((self.held('anna', APPLES), self.in_town(self.land, self.anna)), (10, 0))
        self.check_books(self.land)

    def test_something_happens_while_the_statement_is_stored(self):
        self.arrive(self.anna, self.land, COIN, 10)

        def slow(document):
            self.gift('chest', self.owner(), COIN, 1)
            return CID
        with patch('Frontier.wharf.store_asset_metadata', slow):
            self.refuses('in the meantime', wharf.take, self.land, self.anna, COIN, 4)
        self.assertEqual((self.in_town(self.land, self.anna), Shipment.objects.filter(kind='out').count()), (11, 0))

    def test_without_file_storage_or_with_wrong_books_nothing_leaves(self):
        self.arrive(self.anna, self.land, COIN, 10)
        self.payers.clear()
        with patch('Frontier.wharf.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.refuses('still in town', wharf.take, self.land, self.anna, COIN, 4)
        Line.objects.filter(target=self.owner()).update(sats=5)
        self.refuses('doesn\'t add up', wharf.take, self.land, self.anna, COIN, 4)
        self.assertEqual((self.payers, self.in_town(self.land, self.anna)), ([], 10))

    def test_moving_out_works_while_paused(self):
        self.refuses('nothing in this town', wharf.take, self.land, self.ben, COIN)
        self.arrive(self.anna, self.land, COIN, 10)
        opening.pause(self.land)
        wharf.take(self.land, self.anna, COIN)
        self.assertEqual(self.held('anna', APPLES), 10)
        self.ledger['anna', EVR] = 0
        self.confirm()
        self.refuses('you have none', wharf.take, self.land, self.anna, COIN)

    def test_someone_else_was_ahead_with_the_pot(self):
        self.arrive(self.anna, self.land, COIN, 10)
        self.answers = [TransactionRejected('txn-mempool-conflict')]
        wharf.take(self.land, self.anna, COIN)
        self.assertEqual((self.held('anna', APPLES), self.in_town(self.land, self.anna)), (10, 0))
        self.check_books(self.land)

    def test_a_statement_that_was_changed(self):
        self.arrive(self.anna, self.land, COIN, 10)
        self.gift(self.owner(), 'chest', COIN, 1)
        good = wharf.take(self.land, self.anna, COIN, 4).statement
        self.assertTrue(wharf.check_statement(good)[0])

        def changed(change):
            document = copy.deepcopy(good)
            change(document)
            return wharf.check_statement(document)[0]
        for change in (
            lambda one: one['sent'].update(amount='5'), lambda one: one['end'].update(coin='6'), lambda one: one['start'].update(coin='1'),
            lambda one: one['end'].update(berry='1'), lambda one: one['events'][0][3][0].__setitem__(1, '11'), lambda one: one['events'].reverse(),
            lambda one: one['events'].pop(), lambda one: one['sent'].update(amount='-4'), lambda one: one['sent'].update(amount='NaN'),
            lambda one: one.pop('events'), lambda one: one.update(town_statement=2), lambda one: one['sent'].update(asset='OTHER'),
            lambda one: one.update(events=5), lambda one: one['sent'].update(amount='0.000000001'),
        ):
            self.assertFalse(changed(change))
        for wrong in (None, [], 'x', {}, 5):
            self.assertFalse(wharf.check_statement(wrong)[0])

    def test_everything_stays_on_the_network_of_the_town(self):
        self.give_wallet(self.anna, self.land, COIN, 5)
        with using_network_mode('mainnet'):
            shipment = wharf.bring(self.land, self.anna, COIN, 5)
            self.assertEqual(shipment.action.network_mode, 'testnet')
            self.confirm()
            self.assertEqual(wharf.take(self.land, self.anna, COIN).action.network_mode, 'testnet')
        self.check_books(self.land)


class QuibTests(WharfCase):
    def moved(self, user=None):
        """A grown quib that moved into the town."""
        user = user or self.anna
        quib = self.grown(user)
        passage = wharf.settle_quib(self.land, user, quib.asset)
        self.confirm()
        return quib, Resident.objects.get(pk=passage.resident_id)

    def test_a_grown_quib_moves_in(self):
        quib = self.grown()
        self.assertEqual(wharf.wallet_quibs(self.land, self.anna), [(quib, '')])
        self.payers.clear()
        before = self.held('anna', EVR)
        passage = wharf.settle_quib(self.land, self.anna, quib.asset)
        self.assertEqual((passage.resident.status, self.payers, self.held('anna', EVR)), ('arriving', ['anna'], before - FEE - wharf.QUIB_RESERVE))
        self.assertEqual((self.held(quib.vault.address, quib.asset), self.held(quib.vault.address, EVR)), (1, wharf.QUIB_RESERVE))
        self.refuses('already lives in a town', wharf.settle_quib, self.land, self.anna, quib.asset)
        self.confirm()
        self.confirm()
        resident = Resident.objects.get(quib=quib)
        self.assertEqual((resident.status, resident.talent, resident.settler.user), ('here', BERRY, self.anna))
        self.assertGreater(resident.power, 0)
        self.assertEqual(self.land.events.filter(kind='quib_arrived').count(), 1)

    def test_quibloom_leaves_it_alone(self):
        quib, _resident = self.moved()
        self.assertEqual((quibs.movable(self.garden, self.anna), wharf.wallet_quibs(self.land, self.anna)), ([], []))
        # Even if the network still shows it in the wallet.
        self.add('anna', quib.asset, to_sats(1))
        self.assertEqual((quibs.movable(self.garden, self.anna), wharf.wallet_quibs(self.land, self.anna)), ([], []))
        self.refuses('not a quib that can come', quibs.bring_in, self.garden, self.anna, quib.asset)
        self.refuses('no quib in this game', quibs.reroll, self.garden, self.anna, quib.asset)
        self.add('anna', quib.asset, -to_sats(1))
        self.wait(days=60)
        quibs.visit_absent(self.garden)
        self.assertEqual((quibs.burn_departed(), self.status(quib)), (0, 'out'))
        self.assertTrue(proof.check_stats(quib.saved, quib)[0])
        page = self.client.get(f'/arcade/quibloom/quib/{quib.pk}/')
        self.assertContains(page, 'Harbour Town, a town of Quib Frontier')
        self.assertNotContains(page, 'Sell or swap it')

    def test_bringing_it_into_a_game_and_a_town_at_once(self):
        quib = self.grown()
        build = AtomicTransaction.build

        def slow(transaction):
            with patch('Chain.chain.AtomicTransaction.build', build):
                wharf.settle_quib(self.land, self.anna, quib.asset)
            self.add('anna', quib.asset, to_sats(1))
            return build(transaction)
        with patch('Chain.chain.AtomicTransaction.build', slow):
            self.refuses('already brought in', quibs.bring_in, self.garden, self.anna, quib.asset)
        self.add('anna', quib.asset, -to_sats(1))
        self.confirm()
        self.assertEqual((self.status(quib), Resident.objects.get(quib=quib).status), ('out', 'here'))
        # The other way around.
        other = self.grown(self.ben)

        def slow_again(transaction):
            with patch('Chain.chain.AtomicTransaction.build', build):
                quibs.bring_in(self.garden, self.ben, other.asset)
            self.add('ben', other.asset, to_sats(1))
            return build(transaction)
        with patch('Chain.chain.AtomicTransaction.build', slow_again):
            self.refuses('somewhere else', wharf.settle_quib, self.land, self.ben, other.asset)
        self.assertFalse(Resident.objects.filter(quib=other).exists())
        self.assertEqual(self.status(other), 'playing')

    def test_a_baby_comes_to_the_daycare(self):
        baby = self.grown(stage=1)
        wharf.settle_quib(self.land, self.anna, baby.asset)
        self.confirm()
        resident = Resident.objects.get(quib=baby)
        kid = Quibling.objects.get(resident=resident)
        grows = self.garden.rules['grow_hours'] * 3600
        self.assertEqual((resident.status, resident.young, kid.status, kid.grows), (Resident.HERE, True, 'waiting', grows))
        self.assertEqual(kid.needs, 2 * (grows - kid.age) + 86_400)
        # Its owner can take it back to the wallet at any time, and it goes as it came.
        self.assertEqual(wharf.why_not_out(resident), '')
        self.assertEqual(wharf._grown_record(Quib.objects.get(pk=baby.pk)), ({}, ''))

    def test_which_cannot_come(self):
        baby = self.grown(stage=1)
        # A baby can come to the daycare of the town (test_daycare.py). Not in a town without one.
        self.assertEqual(wharf.wallet_quibs(self.land, self.anna)[0][1], '')
        Land.objects.filter(pk=self.land.pk).update(options={**self.land.options, 'daycare_places': 0})
        self.land = Land.objects.get(pk=self.land.pk)
        self.assertIn('fully grown', wharf.wallet_quibs(self.land, self.anna)[0][1])
        self.refuses('fully grown', wharf.settle_quib, self.land, self.anna, baby.asset)
        theirs = self.grown(self.ben)
        self.refuses('not in your wallet', wharf.settle_quib, self.land, self.anna, theirs.asset)
        for wrong in ('APPLES', '', None, [], 'PRACTICE#QUIB-00000000'):
            self.refuses('not a quib', wharf.settle_quib, self.land, self.anna, wrong)
        self.ledger['ben', EVR] = to_sats('0.03')
        self.refuses('you have 0.03', wharf.settle_quib, self.land, self.ben, theirs.asset)
        with using_network_mode('mainnet'):
            other = Quib.objects.filter(pk=theirs.pk)
            other.first().garden.__class__.objects.filter(pk=theirs.garden_id).update(network_mode='mainnet')
        self.refuses('not a quib', wharf.settle_quib, self.land, self.ben, theirs.asset)
        self.assertEqual(Resident.objects.filter(quib__isnull=False).count(), 0)

    def test_one_that_is_still_on_its_way_out_of_a_game(self):
        quib = self.grown()
        quib.moves.model.objects.filter(quib=quib, kind='take_out').first()
        ChainAction.objects.filter(kind='quibloom_take_out').update(status='sent')
        self.refuses('still on its way to your wallet', wharf.settle_quib, self.land, self.anna, quib.asset)

    def test_no_room(self):
        quib = self.grown()
        with patch.object(building, 'room', lambda settler: 0):
            self.refuses('cabins are full', wharf.settle_quib, self.land, self.anna, quib.asset)
        self.assertEqual(self.held('anna', quib.asset), 1)

    def test_a_failed_move_in(self):
        quib = self.grown()
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', wharf.settle_quib, self.land, self.anna, quib.asset)
        self.assertEqual(wharf.wallet_quibs(self.land, self.anna), [(quib, '')])
        self.answers = [BroadcastUncertain('lost')]
        wharf.settle_quib(self.land, self.anna, quib.asset)
        self.refuses('already lives', wharf.settle_quib, self.land, self.anna, quib.asset)
        for _again in range(2):
            fail_action(self.last(), 'lost')
        self.confirm()
        self.assertEqual(set(Resident.objects.filter(quib=quib).values_list('status', flat=True)), {'gone'})
        wharf.settle_quib(self.land, self.anna, quib.asset)
        self.confirm()
        self.assertEqual(Resident.objects.filter(quib=quib, status='here').count(), 1)

    def test_it_leaves_and_plays_on(self):
        quib, resident = self.moved()
        self.payers.clear()
        before = self.held('anna', EVR)
        wharf.leave_town(self.land, self.anna, resident.pk)
        self.assertEqual((self.payers, self.message()), ([quib.vault.address], quib.saved_cid))
        self.assertEqual((self.held('anna', quib.asset), self.held('anna', EVR), self.held(quib.vault.address, EVR)), (1, before + wharf.QUIB_RESERVE - FEE, 0))
        self.refuses('on its way', wharf.leave_town, self.land, self.anna, resident.pk)
        self.refuses('not a quib that can come', quibs.bring_in, self.garden, self.anna, quib.asset)
        self.confirm()
        self.refuses('not in your town', wharf.leave_town, self.land, self.anna, resident.pk)
        quibs.bring_in(self.garden, self.anna, quib.asset)
        self.assertEqual((self.status(quib), self.pet()['stage']), ('playing', care.EVOLVED))

    def test_it_goes_to_the_one_who_owns_it_now(self):
        quib, resident = self.moved()
        self.arrive(self.ben, self.land, COIN, 1)
        # As the lodge does when it sells one.
        Resident.objects.filter(pk=resident.pk).update(settler=Settler.objects.get(user=self.ben))
        self.refuses('not in your town', wharf.leave_town, self.land, self.anna, resident.pk)
        before = self.held('ben', EVR)
        wharf.leave_town(self.land, self.ben, str(resident.pk))
        self.assertEqual((self.held('ben', quib.asset), self.held('ben', EVR)), (1, before + wharf.QUIB_RESERVE - FEE))
        self.confirm()
        quibs.bring_in(self.garden, self.ben, quib.asset)
        quib.refresh_from_db()
        self.assertEqual(quib.keeper.user, self.ben)

    def test_sold_while_it_leaves(self):
        quib, resident = self.moved()
        self.arrive(self.ben, self.land, COIN, 1)
        build = quibs.VaultTransaction.build

        def slow(transaction):
            Resident.objects.filter(pk=resident.pk).update(settler=Settler.objects.get(user=self.ben))
            return build(transaction)
        with patch.object(quibs.VaultTransaction, 'build', slow):
            self.refuses('not yours any more', wharf.leave_town, self.land, self.anna, resident.pk)
        self.assertEqual((self.held(quib.vault.address, quib.asset), Passage.objects.filter(kind='out').count()), (1, 0))

    def test_what_cannot_leave(self):
        _quib, resident = self.moved()
        self.assertIsNotNone(resident)
        for values, text in (({'job': 'gather'}, 'busy: gathering'), ({'job': '', 'hold': 'pledged'}, 'security for a loan'),
                             ({'hold': 'for_sale'}, 'for sale')):
            Resident.objects.filter(pk=resident.pk).update(**values)
            self.refuses(text, wharf.leave_town, self.land, self.anna, resident.pk)
        for wrong in (None, 'x', -1, 1.5, [], '9' * 40, 10 ** 30, True):
            with self.subTest(wrong), self.assertRaises(ChainError):
                wharf.leave_town(self.land, self.anna, wrong)
        from Frontier import residents
        helper = residents.add_helper(resident.settler)  # as a player who joined an older town has it
        self.refuses('helper', wharf.leave_town, self.land, self.anna, helper.pk)

    def test_a_failed_way_out(self):
        quib, resident = self.moved()
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', wharf.leave_town, self.land, self.anna, resident.pk)
        resident.refresh_from_db()
        self.assertEqual(resident.status, 'here')
        self.answers = [BroadcastUncertain('lost')]
        wharf.leave_town(self.land, self.anna, resident.pk)
        fail_action(self.last(), 'lost')
        self.confirm()
        resident.refresh_from_db()
        self.assertEqual((resident.status, self.held(quib.vault.address, quib.asset)), ('here', 1))
        opening.pause(self.land)
        wharf.leave_town(self.land, self.anna, resident.pk)
        self.assertEqual(self.held('anna', quib.asset), 1)

    def test_the_wallet_pays_when_fees_rose(self):
        quib, resident = self.moved()
        self.ledger[quib.vault.address, EVR] = to_sats(FEE) - 1
        self.payers.clear()
        wharf.leave_town(self.land, self.anna, resident.pk)
        self.assertEqual((self.payers, self.held('anna', quib.asset), self.held(quib.vault.address, EVR)), (['anna'], 1, 0))
