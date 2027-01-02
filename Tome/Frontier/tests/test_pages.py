"""The pages around the game: who sees what, and what happens with what they send."""
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.urls import reverse

from Frontier import open as opening, options, wharf
from Frontier.models import COIN, Land, Resident, Shipment
from Chain.chain import EVR, NodeUnavailable, to_sats
from Chain.models import ChainAction
from Quibloom.test_coin import APPLES
from Tome.rpc_client import using_network_mode

from .network import NetworkCase
from .test_open import MIXED

PASSWORD = 'pw-for-tests-1'


class PageCase(NetworkCase):
    def setUp(self):
        super().setUp()
        for user in (self.staff, self.anna, self.ben):
            user.set_password(PASSWORD)
            user.save()
        self.staff.is_staff = self.staff.is_superuser = True
        self.staff.save()
        for target in ('Frontier.manage.held_coins',):
            patcher = patch(target, self.coins_of)
            patcher.start()
            self.addCleanup(patcher.stop)
        ready = patch('Frontier.manage.storage_is_ready', lambda: True)
        ready.start()
        self.addCleanup(ready.stop)

    def get(self, name, *args, status=200, **query):
        response = self.client.get(reverse(name, args=args), query)
        self.assertEqual(response.status_code, status)
        return response

    def post(self, name, *args, password=PASSWORD, **data):
        return self.client.post(reverse(name, args=args), {**data, **({'confirm_password': password} if password else {})}, follow=True)


class TownPages(PageCase):
    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED)

    def test_anybody_can_read_how_it_works(self):
        page = self.get('frontier_how', self.land.pk)
        for text in ('No new coins are made for rewards', 'You can lose a quib', 'the site has its keys', self.land.pot.address, self.land.rules_hash):
            self.assertContains(page, text)
        self.assertContains(page, '45% to the Far Reef')
        self.assertNotContains(page, 'staff')

    def test_nothing_on_the_page_uses_words_that_nobody_knows(self):
        self.client.force_login(self.anna)
        for name in ('frontier_how', 'frontier_wharf', 'frontier'):
            text = self.get(name, self.land.pk).content.decode()
            body = text[text.index('container town'):text.index('</footer') if '</footer' in text else None].lower()
            for word in ('liquid', 'collateral', 'staking', 'apy', 'yield', 'oracle', '\u2014'):
                self.assertNotIn(word, body, (name, word))

    def test_the_wharf_is_for_players(self):
        self.assertIn('login', self.client.get(reverse('frontier_wharf', args=[self.land.pk])).url)
        self.give_wallet(self.anna, self.land, COIN, 1)
        self.client.force_login(self.anna)
        page = self.get('frontier_wharf', self.land.pk)
        self.assertContains(page, 'Into town')
        self.assertNotContains(page, 'Manage')
        for name in ('frontier_bring', 'frontier_take', 'frontier_settle', 'frontier_leave'):
            self.get(name, self.land.pk, status=405)

    def test_the_game_can_open_the_wharf(self):
        self.assertContains(self.get('frontier_frame', self.land.pk), reverse('frontier_wharf', args=[self.land.pk]))

    def test_moving_in_and_out_asks_for_the_password_and_leaves_a_statement(self):
        self.give_wallet(self.anna, self.land, COIN, 40)
        self.client.force_login(self.anna)
        asked = self.post('frontier_bring', self.land.pk, unit=COIN, amount='12.25', password='')
        self.assertContains(asked, '12.25 APPLES from your wallet')
        self.assertFalse(Shipment.objects.filter(kind='in').exists())
        self.assertContains(self.post('frontier_bring', self.land.pk, unit=COIN, amount='12.25'), 'is on its way into town')
        self.assertContains(self.get('frontier_wharf', self.land.pk), 'data-wharf="waiting"')
        self.confirm()
        self.assertContains(self.get('frontier_wharf', self.land.pk), 'data-most="12.25"')
        self.assertContains(self.post('frontier_take', self.land.pk, unit=COIN, amount='2'), 'is on its way to your wallet')
        self.confirm()
        shipment = Shipment.objects.get(kind='out')
        self.assertContains(self.get('frontier_wharf', self.land.pk), reverse('frontier_statement', args=[shipment.pk]))
        self.client.logout()
        page = self.get('frontier_statement', shipment.pk)
        self.assertContains(page, 'Everything adds up')
        self.assertContains(page, 'Came from the wallet')
        # In these tests somebody's address is their name.
        self.assertNotIn('anna', page.content.decode().replace('&quot;to&quot;: &quot;anna&quot;', ''))
        self.assertEqual(self.get('frontier_statement', shipment.pk, file='').json(), shipment.statement)
        self.check_books(self.land)

    def test_a_statement_that_was_changed_is_told(self):
        self.arrive(self.anna, self.land, COIN, 5)
        shipment = wharf.take(self.land, self.anna, COIN, 1)
        changed = {**shipment.statement, 'rules_hash': '0' * 64}
        Shipment.objects.filter(pk=shipment.pk).update(statement=changed, statement_cid='other')
        self.assertContains(self.get('frontier_statement', shipment.pk), 'Something is not right')
        Shipment.objects.filter(pk=shipment.pk).update(statement={'nonsense': 1}, statement_cid='worse')
        self.assertContains(self.get('frontier_statement', shipment.pk), 'Something is not right')

    def test_only_what_goes_out_has_a_statement(self):
        self.arrive(self.anna, self.land, COIN, 5)
        self.get('frontier_statement', Shipment.objects.get(kind='in').pk, status=404)

    def test_wrong_amounts_are_refused_kindly(self):
        self.give_wallet(self.anna, self.land, COIN, 3)
        self.client.force_login(self.anna)
        for unit, amount in ((COIN, ''), (COIN, 'x'), (COIN, '-1'), (COIN, '0'), (COIN, '99'), (COIN, 'NaN'), (COIN, '1e99'), ('gold', '1'), ('', '')):
            for name in ('frontier_bring', 'frontier_take'):
                self.assertEqual(self.post(name, self.land.pk, unit=unit, amount=amount).status_code, 200, (name, unit, amount))
        self.assertFalse(Shipment.objects.exists())

    def test_quibs_move_in_and_out(self):
        quib, young = self.grown(), self.grown(self.ben, stage=0)
        self.client.force_login(self.anna)
        page = self.get('frontier_wharf', self.land.pk)
        self.assertContains(page, f'value="{quib.asset}"')
        self.assertContains(self.post('frontier_settle', self.land.pk, asset=quib.asset, password=''), '0.04')
        self.assertContains(self.post('frontier_settle', self.land.pk, asset=quib.asset), 'is on its way into town')
        self.confirm()
        resident = Resident.objects.get(quib=quib)
        self.assertContains(self.get('frontier_wharf', self.land.pk), f'name="resident" value="{resident.pk}"')

        self.client.force_login(self.ben)
        page = self.get('frontier_wharf', self.land.pk)
        # An egg can come, to be raised in the daycare of the town. test_daycare.py has a town without one.
        self.assertContains(page, f'value="{young.asset}"')
        self.assertNotContains(page, f'value="{resident.pk}"')
        # The quib of somebody else.
        self.post('frontier_leave', self.land.pk, resident=resident.pk)
        resident.refresh_from_db()
        self.assertEqual(resident.status, Resident.HERE)

        self.client.force_login(self.anna)
        for nonsense in ('', 'x', '-1', '9' * 40):
            self.assertEqual(self.post('frontier_leave', self.land.pk, resident=nonsense).status_code, 200)
        self.assertContains(self.post('frontier_leave', self.land.pk, resident=resident.pk), 'is on its way to your wallet')

    def test_everything_shows_without_a_node(self):
        self.arrive(self.anna, self.land, COIN, 5)
        off = NodeUnavailable('The network can\'t be reached right now.')
        self.client.force_login(self.anna)
        with patch('Frontier.wharf.balance', side_effect=off):
            page = self.get('frontier_wharf', self.land.pk)
        self.assertContains(page, 'What you have in town is safe')
        self.client.force_login(self.staff)
        with patch('Frontier.open.balance', side_effect=off):
            self.assertContains(self.get('frontier_manage_land', self.land.pk), 'can\'t be checked right now')

    def test_a_town_of_the_other_network_is_not_there(self):
        self.arrive(self.anna, self.land, COIN, 5)
        shipment = wharf.take(self.land, self.anna, COIN, 1)
        Land.objects.update(network_mode='mainnet')
        self.client.force_login(self.staff)
        for name in ('frontier', 'frontier_how', 'frontier_wharf', 'frontier_frame', 'frontier_manage_land'):
            self.get(name, self.land.pk, status=404)
        # What went to a wallet can always be checked.
        self.get('frontier_statement', shipment.pk)

    def test_a_paused_town_lets_people_out(self):
        self.arrive(self.anna, self.land, COIN, 5)
        opening.pause(self.land)
        self.client.force_login(self.anna)
        self.assertContains(self.get('frontier_wharf', self.land.pk), 'nothing can move in right now')
        self.assertContains(self.post('frontier_take', self.land.pk, unit=COIN, amount='5'), 'is on its way to your wallet')
        self.assertContains(self.get('frontier', self.land.pk), 'Time stands still')

    def test_the_lobby(self):
        self.client.force_login(self.anna)
        page = self.get('dec_poker_lobby')
        self.assertContains(page, 'cabinet-town')
        self.assertContains(page, reverse('frontier', args=[self.land.pk]))
        self.assertNotContains(page, reverse('frontier_create'))
        self.client.force_login(self.staff)
        self.assertContains(self.get('dec_poker_lobby'), reverse('frontier_create'))
        self.assertContains(self.get('dec_poker_admin'), reverse('frontier_manage'))
        opening.pause(self.land)
        self.client.force_login(self.anna)
        self.assertNotContains(self.get('dec_poker_lobby'), 'cabinet-town')


class AdminPages(PageCase):
    def form(self, **changes):
        from Frontier.forms import TownForm
        form = TownForm(user=self.staff, held=self.coins_of(self.staff))
        return {**{name: form[name].value() if form[name].value() is not None else '' for name in form.fields}, 'title': 'Harbour Town', **changes}

    def send(self, step, password=PASSWORD, **changes):
        return self.post('frontier_create', step=step, password=password, **self.form(**changes))

    def test_only_for_admins(self):
        land = self.open_town(wares=MIXED)
        for user in (None, self.anna):
            if user:
                self.client.force_login(user)
            for name, args in (('frontier_manage', ()), ('frontier_create', ()), ('frontier_manage_land', (land.pk,))):
                self.get(name, *args, status=302)
            for name in ('frontier_go_on', 'frontier_give_up', 'frontier_supply', 'frontier_pause'):
                self.post(name, land.pk, paused='yes', unit=COIN, amount='1')
        land.refresh_from_db()
        self.assertEqual((land.status, Shipment.objects.count()), (Land.STATUS_OPEN, 0))

    def test_check_then_confirm(self):
        self.client.force_login(self.staff)
        page = self.get('frontier_create')
        self.assertContains(page, 'you can\'t take anything out')
        for option in options.offered():
            self.assertContains(page, f'name="{option.key}"')
        for key in options.fixed():
            self.assertNotContains(page, f'name="{key}"')  # no town helper: towns are worked by players' quibs only
        page = self.send('check')
        self.assertContains(page, 'Check your town')
        self.assertContains(page, '/QUIBCOIN')
        self.assertContains(page, 'The first day')
        self.assertFalse(Land.objects.exists())
        self.assertContains(self.send('edit'), 'value="Harbour Town"')
        self.assertContains(self.send('confirm', password=''), 'password')
        self.assertFalse(Land.objects.exists())
        self.send('confirm')
        land = Land.objects.get()
        self.assertEqual(land.ware_set.exclude(action=None).count(), 4)
        self.confirm()
        self.assertContains(self.get('frontier_manage_land', land.pk), 'Everything that is counted in the town is there')
        self.assertContains(self.get('frontier_manage'), 'Harbour Town')
        # The next one gets names that are free.
        self.assertContains(self.get('frontier_create'), 'value="QUIBCOIN2"')

    def test_what_is_wrong_is_marked(self):
        self.client.force_login(self.staff)
        for name, value, text in (
            ('title', '', 'Give the town a name'), ('coin-name', '!', 'coin-name_error'), ('berry-supply', '-5', 'berry-supply_error'),
            ('stall_fee', '99', 'stall_fee_error'), ('coin-from', 'gift', 'Choose a new one'), ('berry-name', 'QUIBCOIN', 'chosen twice'),
            ('limit_percent', '10', 'What can be borrowed has to be less'), ('timber-units', '12', 'timber-units_error'),
        ):
            with self.subTest(name):
                page = self.send('check', **{name: value})
                self.assertContains(page, text)
                self.assertContains(page, 'nothing was sent')

    def test_one_that_exists(self):
        self.client.force_login(self.staff)
        both = {'coin-from': 'existing', 'coin-coin': APPLES, 'coin-deposit': '500'}
        self.assertContains(self.send('check', **{**both, 'coin-deposit': '5000'}), 'You can put in at most')
        page = self.send('check', **both)
        self.assertContains(page, 'From your wallet')
        self.send('confirm', **both)
        self.confirm()
        land = Land.objects.get()
        opening.refresh_land(land)
        self.assertEqual((land.wares[COIN].asset, land.wares[COIN].is_new, self.pot(land)), (APPLES, False, 500))

    def test_a_new_local_currency_is_suggested_even_when_another_game_uses_a_coin(self):
        self.garden.__class__.objects.filter(pk=self.garden.pk).update(coin=APPLES, status='open', title='Pet Garden')
        self.client.force_login(self.staff)
        page = self.get('frontier_create')
        self.assertContains(page, 'Each town has its own currency')
        self.assertContains(page, 'name="coin-from" value="new" checked')

    def test_too_little_evr(self):
        self.ledger['staff', EVR] = to_sats(50)
        self.client.force_login(self.staff)
        self.assertContains(self.send('check'), 'Receive more first')
        self.send('confirm')
        self.assertFalse(Land.objects.exclude(status=Land.STATUS_FAILED).exists())
        self.assertFalse(ChainAction.objects.filter(kind='frontier_open').exists())

    def test_without_a_node_what_was_typed_stays(self):
        self.client.force_login(self.staff)
        with patch('Frontier.manage.held_coins', side_effect=NodeUnavailable('Off.')):
            page = self.send('check', title='My Typed Town')
        self.assertContains(page, 'My Typed Town')
        self.assertContains(page, 'be reached')

    def test_going_on_after_a_failure(self):
        self.client.force_login(self.staff)
        real, sent = opening._send, []

        def second_fails(*args):
            sent.append(1)
            if len(sent) == 2:
                raise opening.ChainError('The network said no.')
            return real(*args)
        with patch('Frontier.open._send', second_fails):
            self.assertContains(self.send('confirm'), 'The network said no.')
        land = Land.objects.get()
        page = self.get('frontier_manage_land', land.pk)
        self.assertContains(page, 'Not sent yet')
        self.assertNotContains(page, 'Give this town up')
        self.assertContains(self.post('frontier_give_up', land.pk), 'can&#x27;t be given up')
        self.assertContains(self.post('frontier_go_on', land.pk), 'Everything is sent')
        self.confirm()
        self.get('frontier_manage_land', land.pk)
        land.refresh_from_db()
        self.assertEqual((land.status, ChainAction.objects.filter(kind='frontier_open').count()), (Land.STATUS_OPEN, 4))

    def test_supply_and_pause(self):
        land = self.open_town(wares=MIXED)
        self.client.force_login(self.staff)
        self.give_wallet(self.staff, land, COIN, 7)
        before = self.in_town(land, 'chest')
        self.assertContains(self.post('frontier_supply', land.pk, unit=COIN, amount='7', password=''), 'You can&#x27;t take it out again')
        self.assertContains(self.post('frontier_supply', land.pk, unit=COIN, amount='7'), 'It is final after the next block')
        self.confirm()
        self.assertEqual(self.in_town(land, 'chest'), before + 7)
        self.assertContains(self.get('frontier_how', land.pk), 'admins added 7')
        self.post('frontier_pause', land.pk, paused='yes')
        self.assertEqual(Land.objects.get().status, Land.STATUS_PAUSED)
        self.post('frontier_pause', land.pk, paused='no')
        self.assertEqual(Land.objects.get().status, Land.STATUS_OPEN)


class CommandTests(PageCase):
    def run_it(self):
        out = StringIO()
        call_command('refresh_frontier', stdout=out)
        return out.getvalue()

    def test_it_settles_and_lets_time_pass(self):
        land = self.open_town(wares=MIXED)
        self.give_wallet(self.anna, land, COIN, 5)
        wharf.bring(land, self.anna, COIN, 5)
        ChainAction.objects.update(status='confirmed')
        with patch('Frontier.play.tick') as tick:
            self.assertIn('Time passed in 1 towns. 0 problems', self.run_it())
        self.assertEqual(tick.call_count, 1)
        self.assertEqual(self.in_town(land, self.anna), 5)

    def test_one_problem_does_not_stop_the_others(self):
        self.open_town('One', wares=MIXED)
        self.open_town('Two', wares={unit: {'name': f'{unit}2'.upper()} for unit in ('coin', 'berry', 'timber', 'crystal')})
        real = opening.refresh_land

        def broken(land):
            if land.title == 'One':
                raise ValueError('broken')
            return real(land)
        with patch('Frontier.open.refresh_land', broken), self.assertLogs('Frontier.management.commands.refresh_frontier', 'ERROR'):
            self.assertIn('Time passed in 2 towns. 1 problems', self.run_it())

    def test_time_stands_still_on_the_other_network(self):
        with using_network_mode('testnet'):
            land = self.open_town(wares=MIXED)
        Land.objects.filter(pk=land.pk).update(network_mode='mainnet')
        with patch('Frontier.play.tick') as tick:
            self.assertIn('Time passed in 0 towns', self.run_it())
        tick.assert_not_called()

    def test_it_is_one_of_the_jobs(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'deploy'))
        try:
            import jobs
        finally:
            sys.path.pop(0)
        self.assertIn(['refresh_frontier'], [command for command, _seconds in jobs.SHARED_JOBS])

