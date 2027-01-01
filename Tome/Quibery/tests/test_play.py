"""The Quibery with the other quib games: quibs from Quibloom as clerks, towns of Quib Frontier, companies of the Quib Exchange."""
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from Chain.chain import ChainError, EVR, Party, to_sats
from Chain.models import ChainAction, MainAsset
from Exchange import work as exchange_work
from Exchange.models import Job
from Exchange.tests.network import APPLES, ExchangeCase
from Frontier import wharf
from Quibery import clerks, orders, play, record, rules, seals
from Quibery.models import Clerk, Entry, Seal, Vault


def an_order(id_='gap:7:day', desk='teller', finish=('pool_swap',), match=None):
    return orders.Order(id_, desk, 'gap', 'Buy APPLES', 'The pool is cheap.', 'The difference.', '/swap/?pool=7', finish, match or {'pool': 7})


class QuiberyCase(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.board = []
        for target, stand_in in {
            'Quibery.play.orders.board': lambda user, vault, day: (list(self.board), []),
            'Quibery.play.ledger.read': lambda user, warn: ([], None, ''),
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.txids = iter(range(1, 10_000))

    def vault(self, user=None):
        return Vault.objects.get(user=user or self.anna)

    def done(self, kind, user=None, **details):
        """A transaction of the Counting House that is in a block."""
        return ChainAction.objects.create(
            user=user or self.anna, kind=kind, summary=f'Did {kind}', details=details, txid=f'c{next(self.txids):063x}',
            status=ChainAction.STATUS_CONFIRMED,
        )

    def act(self, do, **data):
        return play.act(self.anna, do, {'key': f'k{next(self.txids)}', **data})


class Looking(QuiberyCase):
    def test_a_visitor_sees_the_desks_and_the_ranks(self):
        from django.contrib.auth.models import AnonymousUser
        shown = play.look(AnonymousUser())
        self.assertFalse(shown['is_signed_in'])
        self.assertEqual([desk['name'] for desk in shown['desks']], ['Teller', 'Pool keeper', 'Lender', 'Saver', 'Appraiser'])
        self.assertEqual(shown['ranks'][3]['name'], 'Master of Coin')

    def test_the_first_look_opens_a_vault_with_a_record(self):
        shown = play.look(self.anna)
        vault = self.vault()
        self.assertEqual(list(vault.entries.values_list('kind', flat=True)), ['open'])
        self.assertEqual(shown['rank']['name'], 'Counter hand')
        self.assertEqual(shown['record']['head'], vault.head)
        self.assertTrue(record.check(record.export(vault)))

    def test_the_pages(self):
        self.assertContains(self.client.get(reverse('quibery')), 'The Quibery')
        self.assertContains(self.client.get(reverse('quibery_frame')), 'quibery/app/index.pck')
        self.assertEqual(self.client.get(reverse('quibery_state')).json()['is_signed_in'], False)
        self.assertEqual(self.client.post(reverse('quibery_act'), {}, content_type='application/json').status_code, 401)
        self.client.force_login(self.anna)
        self.assertTrue(self.client.get(reverse('quibery_state')).json()['is_signed_in'])
        shown = self.client.get(reverse('quibery_record')).json()
        self.assertEqual([one['kind'] for one in shown['entries']], ['open'])
        answer = self.client.post(reverse('quibery_act'), {'do': 'take', 'key': 'x', 'order': 'nope'}, content_type='application/json').json()
        self.assertEqual(answer, {'ok': False, 'problem': 'This order is no longer on the board. Look at it again.'})

    def test_the_counting_house_and_the_arcade_lead_here(self):
        self.assertContains(self.client.get(reverse('counting_house')), reverse('quibery'))
        self.client.force_login(self.anna)
        self.assertContains(self.client.get(reverse('dec_poker_lobby')), 'Go to the Quibery')


class Clerks(QuiberyCase):
    def test_a_grown_quib_from_quibloom_sits_at_a_desk(self):
        quib = self.grown()
        shown = play.look(self.anna)
        self.assertEqual([(one['id'], one['why_not']) for one in shown['wallet']], [(quib.pk, '')])
        shown = self.act('seat', desk='teller', quib=quib.pk)
        self.assertIn('sits at the teller\'s desk', shown['result']['words'])
        self.assertEqual([(one['desk'], one['id'], one['skill_name']) for one in shown['clerks']], [('teller', quib.pk, 'New')])
        self.assertEqual(self.vault().entries.last().data, {'desk': 'teller', 'quib': quib.asset, 'at': self.vault().entries.last().data['at']})

    def test_a_desk_opens_with_a_rank(self):
        quib = self.grown()
        play.look(self.anna)
        with self.assertRaisesMessage(ChainError, 'lender\'s desk opens at a higher rank'):
            self.act('seat', desk='lender', quib=quib.pk)

    def test_a_baby_quib_cannot_be_a_clerk(self):
        quib = self.grown(stage=1)
        play.look(self.anna)
        with self.assertRaisesMessage(ChainError, 'Only fully grown quibs can be clerks'):
            self.act('seat', desk='teller', quib=quib.pk)

    def test_a_clerk_can_not_move_into_a_town(self):
        quib = self.grown()
        land = self.open_town(start_grown=True)
        play.look(self.anna)
        self.act('seat', desk='keeper', quib=quib.pk)
        found = dict(wharf.wallet_quibs(land, self.anna))
        self.assertIn('works as the pool keeper of a Quibery vault', found[Quibery_quib(quib)])
        with self.assertRaisesMessage(ChainError, 'Let it leave its desk in the Quibery first'):
            wharf.settle_quib(land, self.anna, quib.asset)
        self.act('unseat', desk='keeper')
        self.assertEqual(dict(wharf.wallet_quibs(land, self.anna))[Quibery_quib(quib)], '')

    def test_a_quib_works_for_a_company_or_as_a_clerk_not_both(self):
        quib = self.grown()
        company = self.found()
        play.look(self.anna)
        self.act('seat', desk='teller', quib=quib.pk)
        with self.assertRaisesMessage(ChainError, 'works as the teller of a Quibery vault'):
            exchange_work.start(self.anna, company, quib.pk, Job.WORK)
        self.act('unseat', desk='teller')
        exchange_work.start(self.anna, company, quib.pk, Job.WORK)
        with self.assertRaisesMessage(ChainError, 'works for a company on the Quib Exchange'):
            self.act('seat', desk='teller', quib=quib.pk)

    def test_a_clerk_that_leaves_the_wallet_leaves_its_desk(self):
        quib = self.grown()
        play.look(self.anna)
        self.act('seat', desk='teller', quib=quib.pk)
        self.ledger['anna', quib.asset] = 0
        self.ledger['ben', quib.asset] = 1
        shown = play.look(self.anna)
        self.assertEqual((shown['clerks'], len(shown['left'])), ([], 1))
        self.assertEqual(self.vault().entries.last().data['why'], 'left the wallet')
        self.assertFalse(Clerk.objects.exists())

    def test_the_same_key_does_a_thing_once(self):
        quib = self.grown()
        play.look(self.anna)
        first = play.act(self.anna, 'seat', {'key': 'same', 'desk': 'teller', 'quib': quib.pk})
        again = play.act(self.anna, 'seat', {'key': 'same', 'desk': 'teller', 'quib': quib.pk})
        self.assertEqual(first['result'], again['result'])
        self.assertEqual(self.vault().entries.filter(kind='seat').count(), 1)


def Quibery_quib(quib):
    from Quibloom.models import Quib
    return Quib.objects.get(pk=quib.pk)


class Work(QuiberyCase):
    def test_confirmed_transactions_since_the_vault_opened_count_as_work(self):
        before = self.done('pool_swap')
        play.look(self.anna)
        self.done('pool_swap', pool=7)
        self.done('lend')
        ChainAction.objects.create(user=self.anna, kind='pool_swap', txid='f' * 64, status=ChainAction.STATUS_SENT)
        self.done('pool_swap', user=self.ben)
        shown = play.look(self.anna)
        self.assertEqual(shown['progress'], {'works': 2, 'days': 1, 'desks': 2, 'orders': 0})
        txids = list(Entry.objects.filter(kind='work').values_list('data__txid', flat=True))
        self.assertNotIn(before.txid, txids)
        self.assertEqual(len(txids), 2)
        self.assertEqual(len(shown['news']), 2)
        play.look(self.anna)
        self.assertEqual(Entry.objects.filter(kind='work').count(), 2)

    def test_a_clerk_gets_skill_from_work_at_its_desk(self):
        quib = self.grown()
        play.look(self.anna)
        self.act('seat', desk='teller', quib=quib.pk)
        for _ in range(3):
            self.done('pool_swap')
        self.done('pool_deposit')
        shown = play.look(self.anna)
        self.assertEqual(shown['clerks'][0]['works'], 3)

    def test_an_order_is_taken_and_finished_by_a_swap_in_its_pool(self):
        quib = self.grown()
        play.look(self.anna)
        self.act('seat', desk='teller', quib=quib.pk)
        self.board = [an_order()]
        shown = self.act('take', order='gap:7:day')
        self.assertEqual(shown['result']['url'], '/swap/?pool=7')
        self.assertTrue(shown['board'][0]['taken'])
        with self.assertRaisesMessage(ChainError, 'already took this order'):
            self.act('take', order='gap:7:day')
        self.done('pool_swap', pool=8)
        self.assertEqual(play.look(self.anna)['progress']['orders'], 0)
        self.done('pool_swap', pool=7)
        shown = play.look(self.anna)
        self.assertEqual(shown['progress']['orders'], 1)
        self.assertTrue(shown['board'][0]['done'])

    def test_a_counter_hand_takes_three_orders_a_day(self):
        play.look(self.anna)
        self.board = [an_order(f'gap:{n}:day') for n in range(4)]
        for n in range(3):
            self.act('take', order=f'gap:{n}:day')
        with self.assertRaisesMessage(ChainError, 'you can take 3 orders a day'):
            self.act('take', order='gap:3:day')
        self.act('drop', order='gap:0:day')
        self.act('take', order='gap:3:day')


class Seals(QuiberyCase):
    def setUp(self):
        super().setUp()
        self.assertTrue(MainAsset.objects.here().exists())
        self.published = []
        test = self

        class Recorder(seals.AtomicTransaction):
            def build(self):
                test.issued = self.issue
                return {'signed': '00', 'txid': f'e{next(test.txids):063x}', 'fee': Decimal('0.01')}
        for target, stand_in in {
            'Quibery.seals.AtomicTransaction': Recorder,
            'Quibery.seals.user_party': lambda user: Party(keys={}, change=user.username),
            'Quibery.seals.treasury_party': lambda issuer=None: Party(keys={}, change='treasury'),
            'Quibery.seals.new_name': lambda issuer, pattern: 'PRACTICE' + pattern.format('ABCD1234'),
            'Quibery.seals.publish_metadata': lambda asset, **told: self.published.append((asset, told)) or 'QmSeal',
            'Chain.actions.submit_signed_transaction': lambda signed: None,
            'Chain.actions.assert_broadcast_allowed': lambda *args, **kwargs: None,
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def reach_teller(self):
        vault = record.open_vault(self.anna, 'testnet')
        with patch('Quibery.play._block_time', side_effect=lambda action: 1_767_225_600 + 86_400 * (int(action.txid[1:], 16) % 3)):
            for _ in range(3):
                self.done('pool_swap')
                self.done('pool_deposit')
                self.done('pool_swap')
            play.catch_up(vault)
        from django.db import transaction
        with transaction.atomic():
            vault = record.locked(vault.pk)
            for number in range(2):
                record.add(vault, 'take', {'order': f'o{number}', 'desk': 'teller', 'kind': 'gap', 'finish': ['pool_swap'], 'day': 'd', 'at': 0})
                record.add(vault, 'done', {'order': f'o{number}', 'txid': 'x'})
        return vault

    def test_a_counter_hand_has_nothing_to_seal(self):
        vault = record.open_vault(self.anna, 'testnet')
        with self.assertRaisesMessage(ChainError, 'first seal is for the rank of teller'):
            seals.make(self.anna, vault)

    def test_a_teller_makes_a_seal_whose_details_hold_the_proof(self):
        vault = self.reach_teller()
        state = record.replay(vault)
        self.assertEqual(state.rank.name, 'Teller')
        action = seals.make(self.anna, vault)
        self.assertEqual(action.kind, 'quibery_seal')
        asset, told = self.published[0]
        self.assertEqual(asset, 'PRACTICE#SEAL1-ABCD1234')
        self.assertEqual(told['terms']['record_hash'], vault.head)
        self.assertEqual(told['terms']['transactions'], state.txids)
        self.assertEqual(self.issued['kind'], 'unique')
        self.assertFalse(play.look(self.anna)['can_seal'])
        with self.assertRaisesMessage(ChainError, 'already have the seal of a teller'):
            seals.make(self.anna, vault)
        ChainAction.objects.filter(pk=action.pk).update(status=ChainAction.STATUS_CONFIRMED)
        shown = play.look(self.anna)
        self.assertEqual(shown['rank']['sealed'], asset)
        self.assertEqual(self.vault().entries.filter(kind='seal').count(), 1)

    def test_a_failed_seal_can_be_made_again(self):
        vault = self.reach_teller()
        action = seals.make(self.anna, vault)
        ChainAction.objects.filter(pk=action.pk).update(status=ChainAction.STATUS_FAILED)
        self.assertTrue(play.look(self.anna)['can_seal'])
        seals.make(self.anna, vault)
        self.assertEqual(Seal.objects.count(), 1)


class Record(QuiberyCase):
    """Writes what the site answers to games/quibery/tests/site.json, where the game's checks and the Godot editor play with it.
    Only with QUIBERY_RECORD=1. Either way, it checks that the answers can be written as JSON."""

    def test_sample_answers(self):
        import json
        import os
        from pathlib import Path
        from django.contrib.auth.models import AnonymousUser
        from django.conf import settings
        visitor = play.look(AnonymousUser())
        teller, keeper, resting = self.grown(), self.grown(), self.grown()
        play.look(self.anna)
        self.act('seat', desk='teller', quib=teller.pk)
        self.act('seat', desk='keeper', quib=keeper.pk)
        for kind in ('pool_swap', 'pool_swap', 'pool_deposit', 'savings_buy'):
            self.done(kind, pool=7)
        self.board = [
            orders.Order('gap:7:day', 'teller', 'gap', 'Buy HARBOUR: the pool is 6.2% below its price',
                         'The pool sells HARBOUR for 0.047 EVR, and price reporters say 0.05 EVR. Swapping EVR for HARBOUR pulls the pool back '
                         'towards the fair price. It is the coin of the town Harbour Town.',
                         'The difference in price, less the pool fee and the network fee.', '/arcade/frontier/counting-house/swap/?pool=7',
                         ('pool_swap',), {'pool': 7}, 'town', 'Harbour Town', 2),
            orders.Order('open:APPLES:day', 'keeper', 'open', 'Open a pool for APPLES', 'Nobody can swap APPLES for EVR in a pool yet. '
                         'It is the coin of the company Apple Orchard on the Quib Exchange.',
                         'You set the pool fee, and the fees of every swap go to whoever puts coins in.', '/arcade/frontier/counting-house/pools/open/',
                         ('pool_open',), {}, 'company', 'Apple Orchard', 6),
        ]
        self.act('take', order='open:APPLES:day')
        rows = [
            {'kind': 'pool', 'title': 'EVR/HARBOUR pool', 'words': '2.5% of the pool. Fees so far: 0.4 EVR and 8 HARBOUR.', 'alert': False},
            {'kind': 'loan', 'title': 'Loan of EVR', 'words': 'You owe 40 EVR. Health 1.08; below 1 anyone can settle it.', 'alert': True},
            {'kind': 'bond', 'title': 'Savings of HARBOUR', 'words': '520 HARBOUR on Mar 02, 2027.', 'alert': False},
        ]
        with patch('Quibery.play.ledger.read', lambda user, warn: (rows, Decimal('6.25'), '')):
            playing = play.look(self.anna)
        self.assertEqual(len(playing['clerks']), 2)
        self.assertEqual(len(playing['wallet']), 3)
        self.assertEqual(playing['progress']['works'], 4)
        self.assertEqual((playing['quibery_rate'], playing['market_rate']), ('4.00', '6.25'), 'the rate the admins set, and the market\'s')
        text = json.dumps({'visitor': visitor, 'playing': playing}, indent=1, sort_keys=True, default=str)
        if os.environ.get('QUIBERY_RECORD'):
            Path(settings.BASE_DIR).parent.joinpath('games', 'quibery', 'tests', 'site.json').write_text(text + '\n')
