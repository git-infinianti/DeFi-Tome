"""Quib Exchange: a company around an ordinary coin, from its first trade to its last earnings day, against a real node.

Who paid what is read from the transactions. Time only jumps where the scenario says so. Two things are not played: a quib grows up
in the database (see frontier.py), and the prices behind the loan are set here, because reports of prices take days.
"""
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from e2e_regtest import check

from .frontier import grow
from .quibloom import Play, refused, values

# A coin of its own, because it changes hands here.
COIN = 'PEARS'
TERMS = {'fee': '1', 'workers': '40', 'lunch': '10', 'days': '7'}
SATS = 10 ** 8
# Asked for each time, and not only once in a while.
PASSWORD = {'confirm_password': 'e2e-only'}


class Floor:
    def __init__(self, world):
        self.world, self.node = world, world.node

    def order(self, account, side, price, quantity):
        """Through the ordinary market page."""
        from Listings.models import LimitOrder, TradingPair
        pair = TradingPair.objects.get(base_token=COIN, quote_token='EVR')
        answer = self.world.client(account).post('/listings/dex/limit-order/', {'pair_id': pair.pk, 'side': side, 'price': price, 'quantity': quantity})
        order = LimitOrder.objects.filter(user=account.user).order_by('-pk').first()
        check(answer.status_code == 302 and order and order.price == Decimal(price), 'no order was placed')
        self.world.mine()
        return order

    def held(self, account, coin='EVR'):
        return self.node.evr(account.address) if coin == 'EVR' else self.node.asset(account.address, coin)

    def fee(self, txid):
        """What a transaction cost, from the node."""
        found = self.node.rpc('getrawtransaction', txid, True)
        paid = sum(self.node.rpc('getrawtransaction', one['txid'], True)['vout'][one['vout']]['value'] for one in found['vin'])
        return paid - sum(one['value'] for one in found['vout'])

    def job(self):
        from django.core.management import call_command
        said = StringIO()
        call_command('refresh_exchange', stdout=said)
        check(' 0 problems' in said.getvalue(), said.getvalue())
        self.world.mine()

    def look(self, company):
        """The site looks who has the coin, at a moment that nobody knew."""
        from django.utils import timezone
        from Exchange.models import Term
        Term.objects.filter(company=company, ended_at=None).update(next_look_at=timezone.now())
        self.job()

    def earnings_day(self, company):
        from django.utils import timezone
        from Exchange.models import Term
        Term.objects.filter(company=company, ended_at=None).update(ends_at=timezone.now())
        self.job()
        self.job()
        company.refresh_from_db()
        return company.company_terms.exclude(ended_at=None).first()

    def vault(self, company, coin='EVR'):
        return self.node.evr(company.vault.address) if coin == 'EVR' else self.node.asset(company.vault.address, coin)


def founding(floor):
    from Exchange.models import Company
    world = floor.world
    form = {'coin': COIN, 'title': 'Pear Orchard', 'about': 'Food for pets.', 'trade': 'berry', **TERMS}
    world.post(world.buyer, 'exchange_found', form, expect='Only the creator')
    check(COIN in world.page(world.operator, 'exchange_found'), 'the creator is not offered the coin')
    world.post(world.operator, 'exchange_found', form, expect='is open')
    return Company.objects.select_related('vault').get()


def trading(floor, company):
    """One trade from the market page and one from the game take the same order."""
    from Listings.models import MarketFillSettlement, OrderExecution, TradingPair
    world = floor.world
    pair = TradingPair.objects.get(base_token=COIN, quote_token='EVR')
    floor.order(world.operator, 'sell', '2', '300')
    before = floor.held(world.operator), floor.held(world.seller)
    client = world.client(world.seller)
    client.post('/listings/dex/market-order/', {'pair_id': pair.pk, 'side': 'buy', 'quantity': '100'})
    world.mine()
    world.post(world.seller, 'exchange_trade', {'side': 'buy', 'quantity': '200'}, (company.pk,), expect='You bought 200')
    world.mine()
    fills = list(MarketFillSettlement.objects.filter(trading_pair=pair).order_by('pk'))
    check([one.quantity for one in fills] == [100, 200] and fills[0].seller_order_id == fills[1].seller_order_id, 'the game and the market did not take the same order')
    network = sum(floor.fee(one.txid) for one in fills)
    check(floor.held(world.operator) - before[0] == 600, 'the seller did not get the full price')
    check(before[1] - floor.held(world.seller) == 606 + network, 'the buyer did not pay the price, 1% and the network fee')
    check(floor.vault(company) == 6, f'the company has {floor.vault(company)}')

    # Somebody who sells into an order pays out of what they get.
    floor.order(world.seller, 'buy', '1.5', '20')
    before = floor.held(world.buyer), floor.held(world.seller)
    world.post(world.buyer, 'exchange_trade', {'side': 'sell', 'quantity': '20'}, (company.pk,), expect='You sold 20')
    world.mine()
    fill = MarketFillSettlement.objects.filter(trading_pair=pair).order_by('pk').last()
    check(floor.held(world.buyer) - before[0] == Decimal('29.7'), 'the seller did not pay the 1%')
    check(before[1] - floor.held(world.seller) == 30 + floor.fee(fill.txid), 'the buyer paid the fee of somebody else')
    check(OrderExecution.objects.filter(trading_pair=pair).count() == 3, 'a trade is missing in the history of the market')
    return pair


def workers_and_dividends(floor, company, play):
    from Exchange.models import Effort, Job, Payout
    from django.db.models import F
    world = floor.world
    ann = world.make_user('ann-of-exchange')
    quib = grow(play, ann)
    world.send_asset(world.operator, ann, COIN, Decimal(50))
    world.send_evr(world.operator, ann, Decimal(5))
    world.mine()
    refused('grown quib that is in your wallet', _start, world.buyer.user, company, quib.pk)
    world.post(ann, 'exchange_job', {'quib': quib.pk, 'kind': 'work'}, (company.pk,), expect='works for')
    job = Job.objects.get(quib=quib)
    world.post(ann, 'exchange_lunch', {'price': '10'}, (job.pk,), expect='had lunch')
    world.confirm('exchange_lunch')
    check(floor.vault(company, COIN) == 10, 'lunch did not arrive')
    Job.objects.filter(pk=job.pk).update(counted_at=F('counted_at') - timedelta(hours=5))
    company.company_terms.update(started_at=F('started_at') - timedelta(hours=6))
    floor.look(company)
    check(Effort.objects.get(job=job).points > 0, 'the work was not counted')

    # What lies in the fund of the pet game and in the vault of the company belongs to no shareholder.
    held = {address: amount for address, amount in floor.node.rpc('listaddressesbyasset', COIN).items() if address not in (company.vault.address, play.pot)}
    check(floor.node.asset(play.pot, COIN) == 300, 'the fund of the pet game is not there')
    before = {address: floor.node.evr(address) for address in held}
    vault = floor.vault(company)
    term = floor.earnings_day(company)
    payouts = Payout.objects.filter(term=term, coin='EVR')
    check(not Payout.objects.filter(action=None).exists() and payouts.exists(), 'somebody was not paid')
    got = {address: floor.node.evr(address) - amount for address, amount in before.items()}
    for address, amount in got.items():
        owed = sum(payouts.filter(address=address).values_list('sats', flat=True))
        check(int(amount * SATS) == owed, f'{address} got {amount} and was owed {owed}')
    dividends = {one.address: one.sats for one in payouts.filter(kind='holder')}
    everything = sum(held.values())
    shared = sum(dividends.values())
    for address, amount in held.items():
        # Every part is rounded down, so what was shared can be a satoshi short for each of them.
        check(abs(dividends[address] - shared * amount / everything) <= len(held), f'the part of {address} is wrong: {dividends[address]}, not {shared * amount / everything}')
    wages = sum(payouts.filter(kind='worker').values_list('sats', flat=True))
    check(abs(wages - (wages + shared) * 40 // 100) <= 1, f'the quibs got {wages} of {wages + shared}')
    check(0 <= floor.vault(company) < Decimal('0.1'), f'{floor.vault(company)} stayed in the vault of {vault}')
    # The quib leaves the wallet, so its job is over.
    world.send_asset(ann, world.buyer, quib.asset, Decimal(1))
    world.mine()
    floor.look(company)
    check(Job.objects.get(pk=job.pk).ended_at, 'a quib that left still works')
    return Decimal(shared) / SATS, Decimal(wages) / SATS


def _start(user, company, quib):
    from Exchange import work
    return work.start(user, company, quib, 'work')


def growth(floor, company):
    """Shareholders vote for growth, and the company buys from an ordinary order."""
    from Exchange.models import Purchase
    world = floor.world
    for account in (world.operator, world.seller, world.buyer):
        world.post(account, 'exchange_vote', {'growth': '100'}, (company.pk,), expect='Your vote is in')
    floor.order(world.operator, 'sell', '2', '400')
    world.post(world.seller, 'exchange_trade', {'side': 'buy', 'quantity': '200'}, (company.pk,), expect='You bought')
    world.mine()
    world.post(world.buyer, 'exchange_trade', {'side': 'buy', 'quantity': '200'}, (company.pk,), expect='You bought')
    world.mine()
    order = floor.order(world.buyer, 'sell', '2', '1.5')
    before = floor.held(world.buyer)
    floor.earnings_day(company)
    purchase = Purchase.objects.get()
    order.refresh_from_db()
    check(purchase.action.status in ('sent', 'confirmed') and order.status == 'filled', 'the company bought nothing')
    check(floor.held(world.buyer) - before >= 3, 'the seller did not get the price')
    outputs = floor.node.rpc('getrawtransaction', purchase.action.txid, True)['vout']
    bought = [one['scriptPubKey']['asset']['amount'] for one in outputs if 'asset' in one['scriptPubKey'] and one['scriptPubKey']['addresses'] == [company.vault.address]]
    check(bought == [Decimal('1.5')], f'the company bought {bought}')
    return purchase


def taking_over(floor, company):
    from Exchange.models import Notice
    world = floor.world
    spare = floor.held(world.operator, COIN)
    # All but a little goes to the seller.
    world.send_asset(world.operator, world.seller, COIN, spare - 100)
    world.mine()
    floor.look(company)
    check(Notice.objects.filter(user=world.operator.user, key__startswith='most').exists(), 'the creator was not told')
    check('exchange-notice' in world.page(world.operator, 'exchange'), 'the notice is not on the page')
    floor.earnings_day(company)
    # The average of the new term decides, so it can take one more.
    floor.look(company)
    floor.earnings_day(company)
    check(company.manager_id == world.seller.user.pk and company.founder_id == world.operator.user.pk, 'the company was not taken over')
    check(floor.held(world.operator, f'{COIN}!') == 1, 'the coin was taken from its creator')
    world.post(world.seller, 'exchange_decide', {'about': 'New', **TERMS, 'fee': '0'}, (company.pk, 'terms'), expect='Saved')
    world.post(world.seller, 'exchange_decide', {}, (company.pk, 'step-down'), expect='You gave the company back')
    world.post(world.seller, 'exchange_decide', {}, (company.pk, 'step-up'), expect='you run the company again')
    floor.look(company)
    floor.earnings_day(company)
    check(company.terms['fee'] == '1', 'terms of somebody who gave the company back started')
    world.post(world.seller, 'exchange_decide', {'about': 'New', **TERMS, 'fee': '2'}, (company.pk, 'terms'), expect='Saved')
    floor.look(company)
    floor.earnings_day(company)
    check(company.manager_id == world.seller.user.pk and company.terms['fee'] == '2', 'the new terms did not start')


def more_and_handing_over(floor, company):
    from Exchange.models import Handover, Notice
    world = floor.world
    supply = Decimal(str(floor.node.rpc('getassetdata', COIN)['amount']))
    world.post(world.seller, 'exchange_more', {'amount': '50', 'typed': COIN, **PASSWORD}, (company.pk,), expect='administrator token')
    world.post(world.operator, 'exchange_more', {'amount': '50', 'typed': COIN, **PASSWORD}, (company.pk,), expect='on their way')
    world.confirm('exchange_more')
    check(Decimal(str(floor.node.rpc('getassetdata', COIN)['amount'])) == supply + 50, 'no more were made')
    check(floor.held(world.operator, f'{COIN}!') == 1, 'the administrator token did not come back')
    check(Notice.objects.filter(user=world.seller.user, key__startswith='more').exists(), 'the shareholders were not told')
    world.post(world.operator, 'exchange_hand_over', {'address': world.seller.address, 'typed': 'no', **PASSWORD}, (company.pk,), expect='to confirm')
    world.post(world.operator, 'exchange_hand_over', {'address': world.seller.address, 'typed': COIN, **PASSWORD}, (company.pk,), expect='You handed')
    world.confirm('exchange_handover')
    check((floor.held(world.seller, f'{COIN}!'), floor.held(world.operator, f'{COIN}!')) == (1, 0), 'the token did not move')
    company.refresh_from_db()
    check(company.founder_id == world.seller.user.pk and Handover.objects.count() == 1, 'the new owner is not the founder')


def betting(floor, company):
    """Borrow, sell, buy back cheaper, pay back."""
    from Exchange.models import Bet
    from Frontier.house.models import LendingMarket, Loan
    world = floor.world
    prices = {'EVR': Decimal(1), COIN: Decimal(2)}
    with patch('Frontier.house.lending._price', side_effect=lambda coin, market=None: prices[coin]), \
            patch('Frontier.house.lending._price_range', side_effect=lambda coin, market=None: (prices[coin], prices[coin])):
        form = {'coin': COIN, 'step': 'confirm', **{name: LendingMarket._meta.get_field(name).default for name in (
            'base_rate', 'optimal_use', 'slope_low', 'slope_high', 'borrow_limit', 'liquidation_limit', 'liquidation_bonus',
        )}}
        if not LendingMarket.objects.filter(coin=COIN, is_open=True).exists():
            world.post(world.operator, 'open_lending_market', form, expect='The lending pot is being made')
            world.confirm('lending_open')
        market = LendingMarket.objects.get(coin=COIN, is_open=True)
        from Frontier.house import lending
        lending.deposit(world.seller.user, market, Decimal(500))
        world.mine()
        from Practice.actions import refresh_actions
        refresh_actions(limit=1000)
        quote = {'amount': '100', 'locked': '400'}
        check('Borrow the coins' in world.page(world.buyer, 'exchange_fall', (company.pk,), quote), 'the terms are not shown')
        world.post(world.buyer, 'exchange_fall', {**quote, 'most_rate': '100'}, (company.pk,), expect='You borrowed 100')
        bet = Bet.objects.get()
        world.post(world.buyer, 'exchange_bet_step', {'step': 'sell'}, (bet.pk,), expect='moved on')
        world.confirm('borrow')
        floor.order(world.seller, 'buy', '2', '100')
        world.post(world.buyer, 'exchange_bet_step', {'step': 'sell'}, (bet.pk,), expect='You sold 100')
        world.mine()
        prices[COIN] = Decimal(1)
        floor.order(world.seller, 'sell', '1', '200')
        shown = world.page(world.buyer, 'exchange_company', (company.pk,))
        check('You win' in shown, 'the page does not say that the bet is winning')
        world.post(world.buyer, 'exchange_bet_step', {'step': 'buy'}, (bet.pk,), expect='back for')
        world.mine()
        world.post(world.buyer, 'exchange_bet_step', {'step': 'repay'}, (bet.pk,), expect='You paid the loan back')
        world.confirm('repay')
        bet.refresh_from_db()
        check(bet.loan.status == Loan.STATUS_REPAID and bet.got_evr == 196, f'the bet ended as {bet.loan.status} with {bet.got_evr}')
        return bet.got_evr - bet.paid_evr


def last_day(floor, company):
    world = floor.world
    world.post(world.seller, 'exchange_decide', {}, (company.pk, 'close'), expect='closes on the next')
    floor.earnings_day(company)
    check(company.status == 'closed', 'the company did not close')
    check(floor.vault(company) < 1, f'{floor.vault(company)} EVR stayed behind')
    world.page(world.buyer, 'exchange_company', (company.pk,))


def run(world):
    from Practice.models import ChainAction
    from Quibloom import coin as quib_coin
    from Wallet.models import AssetCreationRequest
    world.set_up_practice()
    floor = Floor(world)
    world.issue(AssetCreationRequest.KIND_MAIN, COIN, quantity='100000', units=2, reissuable=True)
    for account in (world.seller, world.buyer):
        world.send_asset(world.operator, account, COIN, Decimal(20000))
        world.mine()
    with patch('Quibloom.fund.look'):
        garden = quib_coin.create_garden(world.operator.user, title='Exchange Meadow', coin_choice='existing', coin=COIN, deposit='300', options=values())
        world.confirm('quibloom_open')
        play = Play(world, quib_coin.refresh_garden(garden))
        company = founding(floor)
        check('Exchange Meadow' in world.page(world.buyer, 'exchange_company', (company.pk,)), 'the page does not say what the coin is for')
        trading(floor, company)
        dividend, wages = workers_and_dividends(floor, company, play)
        growth(floor, company)
        taking_over(floor, company)
        more_and_handing_over(floor, company)
        won = betting(floor, company)
        last_day(floor, company)
    world.mine()
    from Practice.actions import refresh_actions
    refresh_actions(limit=1000)
    stuck = ChainAction.objects.filter(kind__startswith='exchange', status__in=('sending', 'sent', 'failed'))
    check(not stuck.exists(), f'these did not go through: {list(stuck)}')
    return f'first earnings day paid {dividend} EVR to shareholders and {wages} to the quib; the bet on a fall won {won.normalize():f} EVR'
