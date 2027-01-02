"""Two copies of the site use each other's pools, lending and savings. Neither has a public address.

This one is the first copy, and second_site.py the other one, with its own process, database and key. Their notes go over the
relay that is part of the site (Lightning/relay_site.py), served by waitress like the public site. Results are read from the node.
"""
import threading
from contextlib import ExitStack
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from e2e_regtest import MODE, SecondSite, check, free_port

THERE = 'APPLES'


class SiteRelay:
    """The relay at /relay/ of a DeFi Tome site."""

    def __init__(self):
        from Tome.wsgi import application
        from waitress import create_server
        port = free_port()
        self.url = f'http://127.0.0.1:{port}/relay/'
        self.server = create_server(application, listen=f'127.0.0.1:{port}', threads=4)
        threading.Thread(target=self.server.run, daemon=True).start()


def run(world):
    from django.conf import settings
    from Tome.rpc_client import using_network_mode
    world.set_up_house()
    relay = SiteRelay()
    with ExitStack() as after, using_network_mode(MODE):
        after.callback(relay.server.close)
        after.enter_context(patch.object(settings, 'EVRLIGHT_RELAYS', [relay.url]))
        after.enter_context(patch.object(settings, 'ALLOWED_HOSTS', ['*']))
        other = SecondSite(world.node, relay, world.node.datadir / 'pool-site')
        after.callback(other.stop)
        return Both(world, other).use_everything()


class Both:
    def __init__(self, world, other):
        self.world, self.node, self.other = world, world.node, other

    def work(self):
        from django.core.cache import cache
        from DeFi import shared_swaps
        cache.delete('shared-swaps-read')
        cache.delete('practice-refresh')
        shared_swaps.exchange()

    def pass_on(self, first, second):
        """Carry one request all the way: made, signed, sent, confirmed."""
        first()
        second()
        first()
        second()

    def held(self, coin, address=None):
        address = address or self.other.address
        return self.node.evr(address) if coin == 'EVR' else Decimal(self.node.asset(address, coin))

    def there(self, url_name, data, *args, coins=()):
        """The person at the other copy does something with what is here. Returns how much of each coin they gained."""
        before = [self.held(coin) for coin in coins]
        said = self.other.ask('house_post', url_name, data, *args)
        check(any('We asked the other DeFi Tome site' in text for text in said), f'{url_name} said {said}')
        self.pass_on(self.work, lambda: self.other.ask('house_work'))
        status, error, txid = self.other.ask('house_request')
        check(status == 'done', f'{url_name}: {status} {error}')
        self.world.mine()
        check(self.node.confirmations(txid) == 1, f'{url_name}: {txid} is not in a block')
        self.settle()
        return [self.held(coin) - old for coin, old in zip(coins, before, strict=True)]

    def settle(self):
        """Both copies notice the new block, and tell each other what changed."""
        from Chain.actions import refresh_actions
        refresh_actions(limit=1000)
        self.other.ask('house_refresh')
        self.work()
        self.other.ask('house_work')
        self.work()

    def here(self, account, url_name, data, expect):
        self.world.post(account, url_name, {'step': 'confirm', **data}, expect=expect)
        self.world.mine()
        self.settle()

    def ref(self, kind, key):
        found = self.other.ask('house_items')
        check(f'{kind} {key}' in found, f'{kind} {key} is not on the other site, only {list(found)}')
        return found[f'{kind} {key}'][0]

    def use_everything(self):
        from Chain.models import ChainAction, OutsidePerson
        from Frontier.house.models import LendingMarket, SavingsBond, SavingsDesk, TokenPool
        world, other, operator = self.world, self.other, self.world.operator
        account = SimpleNamespace(address=other.address)
        world.send_evr(operator, account, Decimal('3000'))
        world.mine()
        for coin, amount in ((THERE, '5000'), ('TICKETS', '50')):
            world.send_asset(operator, account, coin, Decimal(amount))
            world.mine()

        # ---------- A pool that was made here ----------
        pool = TokenPool.objects.filter(coin_a='EVR', coin_b=THERE).first()
        if pool is None:
            self.here(operator, 'open_pool', {'first': THERE, 'second': 'EVR', 'fee': '0.30'}, 'is being opened')
            pool = TokenPool.objects.get(coin_a='EVR', coin_b=THERE)
        self.here(operator, 'liquidity', {
            'action': 'add', 'pool': pool.pk, 'amount_a': '1000', 'amount_b': '4000', 'min_shares': '1',
        }, 'Put ')
        ref = self.ref('pool', pool.pk)
        check('On another DeFi Tome site' in other.ask('chain_page', 'swap'), 'the other site does not show the pool')

        vault = pool.vault.address
        before = [self.held(coin, vault) for coin in ('EVR', THERE)]
        evr, apples = self.there('swap', {'step': 'preview', 'pool': ref, 'coin': THERE, 'amount': '100'}, coins=('EVR', THERE))
        after = [self.held(coin, vault) for coin in ('EVR', THERE)]
        check(apples == -100 and after[1] - before[1] == 100, f'the swap took {apples}')
        fee = before[0] - after[0] - evr
        check(0 < fee < Decimal('0.1') and evr > 20, f'the swap paid {evr} EVR, with a fee of {fee}')
        check(after[0] * after[1] >= before[0] * before[1], 'the pool lost value')
        shares, = self.there('liquidity', {'step': 'preview', 'pool': ref, 'action': 'add', 'amount_b': '400'}, coins=(pool.share_asset,))
        check(shares > 0, 'no shares arrived')
        self.here(world.seller, 'swap', {'pool': pool.pk, 'coin': 'EVR', 'amount': '300', 'min_receive': '1'}, 'Swapped')
        less, = self.there('claim_fees', {'step': 'preview', 'pool': ref}, coins=(pool.share_asset,))
        check(-shares < less < 0, f'collecting fees took {less} shares')
        evr, less = self.there('liquidity', {
            'step': 'preview', 'pool': ref, 'action': 'remove', 'everything': '1',
        }, coins=('EVR', pool.share_asset))
        check(evr > 90 and self.held(pool.share_asset) == 0, f'taking everything out gave {evr} EVR')

        # ---------- Lending ----------
        self.here(operator, 'manage_oracle', {'action': 'register', 'name': 'Others'}, 'Registered') if not operator_has_source(operator) else None
        # New loans count the least favourable price of the last day (prices.price_range). Earlier scenarios reported other prices
        # of this coin minutes ago, so those are made a day old, as if this one ran the next day.
        from django.utils import timezone
        from Frontier.house.models import PriceReport
        day_ago = timezone.now() - timedelta(days=1, minutes=1)
        PriceReport.objects.filter(coin=THERE).update(created_at=day_ago, expires_at=day_ago)
        self.here(operator, 'submit_price', {'coin': THERE, 'price': '0.25', 'accept_unusual': f'{THERE} 0.25'}, 'Reported')
        market = LendingMarket.objects.filter(coin=THERE).first()
        if market is None:
            self.here(operator, 'open_lending_market', {'coin': THERE, **{
                'base_rate': '2', 'optimal_use': '80', 'slope_low': '4', 'slope_high': '75',
                'borrow_limit': '60', 'liquidation_limit': '75', 'liquidation_bonus': '10',
            }}, 'being made')
            market = LendingMarket.objects.get(coin=THERE)
        self.here(operator, 'deposit_funds', {'market': market.pk, 'amount': '1000', 'min_receipts': '1'}, 'Lent')
        ref = self.ref('market', market.pk)
        check('0.25 EVR' in other.ask('chain_page', 'price_feeds'), 'the price is not on the other site')
        receipts, apples = self.there(
            'deposit_funds', {'step': 'preview', 'market': ref, 'amount': '500'}, coins=(market.receipt_asset, THERE),
        )
        check(receipts > 0 and apples == -500, f'lending gave {receipts} for {apples}')

        tickets = lambda: {name for name in self.node.rpc('listassetbalancesbyaddress', other.address) if '#' in name}
        had = tickets()
        evr, apples = self.there('borrow_funds', {
            'step': 'preview', 'market': ref, 'amount': '200', 'collateral_coin': 'EVR', 'collateral_amount': '100',
        }, coins=('EVR', THERE))
        check(apples == 200 and -106 < evr < -105, f'borrowing gave {apples} for {evr} EVR')
        ticket, = tickets() - had
        loan = self.ref('loan', ticket)
        check('To pay back now' in other.ask('chain_page', 'manage_positions'), 'the loan is not shown there')
        apples, = self.there('repay_loan', {'loan': loan, 'amount': '50'}, coins=(THERE,))
        check(apples == -50 and ticket in tickets(), f'paying back a part took {apples}')
        evr, apples = self.there('repay_loan', {'loan': loan, 'everything': '1'}, coins=('EVR', THERE))
        check(99 < evr < 100 and -151 < apples <= -150 and ticket not in tickets(), f'paying back gave {evr} EVR for {apples}')
        receipts, apples = self.there('withdraw_deposit', {'market': ref, 'everything': '1'}, coins=(market.receipt_asset, THERE))
        check(receipts < 0 and apples >= Decimal('499.5') and self.held(market.receipt_asset) == 0, f'taking out gave {apples}')

        # A loan taken here becomes unsafe, and the person at the other copy pays it off.
        self.here(world.buyer, 'borrow_funds', {
            'market': market.pk, 'amount': '200', 'collateral_coin': 'EVR', 'collateral_amount': '100', 'max_rate': '100',
        }, 'Borrowed')
        self.here(operator, 'submit_price', {'coin': THERE, 'price': '0.45', 'accept_unusual': f'{THERE} 0.45'}, 'Reported')
        loan = market.loans.filter(status='active').latest('pk')
        evr, apples = self.there('liquidate_loan', {'step': 'preview'}, self.ref('loan', loan.ticket_asset), coins=('EVR', THERE))
        loan.refresh_from_db()
        check(98 < evr < 100 and apples <= -200 and loan.status == 'liquidated', f'paying off gave {evr} EVR for {apples}')

        # ---------- Savings ----------
        desk = SavingsDesk.objects.filter(coin=THERE).first()
        if desk is None:
            world.post(operator, 'open_savings_desk', {'coin': THERE, 'rate_30': '5', 'rate_90': '6', 'rate_180': '7', 'rate_365': '8'})
            desk = SavingsDesk.objects.get(coin=THERE)
        self.here(operator, 'fund_savings_desk', {'desk': desk.pk, 'amount': '50'}, 'You added')
        ref, had = self.ref('desk', desk.pk), tickets()
        apples, = self.there('fund_savings_desk', {'step': 'confirm', 'desk': ref, 'amount': '5'}, coins=(THERE,))
        check(apples == -5, f'giving to the fund took {apples}')
        apples, = self.there('purchase_fixed_bond', {'step': 'preview', 'desk': ref, 'amount': '300', 'term_days': '30'}, coins=(THERE,))
        certificate, = tickets() - had
        bond = SavingsBond.objects.get(certificate_asset=certificate)
        check(apples == -300 and 'day' in other.ask('chain_page', 'rates_marketplace'), 'saving went wrong')
        SavingsBond.objects.filter(pk=bond.pk).update(matures_at=bond.matures_at - timedelta(days=31))
        ChainAction.objects.filter(pk=bond.open_action_id).update(updated_at=bond.matures_at)
        self.settle()
        apples, = self.there('redeem_bond', {'step': 'confirm'}, self.ref('bond', certificate), coins=(THERE,))
        check(apples == bond.payout and certificate not in tickets(), f'the certificate paid {apples}, not {bond.payout}')

        person = OutsidePerson.objects.get()
        check(person.addresses == [other.address] and not person.user.has_usable_password(), 'their account here is wrong')
        self.try_to_cheat(pool)
        return self.the_other_way()

    def try_to_cheat(self, pool):
        """What a dishonest copy, or a changed one, could send."""
        from Lightning import nostr
        from Chain import elsewhere
        from Chain.chain import ChainError, call
        world, stranger = self.world, nostr.new_key()
        ask = {
            'network': MODE, 'do': 'swap', 'on': str(pool.pk), 'with': {'coin': 'EVR', 'amount': '10', 'least': '1'},
            'person': stranger, 'addresses': [self.other.address], 'ask': '0' * 36,
        }

        def refused(reason, function, *arguments):
            try:
                function(*arguments)
            except ChainError as exc:
                check(reason in str(exc), f'refused because of "{exc}", not "{reason}"')
            else:
                check(False, f'not refused: {reason}')
        site = nostr.public_key(stranger)
        # The vault as their own purse, and a purse that isn't theirs.
        refused('belongs to this site', elsewhere._prepare, site, {**ask, 'addresses': [pool.vault.address]})
        raw = elsewhere._prepare(site, {**ask, 'addresses': [world.seller.address]})
        refused('missing or wrong', elsewhere._finish, site, ask['ask'], raw)
        # Another transaction than the one that was made here: the swap turned around.
        raw = elsewhere._prepare(site, ask)
        made = call('decoderawtransaction', raw)
        inputs = [{'txid': one['txid'], 'vout': one['vout']} for one in made['vin']]
        changed = call('createrawtransaction', inputs, {self.other.address: 0.5})
        refused('not the transaction', elsewhere._finish, site, ask['ask'], changed)
        refused('took too long', elsewhere._finish, site, ask['ask'], raw)
        for wrong in ({'do': 'open_pool'}, {'with': {'coin': 5}}, {'addresses': []}, {'person': 'me'}):
            refused('could not be read', elsewhere._prepare, site, {**ask, **wrong})
        refused('other network', elsewhere._prepare, site, {**ask, 'network': 'mainnet' if MODE == 'testnet' else 'testnet'})

    def the_other_way(self):
        """A pool made at the other copy, used from here."""
        from Chain.models import OutsideRequest, SharedItem
        world, other = self.world, self.other
        other.ask('house_admin')

        def own(name, data):
            said = other.ask('house_post', name, {'step': 'confirm', **data})
            world.mine()
            self.settle()
            return said
        own('house_setup', {'root_name': 'SECONDSITE', 'setup_mode': 'new', 'quantity': '100', 'units': '0'})
        own('house_setup', {'setup_mode': 'distribute', 'setup_root': 'SECONDSITE', 'quantity': '50'})
        own('open_pool', {'first': THERE, 'second': 'EVR', 'fee': '1'})
        item = SharedItem.objects.get(kind='pool')
        own('liquidity', {'action': 'add', 'pool': item.key, 'amount_a': '100', 'amount_b': '500', 'min_shares': '1'})
        check(self.held(THERE, item.data['vault']) == 500, 'the other pool was not filled')
        buyer = world.buyer
        had, evr = self.held(THERE, buyer.address), self.held('EVR', buyer.address)
        world.post(buyer, 'swap', {
            'step': 'confirm', 'pool': item.ref, 'coin': 'EVR', 'amount': '10', 'min_receive': '44',
        }, expect='We asked the other DeFi Tome site')
        self.pass_on(lambda: other.ask('house_work'), self.work)
        world.mine()
        request = OutsideRequest.objects.latest('pk')
        check(request.status == 'done', f'the swap at the other site: {request.status} {request.error}')
        got, paid = self.held(THERE, buyer.address) - had, evr - self.held('EVR', buyer.address)
        check(got == Decimal('45.04') and 10 < paid < Decimal('10.1'), f'got {got} for {paid} EVR')
        check('Swapped 10' in world.page(buyer, 'transactions'), 'the swap is not in the history')

        # The other site goes for more than was agreed. Nothing is signed.
        from Chain import elsewhere
        from Chain.chain import user_party
        request.gives, before = {'EVR': '9'}, request.half
        check(before, 'the signed half was not kept')
        world.post(buyer, 'swap', {
            'step': 'confirm', 'pool': item.ref, 'coin': 'EVR', 'amount': '10', 'min_receive': '30',
        }, expect='We asked')
        OutsideRequest.objects.filter(status='asked').update(gives={'EVR': '9'})
        self.pass_on(lambda: other.ask('house_work'), self.work)
        request = OutsideRequest.objects.latest('pk')
        check(request.status == 'failed' and 'did not sign' in request.error and not request.half, f'{request.status}: {request.error}')
        check(elsewhere.is_busy() is False and user_party(buyer.user).change == buyer.address, 'something is still open')
        return f'swap from the other copy cost a fee of {paid - 10} EVR'


def operator_has_source(operator):
    from Frontier.house.prices import active_source
    return active_source(operator.user) is not None
