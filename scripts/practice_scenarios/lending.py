"""Lending from the first deposit to the last withdrawal, with a clock and prices we control."""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from e2e_regtest import BURN_ADDRESS, check

# Nobody can make more of this one, so it can be locked up.
FIXED = 'QUINCES'


class Clock:
    """Time for interest. It only moves when told to, so interest is exact."""

    def __init__(self):
        from django.utils import timezone
        self.time = timezone.now().replace(microsecond=0)

    def now(self):
        return self.time


def run(world):
    prices, clock = {'EVR': Decimal(1), 'APPLES': Decimal(2), 'TICKETS': Decimal(10), FIXED: Decimal(2)}, Clock()
    with (
        patch('Frontier.house.lending._price', side_effect=lambda coin, market=None: prices[coin]),
        patch('Frontier.house.lending._price_range', side_effect=lambda coin, market=None: (prices[coin], prices[coin])),
        patch('Frontier.house.lending.timezone', SimpleNamespace(now=clock.now)),
    ):
        market = _open(world, 'APPLES')
        _lend(world, market)
        loan = _borrow(world, market, clock)
        _pay_back(world, market, loan, clock)
        _pay_off_unsafe(world, market, prices)
        _take_out_everything(world, market)
        _lend_evr(world, prices)
    return 'every balance matched to the last digit'


def refused():
    """The network turns the next transactions down."""
    from Wallet.rpc import TransactionRejected
    return patch('Practice.actions.submit_signed_transaction', side_effect=TransactionRejected('test refusal'))


def _open(world, coin):
    from Frontier.house.models import LendingMarket
    issuer = world.set_up_practice()
    form = {'coin': coin, 'step': 'confirm', **{
        name: LendingMarket._meta.get_field(name).default for name in (
            'base_rate', 'optimal_use', 'slope_low', 'slope_high',
            'borrow_limit', 'liquidation_limit', 'liquidation_bonus',
        )
    }}
    world.post(world.buyer, 'open_lending_market', form)
    check(not LendingMarket.objects.filter(coin=coin).exists(), 'someone who is not staff opened a market')
    with refused():
        world.post(world.operator, 'open_lending_market', form, expect='did not accept')
    check(not LendingMarket.objects.filter(coin=coin).exists(), 'a refused market was kept')
    world.post(world.operator, 'open_lending_market', form, expect='The lending pot is being made')
    check('Ready after the next block' in world.page(world.buyer, 'lending_home'), 'a new market looks ready')
    world.confirm('lending_open')
    market = LendingMarket.objects.get(coin=coin)
    check(market.receipt_asset.startswith(f'{issuer.root_name}/LEND_'), f'odd name {market.receipt_asset}')
    check(world.node.asset(market.vault.address, market.receipt_asset) == 1_000_000_000, 'the receipts are not in the vault')
    data = world.node.rpc('getassetdata', market.receipt_asset)
    terms = world.ipfs.json(data['ipfs_hash'])['practice']
    expected = {'coin': coin, 'vault': market.vault.address, 'borrow_limit_percent': '60'}
    check(expected.items() <= terms.items(), f'wrong terms {terms}')
    world.post(world.operator, 'open_lending_market', form, expect='can already be lent')
    return market


def _deposit(world, account, market, amount, receipts):
    form = {'market': market.pk, 'amount': amount}
    world.post(account, 'deposit_funds', {**form, 'step': 'preview'})
    world.post(account, 'deposit_funds', {**form, 'step': 'confirm', 'min_receipts': receipts}, expect='Lent ')


def _lend(world, market):
    node, seller, buyer = world.node, world.seller, world.buyer
    world.post(seller, 'deposit_funds', {'market': market.pk, 'amount': '0.5', 'step': 'preview'}, expect='at least 1')
    world.post(seller, 'deposit_funds', {'market': market.pk, 'amount': '1.005', 'step': 'preview'}, expect='2 decimal')
    apples = node.asset(seller.address, 'APPLES')
    # Two people in one block.
    _deposit(world, seller, market, '1000', '1000')
    _deposit(world, buyer, market, '500', '500')
    world.confirm('lend')
    check(node.asset(seller.address, 'APPLES') == apples - 1000, 'the seller did not pay')
    check(node.asset(market.vault.address, 'APPLES') == 1500, 'the coins are not in the pot')
    check(node.asset(seller.address, market.receipt_asset) == 1000, 'the seller has no receipts')
    check(node.asset(buyer.address, market.receipt_asset) == 500, 'the buyer has no receipts')
    world.post(seller, 'deposit_funds', {
        'market': market.pk, 'amount': '10', 'step': 'confirm', 'min_receipts': '10.00000001',
    }, expect='fewer receipt coins')


def _borrow(world, market, clock):
    from Frontier.house.models import Loan
    node, buyer = world.node, world.buyer
    form = {'market': market.pk, 'amount': '600', 'collateral_coin': 'EVR', 'collateral_amount': '2000'}
    world.post(buyer, 'borrow_funds', {**form, 'collateral_amount': '1999', 'step': 'preview'}, expect='at most 599.7 APPLES')
    world.post(buyer, 'borrow_funds', {**form, 'collateral_coin': 'APPLES', 'step': 'preview'}, expect='a different coin')
    # Two fifths lent out: 2% + half of 4%.
    page = world.client(buyer).post('/arcade/frontier/counting-house/lending/borrow/', {**form, 'step': 'preview'}).content.decode()
    check('name="max_rate" value="4.00"' in page, 'the rate is not on the page')
    world.post(buyer, 'borrow_funds', {**form, 'step': 'confirm', 'max_rate': '3.99'}, expect='more than you agreed to')

    evr, apples = node.evr(buyer.address), node.asset(buyer.address, 'APPLES')
    with refused():
        world.post(buyer, 'borrow_funds', {**form, 'step': 'confirm', 'max_rate': '4'}, expect='did not accept')
    check(Loan.objects.get(market=market).status == 'failed', 'a refused loan counts')
    check(node.evr(buyer.address) == evr, 'a refused loan cost something')

    world.post(buyer, 'borrow_funds', {**form, 'step': 'confirm', 'max_rate': '4'}, expect='Borrowed 600 APPLES')
    loan = Loan.objects.get(market=market, status='active')
    world.post(buyer, 'repay_loan', {'loan': loan.pk, 'everything': '1'}, expect='next block')
    action = world.confirm('borrow')
    check(node.asset(buyer.address, 'APPLES') == apples + 600, 'the loan did not arrive')
    check(node.evr(buyer.address) == evr - 2005 - action.fee_evr, 'the borrower paid something else')
    check(node.evr(loan.escrow.address) == 2000, 'the collateral is not locked up')
    check(node.asset(buyer.address, loan.ticket_asset) == 1, 'the borrower has no ticket')
    terms = world.ipfs.json(node.rpc('getassetdata', loan.ticket_asset)['ipfs_hash'])['practice']
    expected = {
        'loan_coin': 'APPLES', 'principal': '600', 'yearly_rate_percent': '4.00', 'collateral_coin': 'EVR',
        'collateral_amount': '2000', 'collateral_address': loan.escrow.address,
        'market_vault': market.vault.address, 'started_at': clock.now().isoformat(),
    }
    check(expected.items() <= terms.items(), f'wrong terms on the ticket: {terms}')
    return loan


def _pay_back(world, market, loan, clock):
    node, seller, buyer, vault = world.node, world.seller, world.buyer, market.vault.address
    # A year at 4% on 600 makes 24, so 1500 receipts are now worth 1524.
    clock.time += timedelta(days=365)
    page = world.page(seller, 'manage_positions')
    check('<dd>1,016</dd>' in page and '<dd>1.016</dd>' in page, 'the interest did not reach the savers')
    world.post(seller, 'withdraw_deposit', {'market': market.pk, 'everything': '1'}, expect='Only 900 APPLES')
    apples = node.asset(seller.address, 'APPLES')
    world.post(seller, 'withdraw_deposit', {'market': market.pk, 'amount': '508'}, expect='Took out 508 APPLES')
    world.confirm('lend_withdraw')
    check(node.asset(seller.address, market.receipt_asset) == 500, 'the wrong receipts were taken')
    check(node.asset(seller.address, 'APPLES') == apples + 508, 'the coins did not come out')

    check('624' in world.page(buyer, 'manage_positions'), 'the debt is not on the page')
    before = (loan.principal, loan.unpaid_interest, loan.interest_from)
    with refused():
        world.post(buyer, 'repay_loan', {'loan': loan.pk, 'amount': '100'}, expect='did not accept')
        world.post(buyer, 'repay_loan', {'loan': loan.pk, 'everything': '1'}, expect='did not accept')
    loan.refresh_from_db()
    check((loan.principal, loan.unpaid_interest, loan.interest_from) == before, 'a refused repayment counts')
    check((loan.status, loan.close_action, loan.payments.count()) == ('active', None, 0), 'a refused repayment closed the loan')

    # Interest first: 24 of the first 10 + 90. Three repayments in one block.
    for amount, principal, interest in (('10', 600, 14), ('90', 524, 0), ('24', 500, 0)):
        world.post(buyer, 'repay_loan', {'loan': loan.pk, 'amount': amount}, expect=f'Paid back {amount} APPLES')
        loan.refresh_from_db()
        check((loan.principal, loan.unpaid_interest) == (principal, interest), f'wrong debt after {amount}')
    world.confirm('repay')
    check(node.asset(vault, 'APPLES') == 900 - 508 + 124, 'the repayments are not in the pot')
    check(node.asset(buyer.address, loan.ticket_asset) == 1, 'the ticket was lost')
    check(node.evr(loan.escrow.address) == 2000, 'the collateral moved')

    # The ticket changes hands, and the right to pay back goes along.
    world.send_asset(buyer, seller, loan.ticket_asset, 1)
    world.mine()
    clock.time += timedelta(days=365) / 2
    world.post(buyer, 'repay_loan', {'loan': loan.pk, 'everything': '1'}, expect='does not have this loan ticket')
    check(loan.ticket_asset not in world.page(buyer, 'manage_positions'), 'the old holder still sees the loan')
    check(loan.ticket_asset in world.page(seller, 'manage_positions'), 'the new holder does not see the loan')
    evr, apples = node.evr(seller.address), node.asset(seller.address, 'APPLES')
    world.post(seller, 'repay_loan', {'loan': loan.pk, 'everything': '1'}, expect='got 2,000 EVR back')
    action = world.confirm('repay')
    check(node.asset(seller.address, 'APPLES') == apples - 510, 'the wrong amount was paid')
    check(node.evr(seller.address) == evr + 2000 - action.fee_evr, 'the collateral did not go to the ticket holder')
    check(node.asset(vault, 'APPLES') == 1026, 'the pot is wrong')
    burn = BURN_ADDRESS
    check(node.asset(burn, loan.ticket_asset) == 1, 'the ticket still exists')
    world.post(seller, 'repay_loan', {'loan': loan.pk, 'everything': '1'}, expect='already ended')
    check('Paid back' in world.page(buyer, 'manage_positions'), 'the borrower does not see how it ended')


def _pay_off_unsafe(world, market, prices):
    from Frontier.house.models import Loan
    node, seller, buyer, other = world.node, world.seller, world.buyer, world.other
    world.post(seller, 'borrow_funds', {
        'market': market.pk, 'amount': '300', 'collateral_coin': 'TICKETS', 'collateral_amount': '100',
        'step': 'confirm', 'max_rate': '3.47',
    }, expect='Borrowed 300 APPLES')
    world.confirm('borrow')
    loan = Loan.objects.get(market=market, status='active')
    check(loan.rate == Decimal('3.47'), f'the rate is {loan.rate}')
    world.send_asset(seller, other, loan.ticket_asset, 1)
    world.mine()
    preview, args = {'step': 'preview'}, [loan.pk]
    world.post(buyer, 'liquidate_loan', preview, args=args, expect='safe again')

    # 100 tickets are now worth 700 EVR. 600 EVR of debt plus 10% buys 94 whole ones.
    prices['TICKETS'] = Decimal(7)
    check('0.88' in world.page(buyer, 'lending_home'), 'the unsafe loan is not listed')
    page = world.client(buyer).post(f'/arcade/frontier/counting-house/lending/liquidate/{loan.pk}/', preview).content.decode()
    check('name="min_receive" value="94"' in page, 'the reward is not on the page')
    confirm = {'step': 'confirm', 'min_receive': '94'}
    world.post(buyer, 'liquidate_loan', {**confirm, 'min_receive': '95'}, args=args, expect='less than you agreed')
    with refused():
        world.post(buyer, 'liquidate_loan', confirm, args=args, expect='did not accept')
    loan.refresh_from_db()
    check((loan.status, loan.close_action) == ('active', None), 'a refused sale closed the loan')

    apples, tickets = node.asset(buyer.address, 'APPLES'), node.asset(buyer.address, 'TICKETS')
    world.post(buyer, 'liquidate_loan', confirm, args=args, expect='for 94 TICKETS')
    world.confirm('liquidate')
    check(node.asset(buyer.address, 'APPLES') == apples - 300, 'the debt was not paid')
    check(node.asset(buyer.address, 'TICKETS') == tickets + 94, 'the reward did not arrive')
    check(node.asset(other.address, 'TICKETS') == 6, 'the rest did not go to the ticket holder')
    check(node.asset(market.vault.address, 'APPLES') == 1026, 'the pot was not made whole')
    world.post(buyer, 'liquidate_loan', confirm, args=args, expect='already ended')
    check('paid off by someone else' in world.page(seller, 'manage_positions'), 'the borrower is not told')
    prices['TICKETS'] = Decimal(10)


def _take_out_everything(world, market):
    """Two people leave in one block, with the interest shared equally."""
    node = world.node
    for account in (world.seller, world.buyer):
        world.post(account, 'withdraw_deposit', {'market': market.pk, 'amount': '513.01'}, expect='at most 513 APPLES')
        apples = node.asset(account.address, 'APPLES')
        world.post(account, 'withdraw_deposit', {'market': market.pk, 'everything': '1'}, expect='Took out 513 APPLES')
        account.expected = apples + 513
    world.confirm('lend_withdraw')
    for account in (world.seller, world.buyer):
        check(node.asset(account.address, 'APPLES') == account.expected, 'the coins did not come out')
        check(node.asset(account.address, market.receipt_asset) == 0, 'receipts are left')
    check(node.asset(market.vault.address, 'APPLES') == 0, 'the pot is not empty')
    check(node.asset(market.vault.address, market.receipt_asset) == 1_000_000_000, 'receipts are missing')


def _lend_evr(world, prices):
    """The network's own coin is stored differently from assets, so it gets its own loan."""
    from Frontier.house.models import Loan
    from Wallet.models import AssetCreationRequest
    node, seller, buyer = world.node, world.seller, world.buyer
    market = _open(world, 'EVR')
    _deposit(world, seller, market, '100', '100')
    world.confirm('lend')
    world.issue(AssetCreationRequest.KIND_MAIN, FIXED, quantity='100', units=2, reissuable=False)
    world.send_asset(world.operator, buyer, FIXED, Decimal(50))
    world.mine()
    form = {'market': market.pk, 'amount': '30', 'collateral_amount': '25.01', 'step': 'confirm', 'max_rate': '3.5'}
    world.post(buyer, 'borrow_funds', {**form, 'collateral_coin': 'APPLES'}, expect='can make more of it')
    world.post(buyer, 'borrow_funds', {**form, 'collateral_coin': FIXED}, expect='Borrowed 30 EVR')
    world.confirm('borrow')
    loan = Loan.objects.get(market=market, status='active')
    check(node.asset(loan.escrow.address, FIXED) == Decimal('25.01'), 'the collateral is not locked up')
    world.post(buyer, 'repay_loan', {'loan': loan.pk, 'amount': '10.5'}, expect='Paid back 10.5 EVR')
    world.post(buyer, 'repay_loan', {'loan': loan.pk, 'everything': '1'}, expect=f'got 25.01 {FIXED} back')
    world.confirm('repay')
    check(node.evr(market.vault.address) == 100, 'the pot is wrong')

    # The locked coins fall below the debt. 25.01 QUINCES at 1 EVR, without the 10% reward, cover 22.73636364 EVR.
    world.post(buyer, 'borrow_funds', {**form, 'collateral_coin': FIXED}, expect='Borrowed 30 EVR')
    world.confirm('borrow')
    loan = Loan.objects.get(market=market, status='active')
    prices[FIXED] = Decimal(1)
    page = world.client(seller).post(f'/arcade/frontier/counting-house/lending/liquidate/{loan.pk}/', {'step': 'preview'}).content.decode()
    check('Lost to the lenders' in page and '7.26363636' in page, 'the shortfall is not shown')
    evr, held = node.evr(seller.address), node.asset(seller.address, FIXED)
    world.post(seller, 'liquidate_loan', {'step': 'confirm', 'min_receive': '25.01'}, args=[loan.pk], expect='all that was locked up')
    action = world.confirm('liquidate')
    check(node.evr(seller.address) == evr - Decimal('22.73636364') - action.fee_evr, 'the buyer paid the wrong amount')
    check(node.asset(seller.address, FIXED) == held + Decimal('25.01'), 'the buyer did not get all that was locked up')
    check(node.evr(market.vault.address) == Decimal('92.73636364'), 'the pot is wrong')
    loan.refresh_from_db()
    check((loan.status, loan.shortfall) == ('liquidated', Decimal('7.26363636')), f'the shortfall is {loan.shortfall}')
    prices[FIXED] = Decimal(2)

    # The pot no longer counts the lost part, so the lender takes out what is there.
    evr = node.evr(seller.address)
    world.post(seller, 'withdraw_deposit', {'market': market.pk, 'everything': '1'}, expect='Took out 92.73636364 EVR')
    action = world.confirm('lend_withdraw')
    check(node.evr(seller.address) == evr + Decimal('92.73636364') - action.fee_evr, 'the coins did not come out')
