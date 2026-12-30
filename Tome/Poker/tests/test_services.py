import json
import re
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import OperationalError
from django.db.models import QuerySet
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from Casino.limits import SpendingLimitReached, confirm_adult, set_daily_cap
from Poker import engine, payments, services
from Poker.models import PokerHandRecord, PokerSeat, PokerTable
from Poker.services import PokerError
from Tome.rpc_client import using_network_mode
from Wallet.replacement import wallet_commitments as replacement_commitments


def make_users(count):
    return [
        get_user_model().objects.create_user(f'player{number}')
        for number in range(1, count + 1)
    ]


def expire(table):
    PokerTable.objects.filter(pk=table.pk).update(turn_deadline=timezone.now() - timedelta(seconds=1))


class FreeTableMixin:
    def setUp(self):
        self.users = make_users(3)
        self.by_id = {user.pk: user for user in self.users}

    def started(self, count=3):
        table = services.open_table(self.users[0], 'Friday', count)
        for user in self.users[1:count]:
            services.join_table(user, table.pk)
        table.refresh_from_db()
        return table

    def play(self, table, action, amount=None):
        """Make a move for whoever's turn it is."""
        table.refresh_from_db()
        legal = engine.legal_actions(table.state['hand'])
        if action == 'all in':
            action, amount = ('raise', legal['max_raise_to']) if legal['can_raise'] else ('call', None)
        if action == 'call' and legal['can_check']:
            action = 'check'
        services.act(self.by_id[legal['player']], table.pk, table.state['turn'], action, amount)
        table.refresh_from_db()
        return legal['player']

    def play_out(self, table):
        """Everyone goes all in until one person is left."""
        for _step in range(3000):
            table.refresh_from_db()
            if table.status != PokerTable.STATUS_PLAYING:
                return
            if table.state['hand']['complete']:
                expire(table)
                services.tick(table.pk)
            else:
                self.play(table, 'all in')
        self.fail('The game did not end.')


class FreeTableTests(FreeTableMixin, TestCase):
    def test_a_full_table_starts_by_itself(self):
        table = self.started()
        self.assertEqual((table.status, table.hand_number), (PokerTable.STATUS_PLAYING, 1))
        self.assertTrue(table.turn_deadline > timezone.now())

    def test_host_can_start_early_but_not_alone_and_others_cannot(self):
        table = services.open_table(self.users[0], '', 6)
        self.assertEqual(table.name, "player1's table")
        with self.assertRaisesRegex(PokerError, 'at least one more'):
            services.start_table(self.users[0], table.pk)
        services.join_table(self.users[1], table.pk)
        with self.assertRaisesRegex(PokerError, 'Only the host'):
            services.start_table(self.users[1], table.pk)
        services.start_table(self.users[0], table.pk)
        table.refresh_from_db()
        self.assertEqual(table.status, PokerTable.STATUS_PLAYING)

    def test_one_seat_each_and_no_joining_late(self):
        table = services.open_table(self.users[0], 'x', 2)
        with self.assertRaisesRegex(PokerError, 'already have a seat'):
            services.join_table(self.users[0], table.pk)
        services.join_table(self.users[1], table.pk)
        with self.assertRaisesRegex(PokerError, 'already started'):
            services.join_table(self.users[2], table.pk)

    def test_leaving_passes_the_table_on_and_the_last_one_closes_it(self):
        table = services.open_table(self.users[0], 'x', 6)
        services.join_table(self.users[1], table.pk)
        services.leave_table(self.users[0], table.pk)
        table.refresh_from_db()
        self.assertEqual(table.host, self.users[1])
        services.leave_table(self.users[1], table.pk)
        table.refresh_from_db()
        self.assertEqual(table.status, PokerTable.STATUS_CANCELLED)

    def test_running_game_cannot_be_left_or_closed(self):
        table = self.started()
        for change in (services.leave_table, services.cancel_table, services.start_table):
            with self.subTest(change=change.__name__), self.assertRaises(PokerError):
                change(self.users[0], table.pk)

    def test_the_same_turn_cannot_be_played_twice(self):
        table = self.started(2)
        turn = table.state['turn']
        first = self.by_id[engine.legal_actions(table.state['hand'])['player']]
        services.act(first, table.pk, turn, 'call')
        for user in self.users[:2]:
            with self.assertRaisesRegex(PokerError, 'moved on'):
                services.act(user, table.pk, turn, 'call')

    def test_only_the_player_whose_turn_it_is_may_act(self):
        table = self.started()
        current = engine.legal_actions(table.state['hand'])['player']
        for user in self.users:
            if user.pk != current:
                with self.assertRaisesRegex(PokerError, "isn't your turn"):
                    services.act(user, table.pk, table.state['turn'], 'fold')

    def test_missed_turns_fold_then_the_player_is_away_until_they_return(self):
        table = self.started(2)
        away = engine.legal_actions(table.state['hand'])['player']
        table.state['timeouts'][str(away)] = 1
        table.save()
        with self.assertRaisesRegex(PokerError, 'ran out'):
            expire(table)
            services.act(self.by_id[away], table.pk, table.state['turn'], 'call')
        self.assertTrue(services.tick(table.pk))
        table.refresh_from_db()
        self.assertTrue(table.state['hand']['players'][0]['folded'] or table.state['hand']['players'][1]['folded'])
        self.assertTrue(services._is_away(table.state, away))
        services.come_back(self.by_id[away], table.pk)
        table.refresh_from_db()
        self.assertFalse(services._is_away(table.state, away))

    def test_nothing_happens_before_time_runs_out(self):
        table = self.started()
        self.assertFalse(services.tick(table.pk))
        self.assertFalse(services.tick(table.pk, finish_abandoned=True))

    def test_abandoned_game_is_played_to_its_end(self):
        table = self.started()
        table.state['timeouts'] = {str(user.pk): services.AWAY_AFTER for user in self.users}
        table.save()
        services.tick(table.pk, finish_abandoned=True)
        table.refresh_from_db()
        self.assertEqual(table.status, PokerTable.STATUS_FINISHED)

    def test_game_ends_with_one_winner_and_records_that_check_out(self):
        table = self.started()
        self.play_out(table)
        self.assertEqual(table.status, PokerTable.STATUS_FINISHED)
        seats = {seat.player_id: seat for seat in table.seats.all()}
        self.assertEqual(sum(seat.chips for seat in seats.values()), 3000)
        self.assertEqual(seats[table.winner_id].place, 1)
        self.assertEqual(table.prize_status, PokerTable.PRIZE_NONE)
        previous = None
        for record in table.hand_records.order_by('number'):
            checks = services.verify_record(record, previous)
            self.assertTrue(checks['is_valid'], checks)
            previous = record

    def test_a_changed_record_is_caught(self):
        table = self.started()
        self.play_out(table)
        record = table.hand_records.get(number=1)
        record.detail['players'][0]['cards'].reverse()
        self.assertFalse(services.verify_record(record)['cards'])
        record.server_seed = 'other'
        checks = services.verify_record(record)
        self.assertFalse(checks['seed'] or checks['is_valid'])

    def test_the_next_deal_is_committed_to_before_it_happens(self):
        table = services.open_table(self.users[0], 'x', 2)
        promised = table.state['next_hash']
        services.join_table(self.users[1], table.pk)
        table.refresh_from_db()
        self.assertEqual(table.state['hash'], promised)

    def test_player_can_only_be_in_a_few_games(self):
        for _table in range(services.MAX_OPEN_SEATS):
            services.open_table(self.users[0], 'x', 6)
        with self.assertRaisesRegex(PokerError, 'games at once'):
            services.open_table(self.users[0], 'x', 6)

    def test_tables_nobody_starts_are_closed_after_a_day(self):
        table = services.open_table(self.users[0], 'x', 6)
        self.assertEqual(services.cancel_stale_tables(), 0)
        self.assertEqual(services.cancel_stale_tables(timezone.now() + timedelta(hours=25)), 1)
        table.refresh_from_db()
        self.assertEqual(table.status, PokerTable.STATUS_CANCELLED)


class HiddenInformationTests(FreeTableMixin, TestCase):
    def views(self, table):
        outsider = get_user_model().objects.create_user('outsider')
        return {user.pk: services.table_view(table, user) for user in [*self.users, outsider]}

    def test_nobody_sees_other_cards_the_deck_or_the_seeds(self):
        table = self.started()
        for viewer, view in self.views(table).items():
            text = json.dumps(view)
            self.assertNotIn(table.state['seed'], text)
            self.assertNotIn(table.state['next_seed'], text)
            for seat in view['seats']:
                self.assertEqual(seat['cards'] is not None, seat['player'] == viewer)
            # The names on cards in the view are exactly the viewer's own two.
            named = re.findall(r' of (?:clubs|hearts|spades|diamonds)', text)
            self.assertEqual(len(named), 2 if viewer in self.by_id else 0)

    def test_folded_cards_stay_hidden_at_the_showdown(self):
        table = self.started()
        folded = self.play(table, 'fold')
        while not table.state['hand']['complete']:
            self.play(table, 'all in')
        self.assertTrue(table.state['hand']['showdown'])
        for viewer in self.users:
            for seat in services.table_view(table, viewer)['seats']:
                if seat['player'] == folded and viewer.pk != folded:
                    self.assertIsNone(seat['cards'])
                elif seat['player'] != folded:
                    self.assertIsNotNone(seat['cards'])

    def test_winner_by_folding_does_not_show(self):
        table = self.started()
        folded = [self.play(table, 'fold'), self.play(table, 'fold')]
        winner = next(user.pk for user in self.users if user.pk not in folded)
        view = services.table_view(table, self.by_id[folded[0]])
        self.assertIsNone(next(seat for seat in view['seats'] if seat['player'] == winner)['cards'])
        self.assertIn('Everyone else folded', view['results'][0])

    def test_hand_record_is_hidden_until_the_game_is_over(self):
        table = self.started()
        self.play(table, 'fold')
        self.play(table, 'fold')
        self.assertTrue(PokerHandRecord.objects.filter(table=table, number=1).exists())
        self.client.force_login(self.users[0])
        url = reverse('poker_hand', args=[table.pk, 1])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.play_out(table)
        response = self.client.get(url)
        self.assertContains(response, 'Everything matches.')
        self.assertContains(response, 'Folded')


class PaidTableTests(TestCase):
    """Money paths, with the node replaced by an in-memory one that refuses double spends."""

    def setUp(self):
        self.users = make_users(2)
        for user in self.users:
            confirm_adult(user)
        self.chain = {}
        self.spent = {}
        self.sent = []
        self.refuse = None
        self.confirmed = True
        fakes = {
            '_primary_address_and_wif': lambda user, network: (f'address-{user.pk}', f'wif-{user.pk}'),
            'create_raw_evr_transaction': lambda from_address, to_address, amount_evr: {
                'raw_tx': json.dumps({'nonce': len(self.sent), 'in': [], 'from': from_address,
                                      'out': {to_address: str(amount_evr)}}),
            },
            'create_raw_transaction': lambda inputs, outputs: json.dumps({
                'in': [[entry['txid'], entry['vout']] for entry in inputs],
                'out': {address: str(amount) for address, amount in outputs.items()},
            }),
            'sign_raw_transaction': lambda raw, wif_keys: raw,
            'signed_transaction_id': lambda signed: engine.hashlib.sha256(signed.encode()).hexdigest(),
            'submit_signed_transaction': self.submit,
            'lookup_transaction': lambda txid: 'found' if txid in self.chain else 'absent',
            '_resolve_fee_satoshis': lambda *args, **kwargs: 1000,
            '_estimate_signed_tx_size_bytes': lambda *args: 200,
        }
        for name, fake in fakes.items():
            patcher = patch.object(payments, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(payments, 'RPC')
        payments_rpc = patcher.start()
        self.addCleanup(patcher.stop)
        payments_rpc.getrawtransaction.side_effect = self.lookup

    def escrow(self, network='testnet'):
        from Wallet.models import UserWallet, WalletAddress
        user, _created = get_user_model().objects.get_or_create(username='system')
        wallet, _created = UserWallet.objects.get_or_create(user=user, defaults={'entropy': '00', 'passphrase': ''})
        index = wallet.addresses.count()
        return WalletAddress.objects.create(
            wallet=wallet, network_mode=network, address=f'escrow-{index}', wif='escrow-wif', account=0, index=index,
        )

    def submit(self, signed):
        if self.refuse == 'rejected':
            raise ValueError('refused')
        data = json.loads(signed)
        txid = engine.hashlib.sha256(signed.encode()).hexdigest()
        if self.refuse == 'lost':
            raise payments.BroadcastUncertain('timeout', txid)
        for outpoint in map(tuple, data['in']):
            self.assertIn(outpoint[0], self.chain)
            if outpoint in self.spent:
                raise ValueError('bad-txns-inputs-spent')
            self.spent[outpoint] = txid
        self.chain[txid] = data
        self.sent.append(data)
        if self.refuse == 'uncertain':
            raise payments.BroadcastUncertain('timeout', txid)
        return txid

    def lookup(self, txid, verbose):
        if txid not in self.chain:
            raise Exception('No such mempool or blockchain transaction')
        return {
            'txid': txid, 'confirmations': 1 if self.confirmed else 0,
            'vout': [
                {'n': index, 'value': Decimal(value), 'scriptPubKey': {'type': 'pubkeyhash', 'addresses': [address]}}
                for index, (address, value) in enumerate(self.chain[txid]['out'].items())
            ],
        }

    def paid_to(self, address):
        return [data['out'][address] for data in self.sent if address in data['out']]

    def open(self, seats=2):
        """A table from before tables for EVR were given up."""
        return services._new_table(
            self.users[0], 'Paid', seats, entry_evr=Decimal('5'), escrow_address=self.escrow(services.get_current_network_mode()),
        )

    def statuses(self, table):
        return list(PokerSeat.objects.filter(table=table).order_by('pk').values_list('entry_status', flat=True))

    def playing(self):
        table = self.open()
        services.join_table(self.users[1], table.pk)
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        return table

    def finished(self):
        table = self.playing()
        table.state['timeouts'] = {str(user.pk): services.AWAY_AFTER for user in self.users}
        table.save()
        services.tick(table.pk, finish_abandoned=True)
        table.refresh_from_db()
        self.assertEqual(table.status, PokerTable.STATUS_FINISHED)
        return table

    def test_no_cards_before_every_entry_is_confirmed(self):
        self.confirmed = False
        table = self.open()
        services.join_table(self.users[1], table.pk)
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual((table.status, table.state['hand']), (PokerTable.STATUS_CONFIRMING, None))
        self.confirmed = True
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual(table.status, PokerTable.STATUS_PLAYING)

    def test_payment_that_does_not_reach_the_table_does_not_count(self):
        table = self.open()
        services.join_table(self.users[1], table.pk)
        entry = table.seats.first().entry_txid
        self.chain[entry]['out'] = {table.escrow_address.address: '4.99'}
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual(table.status, PokerTable.STATUS_CONFIRMING)

    def test_winner_gets_every_entry_once(self):
        table = self.finished()
        self.assertEqual(table.prize_status, PokerTable.PRIZE_DUE)
        for _run in range(3):
            services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual((table.prize_status, table.prize_evr), (PokerTable.PRIZE_PAID, Decimal('9.99999')))
        self.assertEqual(self.paid_to(f'address-{table.winner_id}'), ['9.99999000'])

    def test_a_payout_the_network_lost_is_sent_again(self):
        table = self.finished()
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual(table.prize_status, PokerTable.PRIZE_PAID)
        self.assertFalse(payments.tables_to_check().filter(pk=table.pk).exists())
        PokerTable.objects.filter(pk=table.pk).update(prize_sent_at=timezone.now() - timedelta(hours=2))
        self.assertTrue(payments.tables_to_check().filter(pk=table.pk).exists())
        services.move_payments_on(table.pk)
        self.assertEqual(len(self.paid_to(f'address-{table.winner_id}')), 1)

        # The payment disappears, and its coins can be spent again.
        del self.chain[table.prize_txid]
        self.spent = {outpoint: txid for outpoint, txid in self.spent.items() if txid != table.prize_txid}
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual(table.prize_status, PokerTable.PRIZE_PAID)
        self.assertEqual(len(self.paid_to(f'address-{table.winner_id}')), 2)
        self.assertIn(table.prize_txid, self.chain)

    def test_the_networks_stay_apart(self):
        table = self.open()
        other = self.users[1]
        with using_network_mode('mainnet'):
            with self.assertRaisesMessage(services.PokerError, 'other network'):
                services.join_table(other, table.pk)
            self.assertEqual(services.lobby_context(other)['open_poker_tables'], [])
            real = self.open()
            self.assertEqual((real.network_mode, real.escrow_address.network_mode), ('mainnet', 'mainnet'))
            # What is open on the other network still moves on there.
            services.leave_table(self.users[0], table.pk)
            services.move_payments_on(table.pk)
        self.assertEqual(self.statuses(table), [PokerSeat.ENTRY_REFUNDED])
        self.assertEqual(services.lobby_context(other)['open_poker_tables'], [])
        self.assertEqual(self.statuses(real), [PokerSeat.ENTRY_SENT])

    def test_prize_with_unknown_outcome_is_looked_up_and_never_sent_again(self):
        table = self.finished()
        self.refuse = 'uncertain'
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual(table.prize_status, PokerTable.PRIZE_SENDING)
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual(table.prize_status, PokerTable.PRIZE_PAID)
        self.assertEqual(len(self.paid_to(f'address-{table.winner_id}')), 1)

    def test_lost_prize_waits_for_a_person_who_can_retry_it(self):
        table = self.finished()
        self.refuse = 'lost'
        services.move_payments_on(table.pk)
        PokerTable.objects.filter(pk=table.pk).update(prize_sent_at=timezone.now() - timedelta(hours=2))
        self.refuse = None
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual(table.prize_status, PokerTable.PRIZE_CHECK)
        self.assertEqual(self.paid_to(f'address-{table.winner_id}'), [])
        self.assertEqual(payments.retry_checked_payouts(table.pk), 1)
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual(table.prize_status, PokerTable.PRIZE_PAID)

    def test_refused_prize_is_tried_again(self):
        table = self.finished()
        self.refuse = 'rejected'
        self.assertIn('Prize', services.move_payments_on(table.pk))
        table.refresh_from_db()
        self.assertEqual((table.prize_status, table.prize_txid), (PokerTable.PRIZE_DUE, ''))
        self.refuse = None
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual((table.prize_status, table.payment_error), (PokerTable.PRIZE_PAID, ''))

    def test_leaving_returns_the_entry_once_and_the_seat_can_be_taken_again(self):
        table = self.open(seats=6)
        services.join_table(self.users[1], table.pk)
        services.leave_table(self.users[1], table.pk)
        for _run in range(3):
            services.move_payments_on(table.pk)
        self.assertEqual(self.paid_to(f'address-{self.users[1].pk}'), ['4.99999000'])
        self.assertEqual(self.statuses(table), ['confirmed', 'refunded'])
        self.assertEqual(services.join_table(self.users[1], table.pk).position, 1)

    def test_entry_that_confirms_after_leaving_is_returned(self):
        self.confirmed = False
        table = self.open()
        services.leave_table(self.users[0], table.pk)
        services.move_payments_on(table.pk)
        self.assertEqual(self.statuses(table), ['sent'])
        self.confirmed = True
        services.move_payments_on(table.pk)
        self.assertEqual(self.statuses(table), ['refunded'])

    def test_closing_returns_every_entry(self):
        table = self.open(seats=6)
        services.join_table(self.users[1], table.pk)
        services.cancel_table(self.users[0], table.pk)
        services.move_payments_on(table.pk)
        self.assertEqual(self.statuses(table), ['refunded', 'refunded'])

    def test_table_stuck_on_confirmations_is_closed_and_refunded(self):
        self.confirmed = False
        table = self.open()
        services.join_table(self.users[1], table.pk)
        services.cancel_stale_tables(timezone.now() + timedelta(hours=25))
        self.confirmed = True
        services.move_payments_on(table.pk)
        self.assertEqual(self.statuses(table), ['refunded', 'refunded'])

    def test_refused_entry_leaves_no_seat(self):
        table = self.open(seats=6)
        self.refuse = 'rejected'
        with self.assertRaisesRegex(PokerError, 'not paid'):
            services.join_table(self.users[1], table.pk)
        self.assertEqual(table.seats.count(), 1)

    def test_host_whose_entry_is_refused_leaves_no_open_table(self):
        self.refuse = 'rejected'
        with self.assertRaises(PokerError):
            self.open()
        self.assertEqual(PokerTable.objects.get().status, PokerTable.STATUS_CANCELLED)

    def test_entry_with_unknown_outcome_is_found_later(self):
        table = self.open(seats=6)
        self.refuse = 'uncertain'
        services.join_table(self.users[1], table.pk)
        self.assertEqual(self.statuses(table), ['sent', 'check'])
        services.move_payments_on(table.pk)
        self.assertEqual(self.statuses(table), ['confirmed', 'confirmed'])
        self.assertEqual(len(self.sent), 2)

    def test_only_a_missing_entry_can_be_released(self):
        table = self.open(seats=6)
        self.refuse = 'lost'
        seat = services.join_table(self.users[1], table.pk)
        payments.release_missing_entry(seat.pk)
        self.assertEqual(self.statuses(table), ['sent', 'failed'])
        with self.assertRaises(ValueError):
            payments.release_missing_entry(table.seats.first().pk)

    def test_a_failed_save_after_paying_keeps_the_entry(self):
        table = self.open(seats=6)
        real_update = QuerySet.update

        def update(queryset, **values):
            if values.get('entry_status') == PokerSeat.ENTRY_SENT:
                raise OperationalError('database is locked')
            return real_update(queryset, **values)

        with patch.object(QuerySet, 'update', update), self.assertRaises(OperationalError):
            services.join_table(self.users[1], table.pk)
        self.assertEqual(self.statuses(table), ['sent', 'sending'])
        PokerSeat.objects.update(joined_at=timezone.now() - timedelta(minutes=6))
        services.move_payments_on(table.pk)
        self.assertEqual(self.statuses(table), ['confirmed', 'confirmed'])

    def test_a_table_opens_again_when_an_entry_falls_through(self):
        table = self.open()
        self.refuse = 'lost'
        seat = services.join_table(self.users[1], table.pk)
        table.refresh_from_db()
        self.assertEqual(table.status, PokerTable.STATUS_CONFIRMING)
        payments.release_missing_entry(seat.pk)
        services.move_payments_on(table.pk)
        table.refresh_from_db()
        self.assertEqual(table.status, PokerTable.STATUS_WAITING)
        services.leave_table(self.users[0], table.pk)

    def test_the_game_waits_for_an_entry_being_paid(self):
        table = self.open(seats=6)
        services.join_table(self.users[1], table.pk)
        PokerSeat.objects.filter(player=self.users[1]).update(entry_status=PokerSeat.ENTRY_SENDING)
        with self.assertRaisesMessage(services.PokerError, 'paying their entry'):
            services.start_table(self.users[0], table.pk)

    def test_an_entry_that_vanished_is_handed_to_a_person(self):
        table = self.open(seats=6)
        self.chain.clear()
        services.move_payments_on(table.pk)
        self.assertEqual(self.statuses(table), ['sent'])
        PokerSeat.objects.update(joined_at=timezone.now() - timedelta(hours=2))
        services.move_payments_on(table.pk)
        self.assertEqual(self.statuses(table), ['check'])

    def test_a_table_that_filled_late_is_not_stale(self):
        self.confirmed = False
        table = self.open()
        PokerTable.objects.update(created_at=timezone.now() - timedelta(hours=25))
        services.join_table(self.users[1], table.pk)
        self.assertEqual(services.cancel_stale_tables(), 0)
        PokerSeat.objects.update(joined_at=timezone.now() - timedelta(hours=25))
        self.assertEqual(services.cancel_stale_tables(), 1)

    def test_spending_limit_stops_the_entry(self):
        table = self.open(seats=6)
        with patch.object(services, 'check_spend', side_effect=SpendingLimitReached('Daily limit reached.')):
            with self.assertRaisesRegex(ValueError, 'Daily limit'):
                services.join_table(self.users[1], table.pk)
        self.assertEqual(len(self.sent), 1)

    def test_an_entry_counts_once_against_the_daily_limit(self):
        set_daily_cap(self.users[0], Decimal('10'))
        self.open(seats=6)
        self.open(seats=6)
        with self.assertRaises(SpendingLimitReached):
            self.open(seats=6)
        self.assertEqual(len(self.sent), 2)

    def test_wallet_stays_while_coins_are_at_stake(self):
        table = self.open()
        self.assertEqual(services.wallet_commitments(self.users[0]), ['Finish or leave your paid poker games.'])
        services.leave_table(self.users[0], table.pk)
        self.assertEqual(services.wallet_commitments(self.users[0]), ['Wait for your poker refund or prize to arrive.'])
        services.move_payments_on(table.pk)
        self.assertEqual(services.wallet_commitments(self.users[0]), [])
        system = get_user_model().objects.get(username='system')
        self.assertEqual(len(services.wallet_commitments(system)), 1)

    def test_wallet_page_knows_about_poker(self):
        self.open()
        self.assertIn('Finish or leave your paid poker games.', replacement_commitments(self.users[0]))
