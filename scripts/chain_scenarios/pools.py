"""Token pools: two people, two pools, every kind of change, exact to the last digit."""
import html
import re
from decimal import Decimal
from unittest.mock import patch

from e2e_regtest import MODE, check

ONE = 100_000_000
MOVED_ON = 'the numbers changed'


def sats(value):
    return int(Decimal(value) * ONE)


def whole(value, units):
    """A result in satoshis, rounded down to what a coin allows."""
    step = 10 ** (8 - units)
    return Decimal(value // step * step) / ONE


def expected_swap(reserve_in, reserve_out, amount, fee_hundredths, units):
    """The published formula, written out separately from the site's code."""
    kept = sats(amount) * (10_000 - fee_hundredths)
    return whole(sats(reserve_out) * kept // (sats(reserve_in) * 10_000 + kept), units)


class PoolCheck:
    """One pool, read from the node and used through the site's pages."""

    def __init__(self, world, pool, units):
        self.world, self.pool, self.units = world, pool, units
        self.vault = pool.vault.address

    def held(self, address, coin):
        if coin == 'EVR':
            return self.world.node.evr(address)
        return Decimal(self.world.node.asset(address, coin))

    def reserves(self):
        return self.held(self.vault, self.pool.coin_a), self.held(self.vault, self.pool.coin_b)

    def shares(self, account):
        return self.held(account.address, self.pool.share_asset)

    def out(self):
        return Decimal(10_000_000) - self.held(self.vault, self.pool.share_asset)

    def quote(self, account, url_name, **data):
        """Look at the numbers, and return the form that agrees to them."""
        from django.urls import reverse
        response = self.world.client(account).post(
            reverse(url_name), {'step': 'preview', 'pool': self.pool.pk, **data},
        )
        page = response.content.decode()
        found = re.search(r'id="quote".*?</section>', page, re.S)
        check(found, f'{url_name} showed no numbers for {data}')
        fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', found.group()))
        fields.pop('csrfmiddlewaretoken', None)
        return {name: html.unescape(value) for name, value in fields.items()}

    def refused(self, account, url_name, reason, **data):
        self.world.post(account, url_name, {'step': 'preview', 'pool': self.pool.pk, **data}, expect=reason)


def snapshot(pool, *accounts):
    coins = (pool.pool.coin_a, pool.pool.coin_b)
    return [[pool.held(account.address, coin) for coin in coins] for account in accounts]


def run(world):
    from Tome.rpc_client import using_network_mode
    from Frontier.house.models import PoolEntry, TokenPool
    from Frontier.house.pools import list_pools, pool_price
    from Wallet.rpc import TransactionRejected

    node, seller, buyer = world.node, world.seller, world.buyer
    issuer = world.set_up_house()

    def open_pool(account, first, second, fee):
        form = {'first': first, 'second': second, 'fee': fee, 'step': 'confirm'}
        before = node.evr(account.address)
        root_before = node.asset(account.address, issuer.root_name)
        treasury_before = node.asset(issuer.treasury.address, issuer.root_name)
        world.post(account, 'open_pool', form, expect='is being opened')
        pool = TokenPool.objects.select_related('vault').latest('id')
        early = PoolCheck(world, pool, None)
        page = world.page(account, 'liquidity', query={'pool': pool.pk})
        check('Being opened' in page, 'the pool looks usable before it is in a block')
        world.post(account, 'liquidity', {
            'step': 'confirm', 'action': 'add', 'pool': pool.pk, 'amount_a': '1', 'amount_b': '1', 'min_shares': '1',
        }, expect='still being opened')
        action = world.confirm('pool_open')
        check(before - node.evr(account.address) == 100 + action.fee_evr, 'opening did not cost 100 EVR and the fee')
        from Chain.service_fees import quote
        fee = quote().amount
        check(root_before - node.asset(account.address, issuer.root_name) == fee and
              node.asset(issuer.treasury.address, issuer.root_name) - treasury_before == fee,
              'ordinary main-asset service fee did not arrive in the treasury')
        check(early.held(early.vault, pool.share_asset) == 10_000_000, 'the shares are not in the vault')
        data = node.rpc('getassetdata', pool.share_asset)
        check(data['units'] == 8 and not data['reissuable'], f'the share coin is wrong: {data}')
        terms = world.ipfs.json(data['ipfs_hash'])['practice']
        check(terms['coins'] == [pool.coin_a, pool.coin_b] and terms['vault'] == early.vault,
              f'the terms on the network are wrong: {terms}')
        check(Decimal(terms['fee_percent']) == Decimal(fee), 'the fee in the terms is wrong')
        world.post(account, 'open_pool', {**form, 'first': second, 'second': first}, expect='already is a pool')
        return pool

    # An opening that the network refuses leaves nothing behind.
    count = TokenPool.objects.count()
    with patch('Chain.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        world.post(seller, 'open_pool', {
            'first': 'APPLES', 'second': 'EVR', 'fee': '0.30', 'step': 'confirm',
        }, expect='did not accept')
    check(TokenPool.objects.count() == count, 'a pool that was never opened is still listed')
    for form, reason in (
        ({'first': 'APPLES', 'second': 'EVR', 'fee': '6'}, 'The fee must be'),
        ({'first': 'APPLES', 'second': 'APPLES', 'fee': '1'}, 'two different coins'),
        ({'first': 'APPLES', 'second': 'NOSUCHCOIN', 'fee': '1'}, 'does not exist'),
    ):
        world.post(seller, 'open_pool', {**form, 'step': 'confirm'}, expect=reason)

    evr_pool = PoolCheck(world, open_pool(seller, 'APPLES', 'EVR', '0.30'), (8, 2))
    item_pool = PoolCheck(world, open_pool(buyer, 'TICKETS', 'APPLES', '5'), (2, 0))
    check((evr_pool.pool.coin_a, evr_pool.pool.coin_b) == ('EVR', 'APPLES'), 'EVR does not come first')
    check((item_pool.pool.coin_a, item_pool.pool.coin_b) == ('APPLES', 'TICKETS'), 'the coins are not in order')

    # ---------- Deposits ----------
    evr_pool.refused(seller, 'liquidity', 'enter an amount for both', action='add', amount_a='1000')
    for pool, account, amounts in (
        (evr_pool, seller, ('1000', '4000')), (item_pool, buyer, ('3000', '70')),
    ):
        before = snapshot(pool, account)
        form = pool.quote(account, 'liquidity', action='add', amount_a=amounts[0], amount_b=amounts[1])
        world.post(account, 'liquidity', form, expect='Put ')
        action = world.confirm('pool_deposit')
        check(pool.reserves() == tuple(map(Decimal, amounts)), f'the pool holds {pool.reserves()}')
        check(pool.shares(account) == 100 == pool.out(), 'the first deposit did not give 100 shares')
        after = snapshot(pool, account)
        spent = [old - new for old, new in zip(before[0], after[0])]
        if pool is evr_pool:
            spent[0] -= action.fee_evr
        check(spent == list(map(Decimal, amounts)), f'the first deposit took {spent}')
    with using_network_mode(MODE):
        check(pool_price('APPLES') == Decimal('0.25'), 'the EVR price of APPLES is wrong')
        check(pool_price('TICKETS') is None, 'TICKETS has an EVR price without an EVR pool')

    # A second person joins with one amount. The other one follows from the pool.
    form = evr_pool.quote(buyer, 'liquidity', action='add', amount_a='', amount_b='1000')
    world.post(buyer, 'liquidity', form, expect='Put 250 EVR and 1000 APPLES')
    world.confirm('pool_deposit')
    check(evr_pool.reserves() == (1250, 5000), f'the pool holds {evr_pool.reserves()}')
    check(evr_pool.shares(buyer) == 25, f'the buyer has {evr_pool.shares(buyer)} shares')
    # Whole coins: 1000 APPLES would match 23.33 TICKETS, so 23 go in and APPLES follow.
    form = item_pool.quote(seller, 'liquidity', action='add', amount_a='1000', amount_b='150')
    world.post(seller, 'liquidity', form, expect='Put 985.72 APPLES and 23 TICKETS')
    world.confirm('pool_deposit')
    check(item_pool.shares(seller) == Decimal('32.85714285'), f'the seller has {item_pool.shares(seller)} shares')
    check(item_pool.reserves() == (Decimal('3985.72'), 93), f'the pool holds {item_pool.reserves()}')
    item_pool.refused(seller, 'liquidity', 'too small', action='add', amount_a='5')
    page = world.page(seller, 'claim_fees')
    check('Nothing to collect yet' in page, 'there are fees before anyone swapped')

    # ---------- Swaps ----------
    def swap(pool, account, coin, amount, mine=True):
        reserves = pool.reserves() if mine else None
        before = snapshot(pool, account)[0]
        form = pool.quote(account, 'swap', coin=coin, amount=amount)
        world.post(account, 'swap', form, expect='Swapped')
        if not mine:
            return form
        action = world.confirm('pool_swap')
        i = 0 if coin == pool.pool.coin_a else 1
        out = expected_swap(reserves[i], reserves[1 - i], amount, int(pool.pool.fee_percent * 100), pool.units[1 - i])
        after, now = snapshot(pool, account)[0], pool.reserves()
        fee = action.fee_evr if pool is evr_pool else 0
        gained = [after[0] - before[0] + fee, after[1] - before[1]]
        check(gained[i] == -Decimal(amount) and gained[1 - i] == out, f'swapping {amount} {coin} gave {gained}, not {out}')
        check(now[i] == reserves[i] + Decimal(amount) and now[1 - i] == reserves[1 - i] - out, 'the pool is wrong')
        check(now[0] * now[1] >= reserves[0] * reserves[1], 'the pool lost value in a swap')
        return out

    swap(evr_pool, buyer, 'EVR', '100')
    swap(evr_pool, seller, 'APPLES', '333.33')
    swap(item_pool, buyer, 'APPLES', '500')
    swap(item_pool, seller, 'TICKETS', '7')
    evr_pool.refused(buyer, 'swap', 'too small', coin='EVR', amount='0.00000001')
    evr_pool.refused(buyer, 'swap', 'one of the two coins', coin='TICKETS', amount='1')
    evr_pool.refused(buyer, 'swap', 'at most 2 decimal', coin='APPLES', amount='1.001')

    # Two people swap within one block, in opposite directions, then once more the same way.
    start = evr_pool.reserves()
    swap(evr_pool, buyer, 'EVR', '50', mine=False)
    swap(evr_pool, seller, 'APPLES', '100', mine=False)
    swap(evr_pool, buyer, 'EVR', '20', mine=False)
    a, b = start
    for amount, coin in ((Decimal(50), 'a'), (Decimal(100), 'b'), (Decimal(20), 'a')):
        product = a * b
        if coin == 'a':
            a, b = a + amount, b - expected_swap(a, b, amount, 30, 2)
        else:
            a, b = a - expected_swap(b, a, amount, 30, 8), b + amount
        check(a * b >= product, 'the pool lost value in a swap')
    world.confirm('pool_swap')
    check(evr_pool.reserves() == (a, b), f'after three swaps in one block: {evr_pool.reserves()}, not {(a, b)}')

    # Agreeing to numbers that are out of date.
    stale = evr_pool.quote(buyer, 'swap', coin='EVR', amount='100')
    swap(evr_pool, seller, 'EVR', '60')
    count = node.evr(buyer.address), evr_pool.reserves()
    world.post(buyer, 'swap', stale, expect='The pool changed since you looked')
    check(count == (node.evr(buyer.address), evr_pool.reserves()), 'a refused swap moved coins')

    # Two transactions worked out from the same amounts, in opposite directions: only one can happen.
    from Frontier.house import pools
    from Chain.chain import ChainError
    with using_network_mode(MODE):
        loaded = pools.load_state(evr_pool.pool)
        pools.swap(seller.user, evr_pool.pool, 'EVR', Decimal(1), Decimal(1))
        late = pools.PoolTransaction(pools.user_party(buyer.user), loaded)
        late.move(late.payer, evr_pool.vault, 'APPLES', Decimal(1))
        late.move(late.vault, buyer.address, 'EVR', Decimal('0.1'))
        try:
            late.build()
        except ChainError as exc:
            check(MOVED_ON in str(exc), f'unexpected refusal: {exc}')
        else:
            check(False, 'a transaction was built on numbers that had changed')
    world.confirm('pool_swap')

    # ---------- Fees ----------
    def claim(pool, account):
        entry = PoolEntry.objects.get(pool=pool.pool, user=account.user).share_value
        reserves, out, held = pool.reserves(), pool.out(), pool.shares(account)
        before = snapshot(pool, account)[0]
        form = pool.quote(account, 'claim_fees')
        world.post(account, 'claim_fees', form, expect='Collected fees of')
        action = world.confirm('pool_claim')
        given = held - pool.shares(account)
        current = (reserves[0] * reserves[1]).sqrt() / out
        # What is left is worth what went in, never less, and to within one step of a share.
        check(entry * held <= current * (held - given) < entry * held + current * Decimal('0.00000002'),
              f'collecting took {given} of {held} shares')
        paid = [whole(sats(reserve) * sats(given) // sats(out), units) for reserve, units in zip(reserves, pool.units)]
        after = snapshot(pool, account)[0]
        fee = action.fee_evr if pool is evr_pool else 0
        check([after[0] - before[0] + fee, after[1] - before[1]] == paid, f'collecting did not pay {paid}')
        check(pool.reserves() == tuple(reserve - part for reserve, part in zip(reserves, paid)), 'the pool is wrong')
        return paid

    # Shares someone was given have earned nothing yet.
    PoolEntry.objects.filter(pool=evr_pool.pool, user=buyer.user).delete()
    check('Nothing to collect yet' in world.page(buyer, 'claim_fees'), 'given shares already have fees')
    world.post(buyer, 'claim_fees', {
        'step': 'confirm', 'pool': evr_pool.pool.pk, 'min_a': '1', 'min_b': '1',
    }, expect='no fees to collect')

    # A claim the network refuses is taken back completely.
    entry = PoolEntry.objects.get(pool=evr_pool.pool, user=seller.user).share_value
    form = evr_pool.quote(seller, 'claim_fees')
    with patch('Chain.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        world.post(seller, 'claim_fees', form, expect='did not accept')
    check(PoolEntry.objects.get(pool=evr_pool.pool, user=seller.user).share_value == entry, 'the claim was not undone')
    swap(evr_pool, buyer, 'EVR', '5')
    fees = claim(evr_pool, seller)
    world.post(seller, 'claim_fees', {
        'step': 'confirm', 'pool': evr_pool.pool.pk, 'min_a': '0.00000001', 'min_b': '0.01',
    }, expect='no fees to collect')

    # A whole TICKET of fees takes more swaps. Until then there is nothing to send.
    check('Too little to send yet' in world.page(seller, 'claim_fees'), 'part of a TICKET was offered')
    for coin, amount in (('APPLES', '3000'), ('TICKETS', '40')) * 2:
        swap(item_pool, buyer, coin, amount)
    claim(item_pool, buyer)

    # ---------- Taking everything out ----------
    evr_pool.refused(buyer, 'liquidity', 'You have 25 shares', action='remove', shares='26')
    form = evr_pool.quote(buyer, 'liquidity', action='remove', shares='10')
    with patch('Chain.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        world.post(buyer, 'liquidity', form, expect='did not accept')
    form['min_a'] = '5000'
    world.post(buyer, 'liquidity', form, expect='The pool changed since you looked')
    for pool in (evr_pool, item_pool):
        for account in (buyer, seller):
            reserves, out, held = pool.reserves(), pool.out(), pool.shares(account)
            before = snapshot(pool, account)[0]
            form = pool.quote(account, 'liquidity', action='remove', everything='1')
            world.post(account, 'liquidity', form, expect='Took out')
            action = world.confirm('pool_remove')
            paid = [whole(sats(r) * sats(held) // sats(out), units) for r, units in zip(reserves, pool.units)]
            after = snapshot(pool, account)[0]
            fee = action.fee_evr if pool is evr_pool else 0
            check([after[0] - before[0] + fee, after[1] - before[1]] == paid, f'taking out did not pay {paid}')
            check(pool.shares(account) == 0, 'the shares were not given back')
            check(not PoolEntry.objects.filter(pool=pool.pool, user=account.user).exists(), 'an old entry stayed')
        check(pool.reserves() == (0, 0) and pool.out() == 0, f'the pool still holds {pool.reserves()}')
    with using_network_mode(MODE):
        check(all(state.price is None for state in list_pools() if state.pool.pk in (evr_pool.pool.pk, item_pool.pool.pk)),
              'an empty pool has a price')

    # An empty pool can start again.
    world.post(seller, 'liquidity', evr_pool.quote(seller, 'liquidity', action='add', amount_a='10', amount_b='50'),
               expect='Put 10 EVR and 50 APPLES')
    world.confirm('pool_deposit')
    check(evr_pool.shares(seller) == 100 and evr_pool.reserves() == (10, 50), 'the empty pool did not start again')
    for account, url_name in ((seller, 'counting_house'), (buyer, 'swap'), (buyer, 'liquidity'), (seller, 'transactions')):
        world.page(account, url_name)
    world.post(seller, 'liquidity', evr_pool.quote(seller, 'liquidity', action='remove', everything='1'), expect='Took out')
    world.confirm('pool_remove')
    return f'fees collected: {fees[0]} EVR and {fees[1]} APPLES'
