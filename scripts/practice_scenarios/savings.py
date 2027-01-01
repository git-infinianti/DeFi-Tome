"""Savings certificates paid from a real fund, and savings in a lending market."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from e2e_regtest import MODE, check

RATES = {'rate_30': '4.5', 'rate_90': '5.2', 'rate_180': '6.0', 'rate_365': '7.5'}
BURN_COST = Decimal(5)


def buy(world, account, desk, amount, days, expect, min_rate='0'):
    return world.post(account, 'purchase_fixed_bond', {
        'desk': desk.pk, 'amount': amount, 'term_days': days, 'min_rate': min_rate, 'step': 'confirm',
    }, expect=expect)


def fund(world, account, desk, amount):
    world.post(account, 'fund_savings_desk', {'desk': desk.pk, 'amount': amount, 'step': 'confirm'}, expect='You added')


def redeem(world, account, bond, expect):
    return world.post(account, 'redeem_bond', {'step': 'confirm'}, args=[bond.pk], expect=expect)


def open_desk(world, coin):
    from Frontier.house.models import SavingsDesk
    world.post(world.operator, 'open_savings_desk', {'coin': coin, **RATES}, expect='savings are open')
    return SavingsDesk.objects.get(coin=coin)


def refused_by_network():
    from Wallet.rpc import TransactionRejected
    return patch('Practice.actions.submit_signed_transaction', side_effect=TransactionRejected('missingorspent'))


def make_due(bond):
    from django.utils import timezone
    from Frontier.house.models import SavingsBond
    SavingsBond.objects.filter(pk=bond.pk).update(matures_at=timezone.now() - timedelta(minutes=1))


def fixed_rate(world):
    from django.urls import reverse
    from Frontier.house.models import SavingsBond, SavingsDesk
    node, seller, buyer = world.node, world.seller, world.buyer

    response = world.client(seller).post(reverse('open_savings_desk'), {'coin': 'APPLES', **RATES})
    check(response.status_code == 302 and not SavingsDesk.objects.exists(), 'someone who is not staff opened a desk')
    apples = open_desk(world, 'APPLES')
    vault = apples.vault.address

    buy(world, seller, apples, '1000', '30', expect='interest fund is too small')
    page = world.page(seller, 'rates_marketplace')
    check('the interest fund is empty' in page, 'the page does not say that the fund is empty')
    fund(world, world.operator, apples, '10')
    world.confirm('savings_fund')
    check(node.asset(vault, 'APPLES') == 10, 'the gift is not in the vault')

    # 1000 * 4.5% * 30 / 365 = 3.698..., rounded down to 2 decimals.
    quote = world.client(seller).post(reverse('purchase_fixed_bond'), {
        'desk': apples.pk, 'amount': '1000', 'term_days': '30', 'step': 'preview',
    }).content.decode()
    check('3.69 APPLES' in quote and '1,003.69 APPLES' in quote, 'the preview does not show the interest')
    check('name="min_rate" value="4.5"' in quote, 'the preview does not carry the agreed rate')
    world.post(world.operator, 'open_savings_desk', {**RATES, 'desk': apples.pk, 'rate_30': '4.4', 'is_open': 'on'})
    buy(world, seller, apples, '1000', '30', expect='rate has dropped to 4.4%', min_rate='4.5')
    world.post(world.operator, 'open_savings_desk', {**RATES, 'desk': apples.pk, 'is_open': 'on'})
    buy(world, seller, apples, '2', '30', expect='too little')
    buy(world, seller, apples, '1000.001', '30', expect='at most 2 decimal places')

    # A purchase the network refuses leaves no promise behind.
    with refused_by_network():
        buy(world, seller, apples, '1000', '30', expect='just ahead of you')
    failed = SavingsBond.objects.get()
    check(failed.status == 'failed', f'the refused certificate is {failed.status}')

    # Two people within one block, both paid from the same fund.
    evr = node.evr(seller.address)
    buy(world, seller, apples, '1000', '30', expect='on its way')
    first = SavingsBond.objects.first()
    buy(world, buyer, apples, '2000', '90', expect='interest fund is too small')
    buy(world, buyer, apples, '400', '90', expect='on its way')
    second = SavingsBond.objects.first()
    # 400 * 5.2% * 90 / 365 = 5.128..., which fits in the 6.31 that the first one left.
    check((first.interest, second.interest) == (Decimal('3.69'), Decimal('5.12')), 'the interest is wrong')
    world.confirm('savings_buy')
    check(node.confirmations(first.open_action.txid) == 1, 'the first purchase is not in the same block')
    check(node.asset(vault, 'APPLES') == 1410, f'the vault holds {node.asset(vault, "APPLES")}')
    check(node.asset(seller.address, first.certificate_asset) == 1, 'the certificate did not arrive')
    check(node.asset(buyer.address, second.certificate_asset) == 1, 'the second certificate did not arrive')
    spent = evr - node.evr(seller.address)
    check(spent == BURN_COST + first.open_action.fee_evr, f'the first certificate cost {spent} EVR')
    data = world.ipfs.json(node.rpc('getassetdata', first.certificate_asset)['ipfs_hash'])
    terms = data['practice']
    check((terms['payout'], terms['coin'], terms['vault']) == ('1003.69', 'APPLES', vault), f'the terms are {terms}')
    check(terms['maturity'] == first.matures_at.isoformat(), 'the end date in the terms is wrong')
    # 1.19 of the fund is still free, so 1.20 cannot be promised.
    buy(world, seller, apples, '324.45', '30', expect='interest fund is too small')

    page = world.page(seller, 'rates_marketplace')
    check(first.certificate_asset in page and '30 days left' in page, 'the certificate is not on the page')
    check(second.certificate_asset not in page, "someone else's certificate is on the page")
    redeem(world, seller, first, expect='pays out from')

    # The certificate changes hands, and only its new holder is paid.
    world.send_asset(seller, buyer, first.certificate_asset, 1)
    world.mine()
    make_due(first)
    redeem(world, seller, first, expect='not in your wallet')
    page = world.page(buyer, 'rates_marketplace')
    check(first.certificate_asset in page and 'Get 1,003.69 APPLES' in page, 'the new holder cannot be paid')
    before = node.asset(buyer.address, 'APPLES')
    with refused_by_network():
        redeem(world, buyer, first, expect='just ahead of you')
    first.refresh_from_db()
    check((first.status, first.close_action) == ('active', None), 'the refused payout was not taken back')
    redeem(world, buyer, first, expect='on its way')
    redeem(world, buyer, first, expect='already been paid out')
    # The payout leaves the fund before the next block, and what is left can still be promised.
    buy(world, seller, apples, '1000', '30', expect='interest fund is too small')
    buy(world, seller, apples, '300', '30', expect='on its way')
    third = SavingsBond.objects.first()
    world.confirm('savings_buy')
    check(node.asset(buyer.address, 'APPLES') - before == Decimal('1003.69'), 'the payout is not exact')
    check(node.asset(buyer.address, first.certificate_asset) == 0, 'the used certificate was not given up')
    redeem(world, buyer, first, expect='already been paid out')
    left = second.payout + third.payout + Decimal('1.19') - third.interest
    check(node.asset(vault, 'APPLES') == left, f'the vault holds {node.asset(vault, "APPLES")}, not {left}')

    # Closing the desk stops sales, not payouts.
    world.post(world.operator, 'open_savings_desk', {'desk': apples.pk, **RATES})
    buy(world, seller, apples, '100', '30', expect='not on sale')
    for account, bond in ((buyer, second), (seller, third)):
        make_due(bond)
        redeem(world, account, bond, expect='on its way')
    world.confirm('savings_redeem')
    check(node.asset(vault, 'APPLES') == Decimal('1.19') - third.interest, 'what is left of the fund is wrong')
    world.post(world.operator, 'open_savings_desk', {'desk': apples.pk, 'is_open': 'on', **RATES})


def fixed_rate_evr(world):
    from Frontier.house.models import SavingsBond
    node, seller = world.node, world.seller
    desk = open_desk(world, 'EVR')
    vault = desk.vault.address
    buy(world, seller, desk, '100', '365', expect='interest fund is too small')
    fund(world, world.buyer, desk, '7.5')
    before = node.evr(seller.address)
    # Uses the gift before it is in a block, down to its last digit.
    buy(world, seller, desk, '100', '365', expect='on its way')
    bond = SavingsBond.objects.first()
    world.confirm('savings_buy')
    check(node.evr(vault) == Decimal('107.5'), f'the vault holds {node.evr(vault)} EVR')
    check(before - node.evr(seller.address) == 100 + BURN_COST + bond.open_action.fee_evr, 'the buyer paid wrongly')
    make_due(bond)
    before = node.evr(seller.address)
    redeem(world, seller, bond, expect='on its way')
    action = world.confirm('savings_redeem')
    check(node.evr(seller.address) - before == Decimal('107.5') - action.fee_evr, 'the EVR payout is not exact')
    check(node.evr(vault) == 0, 'the vault should be empty')


def race(world):
    """Two people are promised the same interest at the same moment: only one gets it."""
    from Practice.chain import AtomicTransaction, PracticeError
    from Tome.rpc_client import using_network_mode
    from Frontier.house.models import SavingsBond, SavingsDesk
    from Frontier.house.savings import buy_bond
    desk = SavingsDesk.objects.get(coin='APPLES')
    funds = world.node.asset(desk.vault.address, 'APPLES')
    fund(world, world.operator, desk, str(Decimal('3.69') - funds))
    world.confirm('savings_fund')
    build = AtomicTransaction.build

    def overtaken(transaction):
        """Someone else buys after this transaction was signed, but before it is sent."""
        signed = build(transaction)
        with patch.object(AtomicTransaction, 'build', build):
            buy_bond(world.buyer.user, desk, '1000', '30')
        return signed

    count = SavingsBond.objects.count()
    with using_network_mode(MODE), patch.object(AtomicTransaction, 'build', overtaken):
        try:
            buy_bond(world.seller.user, desk, '1000', '30')
        except PracticeError as exc:
            check('just ahead of you' in str(exc), f'unexpected refusal: {exc}')
        else:
            check(False, 'the same interest was promised twice')
    check(SavingsBond.objects.count() == count + 1, 'the refused purchase left a record')
    world.confirm('savings_buy')
    check(world.node.asset(desk.vault.address, 'APPLES') == Decimal('1003.69'), 'the vault balance is wrong')


def changing_rate(world):
    from Frontier.house.lending import SETTINGS
    from Frontier.house.models import LendingMarket
    node, seller = world.node, world.seller
    market = LendingMarket.objects.filter(coin='TICKETS').first()
    if market is None:
        defaults = {setting.name: LendingMarket._meta.get_field(setting.name).default for setting in SETTINGS}
        world.post(world.operator, 'open_lending_market', {'coin': 'TICKETS', 'step': 'confirm', **defaults})
        market = LendingMarket.objects.get(coin='TICKETS')
        world.confirm('lending_open')
    page = world.page(seller, 'rates_marketplace')
    check('what borrowers pay' in page, 'the page does not say why the rate moves')
    from django.urls import reverse
    quote = world.client(seller).post(reverse('open_variable_savings'), {
        'market': market.pk, 'amount': '25', 'step': 'preview',
    }).content.decode()
    limit = quote.partition('name="min_receipts" value="')[2].partition('"')[0]
    before, vault = node.asset(seller.address, 'TICKETS'), node.asset(market.vault.address, 'TICKETS')
    form = {'market': market.pk, 'amount': '25', 'step': 'confirm'}
    world.post(seller, 'open_variable_savings', {**form, 'min_receipts': '1000'}, expect='fewer receipt coins')
    world.post(seller, 'open_variable_savings', {**form, 'min_receipts': limit}, expect='on its way')
    world.confirm('lend')
    check(node.asset(seller.address, 'TICKETS') == before - 25, 'the savings did not leave the wallet')
    check(node.asset(market.vault.address, 'TICKETS') == vault + 25, 'the savings are not in the market')
    check('at a changing rate' in world.page(seller, 'rates_marketplace'), 'the savings are not on the page')
    args = [market.pk]
    world.post(seller, 'withdraw_variable_savings', {'amount': '5', 'step': 'confirm'}, args=args, expect='on its way back')
    world.confirm('lend_withdraw')
    check(node.asset(seller.address, 'TICKETS') == before - 20, 'the partial withdrawal is wrong')
    world.post(seller, 'withdraw_variable_savings', {'everything': '1', 'step': 'confirm'}, args=args, expect='on its way back')
    world.confirm('lend_withdraw')
    check(node.asset(seller.address, 'TICKETS') >= before, 'not everything came back')


def run(world):
    world.set_up_practice()
    fixed_rate(world)
    fixed_rate_evr(world)
    race(world)
    changing_rate(world)
    return 'certificates in APPLES and EVR, and savings in the TICKETS lending market'
