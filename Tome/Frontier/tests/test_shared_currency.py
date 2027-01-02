"""Quibloom and towns have independent currencies."""
import json
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from Chain.chain import EVR, to_amount, to_sats
from Chain.models import ChainAction, MainAsset
from Frontier import open as opening, wharf
from Frontier.forms import TownForm
from Frontier.models import BERRY, COIN, Event, Land, Resident
from Quibloom import coin, game, proof, quibs
from Quibloom.care import GROWS_INTO
from Quibloom.forms import EXISTING, NEW, GameForm
from Quibloom.models import Garden
from Quibloom.test_coin import APPLES, FEE, SPARK
from Quibloom.test_game import FLAT
from Tome.rpc_client import using_network_mode
from User.testing import confirm_password_recently

from .test_pages import PageCase

ROOT, BLOOM = 'PRACTICE', 'BLOOM'  # independent assets in the simulated ledger


class SharedCurrencyCase(PageCase):
    def setUp(self):
        super().setUp()
        self.issuer = MainAsset.objects.get()
        self.issuer.action = ChainAction.objects.create(
            user=self.staff, kind='setup', status=ChainAction.STATUS_CONFIRMED,
            summary='Confirmed main asset', txid='f' * 64,
        )
        self.issuer.save(update_fields=['action'])
        self.units[ROOT] = 8
        self.supply[ROOT] = 2_000_000
        self.add('staff', ROOT, to_sats(2_000_000))
        self.reissuable.add(ROOT)
        self.units[BLOOM] = 8
        self.supply[BLOOM] = 100000
        self.add('staff', BLOOM, to_sats(100000))
        for target, stand_in in {
            'Quibloom.views.held_coins': self.coins_of,
            'Quibloom.views.storage_is_ready': lambda: True,
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def forms(self, held=None):
        held = self.coins_of(self.staff) if held is None else held
        return GameForm(user=self.staff, held=held), TownForm(user=self.staff, held=held)

    def test_each_game_defaults_to_its_own_currency(self):
        game_form, town_form = self.forms()
        self.assertEqual(game_form['coin_choice'].value(), NEW)
        self.assertEqual(town_form['coin-from'].value(), NEW)
        self.assertNotIn(ROOT, [name for name, _ in town_form.fields['coin-coin'].widget.choices])
        self.assertIn(BLOOM, [name for name, _ in game_form.fields['coin'].widget.choices])

    def test_reject_root_fixed_uncontrolled_and_already_used_town_currency(self):
        def plan(asset):
            return {COIN: {'from': 'existing', 'coin': asset, 'deposit': '500'}}
        before = self.held('staff', ROOT), self.held('staff', EVR), len(self.signed)
        with self.assertRaisesMessage(opening.PlanError, 'Counting House main asset'):
            opening.read_plan(self.staff, 'Root Town', plan(ROOT), {})
        self.reissuable.remove(APPLES)
        with self.assertRaisesMessage(opening.PlanError, 'reissuable'):
            opening.read_plan(self.staff, 'Fixed Town', plan(APPLES), {})
        self.reissuable.add(APPLES)
        self.ledger['staff', f'{APPLES}!'] = 0
        with self.assertRaisesMessage(opening.PlanError, 'administrator token'):
            opening.read_plan(self.staff, 'Uncontrolled Town', plan(APPLES), {})
        self.ledger['staff', f'{APPLES}!'] = to_sats(1)
        self.assertEqual((self.held('staff', ROOT), self.held('staff', EVR), len(self.signed)), before)
        land = opening.create_land(self.staff, 'Apple Town', plan(APPLES))
        with self.assertRaisesMessage(opening.PlanError, 'another town'):
            opening.read_plan(self.staff, 'Duplicate Town', plan(APPLES), {})
        self.confirm()
        opening.refresh_land(land)
        self.assertEqual(land.wares[COIN].asset, APPLES)

    def _open_bloom_garden(self):
        self.client.force_login(self.staff)
        page = self.get('quibloom_create')
        form = page.context['form']
        data = {name: form[name].value() for name in form.fields if form[name].value() is not None}
        data = {**data, **FLAT, 'title': 'Shared Meadow', 'coin_choice': 'existing', 'coin': BLOOM, 'deposit': '100000', 'min_collect': '1', 'care_per_hour': '100'}
        before = self.held('staff', BLOOM), self.held('staff', EVR), Garden.objects.count(), len(self.signed)
        quote = self.post('quibloom_create', step='check', **data)
        self.assertEqual(quote.context['quote']['coin'], BLOOM, quote.context['form'].errors)
        self.assertEqual((self.held('staff', BLOOM), self.held('staff', EVR), Garden.objects.count(), len(self.signed)), before)
        confirm_password_recently(self.client)
        response = self.client.post(reverse('quibloom_create'), {**data, 'step': 'confirm'})
        self.assertEqual(response.status_code, 302, getattr(response, 'context', None))
        garden = Garden.objects.get(title='Shared Meadow')
        self.confirm()
        coin.refresh_garden(garden)
        garden.refresh_from_db()
        self.assertEqual((garden.coin, garden.coin_name, garden.units, garden.is_new_coin, garden.status),
                         (BLOOM, BLOOM, 8, False, Garden.STATUS_OPEN))
        self.assertEqual(self.held(garden.pot.address, BLOOM), 100000)
        self.assertEqual(self.held('staff', BLOOM), before[0] - 100000)
        self.assertEqual(self.held('staff', EVR), before[1] - FEE)
        self.assertEqual(proof.rules_hash(garden.options, BLOOM), garden.rules_hash)
        return garden

    def _open_local_town(self):
        self.client.force_login(self.staff)
        page = self.get('frontier_create')
        self.assertContains(page, 'Each town has its own currency')
        form = page.context['form']
        data = {name: form[name].value() if form[name].value() is not None else '' for name in form.fields}
        data.update(title='Independent Harbour', **{'coin-name': 'LOCAL', 'coin-units': '8'})
        before = self.held('staff', ROOT), self.held('staff', EVR), Land.objects.count(), len(self.signed)
        quote = self.post('frontier_create', step='check', **data)
        self.assertEqual(quote.context['quote']['coin'], 'Local', quote.context['form'].errors)
        self.assertEqual(quote.context['form'].plan.wares[0].asset, f'{ROOT}/LOCAL')
        self.assertEqual(quote.context['quote']['price']['new'], 4)
        self.assertEqual((self.held('staff', ROOT), self.held('staff', EVR), Land.objects.count(), len(self.signed)), before)
        confirm_password_recently(self.client)
        response = self.client.post(reverse('frontier_create'), {**data, 'step': 'confirm'})
        self.assertEqual(response.status_code, 302, getattr(response, 'context', None))
        land = Land.objects.get(title='Independent Harbour')
        self.confirm()
        opening.refresh_land(land)
        land.refresh_from_db()
        self.assertEqual((land.wares[COIN].asset, land.wares[COIN].is_new, land.status),
                         (f'{ROOT}/LOCAL', True, Land.STATUS_OPEN))
        self.assertTrue(land.wares[COIN].reissuable)
        self.assertEqual(self.pot(land), 1000000)
        self.assertEqual(self.held('staff', ROOT), before[0])
        self.assertEqual(self.held('staff', EVR), before[1] - 400 - 4 * FEE)
        return land

    def _act(self, land, action, **data):
        response = self.client.post(reverse('frontier_act', args=[land.pk]),
                                    json.dumps({'do': action, **data}), content_type='application/json')
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertTrue(result['ok'], result.get('problem'))
        return result

    def test_bloom_care_and_local_town_market_and_wages_are_independent(self):
        previous = self.garden
        self.garden = garden = self._open_bloom_garden()
        land = self._open_local_town()
        local = land.wares[COIN].asset
        previous.refresh_from_db()
        self.assertEqual(previous.coin, SPARK)  # never redenominate an old game
        quib = self.hatched()
        self.wait(hours=2)
        game.state(garden, self.anna)
        before = self.held('anna', BLOOM), self.held('anna', EVR), self.held(garden.pot.address, BLOOM)
        payout = coin.collect(garden, self.anna)
        self.assertGreater(payout.amount, 80)
        self.assertEqual((self.held('anna', BLOOM), self.held(garden.pot.address, BLOOM)), (before[0] + payout.amount, before[2] - payout.amount))
        self.assertEqual(self.held('anna', EVR), before[1] - FEE)
        self.assertEqual(payout.proof['coin'], BLOOM)
        ok, findings = proof.check_proof(payout.proof)
        self.assertTrue(ok, findings)

        before = self.held('anna', BLOOM), self.held('anna', EVR), self.held(garden.pot.address, BLOOM)
        order = coin.buy(garden, self.anna, {'cloth': 1})
        self.assertIsNotNone(order.delivered_at)
        self.assertEqual(self.held('anna', BLOOM), before[0] - order.total)
        self.assertEqual(self.held(garden.pot.address, BLOOM), before[2] + order.total - order.burned)
        self.assertEqual(self.held('anna', EVR), before[1] - FEE)

        before = self.held('anna', BLOOM), self.held('anna', EVR), self.held(garden.pot.address, BLOOM)
        payment = quibs.pay_upkeep(garden, self.anna, 'day', 1)
        self.assertIsNotNone(payment.settled_at)
        self.assertEqual(self.held('anna', BLOOM), before[0] - payment.coin_amount)
        self.assertEqual(self.held(garden.pot.address, BLOOM), before[2] + payment.coin_amount - payment.coin_burned)
        self.assertEqual(self.held('anna', EVR), before[1] - payment.amount - FEE)

        # Local coins are funded independently of the site-wide care reward.
        self.give_wallet(self.anna, land, COIN, 50)
        root_before = self.held('anna', BLOOM)
        before = self.held('anna', local), self.held('anna', EVR)
        wharf.bring(land, self.anna, COIN, Decimal(50))
        self.confirm()
        self.assertEqual(self.in_town(land, self.anna), 50)
        self.assertEqual(self.held('anna', local), before[0] - 50)
        self.assertEqual(self.held('anna', EVR), before[1] - FEE)

        # A mature quib can work in a town. Set the fixture to its grown form
        # (ordinary play takes 72 game hours) then use the real wallet move.
        keeper = self.keeper(self.anna)
        keeper.pet = {**keeper.pet, 'stage': 2, 'form': GROWS_INTO[quib.traits['kind']][0]}
        keeper.care_from, keeper.care_log = {}, []
        keeper.save()
        quibs.take_out(garden, self.anna)
        self.confirm()
        wharf.settle_quib(land, self.anna, quib.asset)
        self.confirm()
        resident = Resident.objects.get(quib=quib, land=land)

        self.client.force_login(self.anna)
        quoted = self._act(land, 'quote', good=BERRY, side='buy', amount='10')['result']
        traded = self._act(land, 'trade', good=BERRY, side='buy', amount='10', least=quoted['get'])
        self.assertEqual(traded['wares'][COIN]['asset'], local)
        self.assertGreater(Decimal(traded['result']['fee']), 0)
        self.assertEqual(self.in_town(land, self.anna), 40)
        self.assertGreater(self.in_town(land, self.anna, BERRY), 0)
        self._act(land, 'guard', resident=resident.pk)
        self.wait(hours=24)
        paid = self._act(land, 'collect_wages')
        self.assertEqual(paid['wares'][COIN]['asset'], local)
        wages = Decimal(paid['result']['wages'])
        self.assertGreater(wages, 0)
        tax = Decimal(Event.objects.filter(land=land, kind='income_tax').last().data['tax'])
        self.assertEqual(tax, to_amount(to_sats(wages) * int(land.rules['income_tax'] * 100) // 10000))
        net = wages - tax
        self.assertEqual(self.in_town(land, self.anna), 40 + net)
        before = self.held('anna', local), self.held('anna', EVR)
        wharf.take(land, self.anna, COIN, net)
        self.confirm()
        self.assertEqual(self.in_town(land, self.anna), 40)
        self.assertEqual(self.held('anna', local), before[0] + net)
        self.assertEqual(self.held('anna', EVR), before[1] - FEE)
        self.assertEqual(self.held('anna', SPARK), 0)
        self.assertEqual(self.held('anna', BLOOM), root_before)
        self.check_books(land)
