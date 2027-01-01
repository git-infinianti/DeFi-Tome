"""Three copies of the site guard one town of Quib Frontier. Two of them have to agree before anything leaves it.

This process is the site of the town. The guards are second_site.py twice, each with its own database and key. They talk over the
relay that is part of the site. The town then tries to cheat in every way that its own site could.
"""
import json
import time
from contextlib import ExitStack
from decimal import Decimal
from unittest.mock import patch

from e2e_regtest import MODE, SecondSite, check

from .frontier import SATS, Towns, check_statement, form_of, from_before
from .others import SiteRelay
from .quibloom import refused


def run(world):
    from django.conf import settings
    from DeFi import calls
    from Tome.rpc_client import using_network_mode
    world.set_up_house()
    relay = SiteRelay()
    with ExitStack() as after, using_network_mode(MODE):
        after.callback(relay.server.close)
        after.enter_context(patch.object(settings, 'EVRLIGHT_RELAYS', [relay.url]))
        after.enter_context(patch.object(settings, 'ALLOWED_HOSTS', ['*']))
        after.enter_context(patch('Frontier.manage.storage_is_ready', lambda: True))
        after.enter_context(patch('Frontier.guards.PATIENCE', 12))
        sites = [SecondSite(world.node, relay, world.node.datadir / f'guard-{name}') for name in ('one', 'two')]
        for site in sites:
            after.callback(site.stop)
            site.ask('guard_listen', True)
        after.enter_context(calls.answering())
        return Guarded(world, sites).everything()


class Guarded:
    def __init__(self, world, sites):
        self.world, self.node, self.sites, self.towns = world, world.node, sites, Towns(world)

    def reload(self):
        from Frontier.models import Land
        self.land = Land.objects.get(title='Guarded Bay')
        return self.land

    def catch_up(self):
        from Frontier import deeds
        last = deeds.last_of(self.land).number
        found = [site.ask('guard_work') for site in self.sites]
        check(all(one[0] == last and not one[1] for one in found), f'the guards are at {found}, and the town at {last}')
        return found

    def everything(self):
        from Frontier import guards, wharf
        world, towns = self.world, self.towns
        world.post(world.operator, 'frontier_create', {**from_before(form_of(world, 'Guarded Bay')), 'coin-from': 'new', 'step': 'confirm'},
                   expect='is being set up')
        towns.block()
        land = self.reload()
        check(land.status == 'open', f'the town is {land.status}')
        ann, ben = towns.person('ann-guarded', evr=20), towns.person('ben-guarded', evr=20)
        for one, amount in ((ann, 500), (ben, 300)):
            world.send_asset(world.operator, one, land.wares['berry'].asset, Decimal(amount)) if False else None
        helper = towns.see(ann, land)['me']['residents'][0]['id']
        towns.ask(ann, land, 'gather', resident=helper, good='berry', hours=8)

        # ---------- Two sites offer, check everything, and the coins move ----------
        own, old_pot = guards.own_site(), land.pot.address
        for site in self.sites:
            check(site.ask('guard_offer', own, land.pk) == 'Guarded Bay', 'another town')
        refused('has not checked the town yet', guards.share, land, world.operator.user, [one.pk for one in land.guards.all()])
        self.catch_up()
        refused('Choose 2 to 8', guards.share, land, world.operator.user, [land.guards.first().pk])
        guards.share(land, world.operator.user, [one.pk for one in land.guards.all()])
        towns.block()
        land = self.reload()
        check(land.pot.address != old_pot and all(self.node.asset(old_pot, ware.asset) == 0 for ware in land.wares.values()), 'not all moved')
        found = self.catch_up()
        check(all(one[2] == land.pot.address for one in found), 'the guards look at another address')

        # ---------- Play, bring and take ----------
        # Two trips, so that selling the berries earns enough for what is taken out below (0.6 in all).
        self.hours(9)
        with self.later():
            towns.ask(ann, land, 'collect', resident=helper)
            towns.ask(ann, land, 'gather', resident=helper, good='berry', hours=8)
        self.hours(9)
        with self.later():
            towns.ask(ann, land, 'collect', resident=helper)
            towns.ask(ann, land, 'trade', good='berry', side='sell', amount=str(towns.purse(ann, land, 'berry')), least='0.01', key='one')
        fee, shipment = self.take(ann, 'coin')
        check_statement(towns, shipment, ann, land)
        check(Decimal(shipment.sats) / SATS >= Decimal('0.75'), f'selling the berries earned only {Decimal(shipment.sats) / SATS}')
        towns.world.post(ann, 'frontier_bring', {'unit': 'coin', 'amount': '0.75'}, (land.pk,), expect='is on its way into town')
        towns.block()
        check(towns.purse(ann, land) >= Decimal('0.75'), 'what came to the shared address was not counted')
        self.catch_up()

        # ---------- EVR for artisans: in, and out again with both signatures ----------
        towns.world.post(ann, 'frontier_bring', {'unit': 'evr', 'amount': '3'}, (land.pk,), expect='is on its way into town')
        towns.block()
        check(towns.purse(ann, land, 'evr') == 3 == self.node.evr(land.pot.address), 'the EVR was not counted')
        before = self.node.evr(ann.address)
        evr_fee, _shipment = self.take(ann, 'evr', '1.25')
        check(self.node.evr(ann.address) == before + Decimal('1.25') - evr_fee, 'the fee came from somewhere else')
        check(self.node.evr(land.pot.address) == Decimal('1.75'), 'the town paid for something')
        self.catch_up()

        # ---------- The network refuses a payment, and the town sends it again ----------
        from Wallet.rpc import TransactionRejected
        ware, had, held = land.wares['coin'], self.node.asset(ann.address, land.wares['coin'].asset), towns.purse(ann, land)
        with patch('Frontier.guards.submit_signed_transaction', side_effect=TransactionRejected('64: bad-txns-nonstandard-inputs')), self.later():
            world.post(ann, 'frontier_take', {'unit': 'coin', 'amount': '0.1'}, (land.pk,))
        refused_one = self.last_out(ann)
        check(refused_one.action.status == 'failed' and refused_one.raw, f'it is {refused_one.action.status}')
        check(towns.purse(ann, land) == held - Decimal('0.1'), 'it is not taken off in town')
        refused('still on its way', wharf.take, land, ann.user, 'coin', '0.1')
        # What the regular job of the site does.
        check(guards.work() == 0, 'something went wrong')
        refused_one = self.last_out(ann)
        check(refused_one.action.status == 'sent', f'it was not sent again: {refused_one.action.status} {refused_one.action.error}')
        first = guards.places(refused_one.raw)[0]
        check(not guards._is_ours(land, first), 'the coins of the town come first in the payment')
        towns.block()
        check(self.node.asset(ann.address, ware.asset) == had + Decimal('0.1'), 'it did not arrive once')
        check(towns.purse(ann, land) == held - Decimal('0.1'), 'it was taken off twice')
        check(guards.work() == 0 and self.last_out(ann).pk == refused_one.pk, 'it was made a third time')
        self.catch_up()

        # ---------- One guard is off, then both ----------
        self.sites[0].ask('guard_listen', False)
        self.take(ann, 'coin', '0.25')
        self.sites[1].ask('guard_listen', False)
        before = self.node.asset(ann.address, land.wares['coin'].asset)
        world.post(ann, 'frontier_take', {'unit': 'coin', 'amount': '0.25'}, (land.pk,))
        waiting = self.last_out(ann)
        check(waiting.action.signed_tx == '' and waiting.action.status == 'sending', 'it was sent without the guards')
        page = towns.town_page(ann, land)
        check('sites that guard' in page, 'the page does not say what it waits for')
        # The coins for its fee are spent meanwhile, so the network refuses it, and it is made once more.
        self.spend_all_evr(ann)
        for site in self.sites:
            site.ask('guard_listen', True)
        # They answer only what is asked after that second.
        time.sleep(1.5)
        for _round in range(4):
            guards.work()
            waiting.refresh_from_db()
            if waiting.action.status == 'sent':
                break
        check(waiting.action.status == 'sent', f'it is {waiting.action.status}: {waiting.action.error}; {list(land.guards.values_list("number", "problem"))}')
        towns.block()
        check(self.node.asset(ann.address, land.wares['coin'].asset) == before + Decimal('0.25'), 'it did not arrive once')
        self.catch_up()

        cheats = self.cheat(ann, ben)
        return f'a payment that two of three sites signed cost {fee} EVR; {cheats} ways to cheat were refused'

    def later(self):
        from Frontier import clock
        usual, ahead = clock.now, self.towns.ahead
        return patch('Frontier.clock.now', lambda land: usual(land) + ahead)

    def hours(self, hours):
        self.towns.ahead += hours * 3600
        for site in self.sites:
            site.ask('guard_ahead', self.towns.ahead)
        with self.later():
            from Frontier import play
            play.pass_time(self.land)

    def last_out(self, account):
        from Frontier.models import Shipment
        return Shipment.objects.select_related('action').filter(kind='out', settler__user=account.user).first()

    def take(self, account, unit, amount=''):
        ware = self.land.cargo[unit]
        had = self.node.asset(account.address, ware.asset)
        with self.later():
            self.world.post(account, 'frontier_take', {'unit': unit, 'amount': amount}, (self.land.pk,), expect='is on its way to your wallet')
        shipment = self.last_out(account)
        check(shipment.action.status == 'sent', f'the payment is {shipment.action.status}: {shipment.action.error}; guards {list(self.land.guards.values_list("number", "problem"))}')
        self.towns.block()
        check(unit == 'evr' or self.node.asset(account.address, ware.asset) == had + Decimal(shipment.sats) / SATS, 'something else arrived')
        fee = self.towns.fee(self.towns.last('frontier_take'))
        # Its own site can't move anything alone.
        return fee, shipment

    def spend_all_evr(self, account):
        """In small coins to itself, so that nothing the waiting payment wanted to spend is left."""
        from Chain.chain import AtomicTransaction, balance, user_party
        party = user_party(account.user)
        build = AtomicTransaction(party)
        build.move(party, self.world.operator.address, 'EVR', balance(party.addresses, 'EVR') - Decimal('10'))
        self.node.rpc('sendrawtransaction', build.build()['signed'])
        self.world.mine()

    # ---------- What the site of the town could try ----------

    def cheat(self, ann, ben):
        from Frontier import guards, wharf
        from Frontier.models import Deed, Settler, Shipment
        from Frontier.turn import take_turn
        from Chain.chain import AtomicTransaction, sign_part, user_party
        land = self.reload()
        coin = land.wares['coin'].asset
        count = 0

        # Send coins to itself with its own key alone.
        build = AtomicTransaction(user_party(self.world.operator.user))
        build.move(guards.pot_party(land), self.world.operator.address, coin, 1000)
        built = build.build()
        signed, is_complete = sign_part(built['raw'], built['keys'], land.pot.address, guards.lock_of(land))
        check(not is_complete, 'one key was enough')
        try:
            self.node.rpc('sendrawtransaction', signed)
            check(False, 'the network took it')
        except RuntimeError:
            count += 1

        # Ask for a signature under something that never was in the record.
        shipment = self.last_out(ann)
        asked = {'do': 'sign', 'network': MODE, 'town': land.pk, 'shipment': 999_999, 'after': land.guards.first().number, 'deeds': ''}
        from DeFi import calls
        check(not calls.ask(land.guards.first().site, guards.SERVICE, asked)['hex'], 'a payment that nobody wrote down was signed')
        count += 1

        # Count a payment that really came in a second time, for somebody else, and let them take it out.
        self.towns.see(ben, land)
        settler, real = Settler.objects.get(land=land, user=ben.user), Shipment.objects.get(land=land, kind='in', unit='coin', settler__user=ann.user)
        data = {'unit': 'coin', 'sats': real.sats, 'txid': real.action.txid, 'shipment': real.pk}
        with take_turn(land, settler, deed=('come_in', data)) as turn:
            wharf._come_in(turn, data)
        self.world.post(ben, 'frontier_take', {'unit': 'coin', 'amount': f'{Decimal(real.sats) / SATS}'}, (land.pk,))
        out = self.last_out(ben)
        check(out, 'the forged payment was not even tried')
        guards.work()
        out.refresh_from_db()
        check(out.action.signed_tx == '' and self.node.asset(ben.address, coin) == 0, 'invented coins left the town')
        states = [site.ask('guard_work') for site in self.sites]
        check(all(one[1] for one in states), f'the guards noticed nothing: {states}')
        problems = list(land.guards.values_list('problem', flat=True))
        check(all(problems), f'the town does not know: {problems}')
        count += 1

        # Their admins look again, and nothing changes.
        found = [site.ask('guard_again') for site in self.sites]
        check(all(one[1] for one in found), f'it was forgotten: {found}')

        # And change the past: the digest of every later deed would be another one.
        first = Deed.objects.filter(land=land).order_by('number')[5]
        body = json.loads(first.body)
        body['at'] += 1
        from Frontier import deeds
        check(deeds.digest(deeds.pack(body)) != first.digest, 'the past can be changed')
        check(shipment.pk != out.pk and Shipment.objects.exists(), 'no payments')
        return count + 1
