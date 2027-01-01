"""One coin through every feature, with prices that people really reported.

On Evrmore 2.0 the coin has a toll: whoever sends it pays its creator in EVR. Every
transaction of the practice area then has to pay the exact toll, or the network refuses it.
The network only counts what an output holds beyond what its address already put in.
"""
import re
from decimal import Decimal

from e2e_regtest import check

from .pools import PoolCheck
from .savings import buy, fund, make_due, open_desk, redeem

COIN = 'TOLLED'
TOLL = Decimal('0.5')
START = 10_000


def _issue(world):
    """An ordinary coin on 1.1, one with a toll on 2.0, handed to three people."""
    node, operator = world.node, world.operator
    if world.has_tolls:
        node.rpc('importprivkey', operator.wif, '', True)
        node.rpc(
            'issue', COIN, START * 3, operator.address, operator.address, 2, False, False, '', '',
            float(TOLL), world.other.address, False, False, False,
        )
        world.mine()
        data = node.rpc('getassetdata', COIN)
        check(Decimal(str(data['toll_amount'])) == TOLL, f'the coin has no toll: {data}')
        for account in (world.seller, world.buyer):
            node.rpc('transferfromaddress', COIN, operator.address, START, account.address, '', 0, operator.address, operator.address)
            world.mine()
    else:
        from Wallet.models import AssetCreationRequest
        world.issue(AssetCreationRequest.KIND_MAIN, COIN, quantity=str(START * 3), units=2, reissuable=False)
        for account in (world.seller, world.buyer):
            world.send_asset(operator, account, COIN, Decimal(START))
            world.mine()


def run(world):
    from Frontier.house.models import LendingMarket, Loan, PriceSource, SavingsBond, TokenPool

    node, operator, seller, buyer = world.node, world.operator, world.seller, world.buyer
    world.set_up_practice()
    _issue(world)
    tolls = []

    def expect_toll(kind, moved, before):
        """Mine the newest action and compare what the coin's creator received."""
        action = world.confirm(kind)
        moved = moved() if callable(moved) else moved
        due = max(Decimal(moved) * TOLL, Decimal('0.00005')) if world.has_tolls and moved else 0
        paid = node.evr(world.other.address) - before
        check(paid == due, f'{kind} paid a toll of {paid} EVR, not {due}')
        tolls.append(paid)
        return action

    def creator():
        return node.evr(world.other.address)

    # ---------- A pool ----------
    world.post(seller, 'open_pool', {'first': COIN, 'second': 'EVR', 'fee': '1', 'step': 'confirm'}, expect='is being opened')
    world.confirm('pool_open')
    pool = PoolCheck(world, TokenPool.objects.select_related('vault').get(coin_b=COIN), (8, 2))
    before = creator()
    form = pool.quote(seller, 'liquidity', action='add', amount_a='1000', amount_b='500')
    world.post(seller, 'liquidity', form, expect='Put ')
    expect_toll('pool_deposit', 500, before)
    for coin, amount in (('EVR', '100'), (COIN, '20')):
        before, held = creator(), node.asset(buyer.address, COIN)
        world.post(buyer, 'swap', pool.quote(buyer, 'swap', coin=coin, amount=amount), expect='Swapped')
        world.mine()
        moved = abs(node.asset(buyer.address, COIN) - held)
        paid = creator() - before
        # Coins going in are fewer than the pool spends and gets back, so they are free.
        due = moved * TOLL if world.has_tolls and coin == 'EVR' else 0
        check(paid == due, f'swapping {moved} {COIN} paid a toll of {paid} EVR')

    # ---------- A reported price ----------
    source = PriceSource.objects.filter(reporter=operator.user).first()
    if source is None:
        world.post(operator, 'manage_oracle', {'action': 'register', 'name': 'Together'}, expect='Registered')
        world.confirm('price_source')
    elif not source.is_active:
        world.post(operator, 'manage_oracle', {'action': 'turn_on', 'source': source.pk}, expect='count again')
    world.post(operator, 'open_lending_market', {'coin': COIN, 'step': 'confirm', **{
        name: LendingMarket._meta.get_field(name).default for name in (
            'base_rate', 'optimal_use', 'slope_low', 'slope_high',
            'borrow_limit', 'liquidation_limit', 'liquidation_bonus',
        )
    }}, expect='The lending pot is being made')
    world.confirm('lending_open')
    market = LendingMarket.objects.get(coin=COIN)

    # ---------- A loan at that price ----------
    before = creator()
    world.post(seller, 'deposit_funds', {
        'market': market.pk, 'amount': '1000', 'step': 'confirm', 'min_receipts': '1000',
    }, expect='Lent ')
    expect_toll('lend', 1000, before)
    form = {'market': market.pk, 'amount': '300', 'collateral_coin': 'EVR', 'collateral_amount': '1000'}
    world.post(buyer, 'borrow_funds', {**form, 'step': 'preview'}, expect='Nobody has reported a price')
    world.post(operator, 'submit_price', {'coin': COIN, 'price': '2'}, expect='Reported')
    world.confirm('price_report')
    # 1000 EVR may back 600 EVR of debt, which is 300 coins at 2 EVR each.
    world.post(buyer, 'borrow_funds', {**form, 'amount': '300.01', 'step': 'preview'}, expect='at most 300 ')
    before = creator()
    world.post(buyer, 'borrow_funds', {**form, 'step': 'confirm', 'max_rate': '100'}, expect='Borrowed 300 ')
    expect_toll('borrow', 300, before)
    loan = Loan.objects.get(market=market, status='active')

    # The price goes up, so the loan is unsafe and someone else pays it off.
    world.post(operator, 'submit_price', {'coin': COIN, 'price': '2.6'}, expect='Reported')
    world.confirm('price_report')
    page = world.client(seller).post(f'/arcade/frontier/counting-house/lending/liquidate/{loan.pk}/', {'step': 'preview'}).content.decode()
    receive = re.search(r'name="min_receive" value="([\d.]+)"', page)
    check(receive, 'the unsafe loan is not for sale')
    before, held, evr = creator(), node.asset(seller.address, COIN), node.evr(seller.address)
    # A little interest is added every second.
    limit = Decimal(receive[1])
    world.post(seller, 'liquidate_loan', {'step': 'confirm', 'min_receive': f'{limit}'}, args=[loan.pk], expect='Paid off')
    action = expect_toll('liquidate', lambda: held - node.asset(seller.address, COIN), before)
    gained = node.evr(seller.address) - evr + action.fee_evr + tolls[-1]
    check(gained >= limit > 850, f'the reward was {gained} EVR')
    check(node.evr(loan.escrow.address) == 0, 'the collateral did not all leave')

    # ---------- A savings certificate ----------
    desk = open_desk(world, COIN)
    before = creator()
    fund(world, operator, desk, '100')
    expect_toll('savings_fund', 100, before)
    before = creator()
    buy(world, seller, desk, '1000', '365', expect='on its way')
    expect_toll('savings_buy', 1000 - 100, before)
    bond = SavingsBond.objects.get(desk=desk)
    make_due(bond)
    before = creator()
    redeem(world, seller, bond, expect='on its way')
    expect_toll('savings_redeem', 1075, before)

    # ---------- And out of the pool again ----------
    before, held = creator(), node.asset(seller.address, COIN)
    world.post(seller, 'liquidity', pool.quote(seller, 'liquidity', action='remove', shares='100'), expect='Took out')
    world.mine()
    check(pool.reserves() == (0, 0) and pool.out() == 0, 'the pool did not pay out everything')
    moved = node.asset(seller.address, COIN) - held
    check(creator() - before == (moved * TOLL if world.has_tolls else 0), 'leaving the pool paid the wrong toll')
    return f'tolls paid: {sum(tolls)} EVR' if world.has_tolls else 'no tolls on this version'

