"""A network without a node, for companies: the small ledger of Quibloom's and Frontier's tests. Not a test itself."""
from decimal import Decimal
from itertools import count
from unittest.mock import patch

from Exchange import companies, earnings
from Exchange.models import Company, Term
from Frontier.tests.network import NetworkCase
from Listings.models import LimitOrder, TradingPair
from Listings.views import _sync_order_balance_lock
from Chain.chain import EVR, Party, to_amount, to_sats
from Wallet.models import UserWallet, WalletAddress

APPLES = 'APPLES'
TERMS = {'fee': '1', 'workers': '40', 'lunch': '10', 'days': '7', 'weekly_payroll': '0'}


class ExchangeCase(NetworkCase):
    """staff made APPLES and can start its company, for the founding fee. anna and ben trade. The market moves the ledger as its transactions would."""

    def setUp(self):
        super().setUp()
        self.settled = count(1)
        for user in (self.staff, self.anna, self.ben):
            self.wallet_for(user)
        self.ledger['staff', f'{APPLES}!'] = to_sats(1)
        # A company can only have a coin that more can be made of, whose metadata can change.
        self.reissuable.add(APPLES)
        self.ledger['anna', EVR] = self.ledger['ben', EVR] = to_sats(500)

        def wallet(user):
            return Party({user.username: 'key'}, user.username)

        def own(user):
            return [user.username]
        for target, stand_in in {
            'Exchange.earnings.call': self.call, 'Exchange.earnings.spendable_outputs': self.outputs, 'Exchange.earnings._resolve_burn_address': lambda key: 'burn',
            'Exchange.companies.call': self.call, 'Exchange.companies.user_addresses': own, 'Exchange.companies.user_party': wallet,
            'Exchange.founding.new_vault': lambda: self.address(f'company{next(self.addresses)}'), 'Exchange.companies.held_coins': self.coins_of,
            'Exchange.founding.user_party': wallet, 'Exchange.founding.call': self.call, 'Exchange.founding.tolls_work': lambda: False,
            'Exchange.founding.store_asset_metadata': self.store, 'Exchange.founding.fetch_metadata_json': lambda cid: self.published[cid],
            'Exchange.work.call': self.call, 'Exchange.work.user_addresses': own, 'Exchange.work.user_party': wallet,
            'Exchange.trade.user_addresses': own, 'Exchange.views.user_addresses': own,
            'Listings.views._settle_market_fill': self.settle, 'Listings.views._derive_user_wif_for_address': lambda user, address: 'key',
            'Listings.views._get_verified_available_token_balance': lambda user, token, *args, **kwargs: self.held(user.username, token),
            'Listings.views.get_asset_units': lambda name, *args, **kwargs: self.units.get(name, 8),
            'Wallet.asset_units.rpc_client.get_asset_data': lambda name, *args, **kwargs: {'units': self.units.get(name, 8)},
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def wallet_for(self, user):
        wallet = UserWallet.objects.create(user=user, name=user.username, entropy='00' * 16)
        return WalletAddress.objects.create(wallet=wallet, network_mode='testnet', address=user.username, wif='key', account=0, index=0, is_change=False)

    def call(self, method, *args):
        if method == 'getbestblockhash':
            return 'ab' * 32
        if method == 'listaddressesbyasset':
            return {address: to_amount(sats) for (address, name), sats in self.ledger.items() if name == args[0] and sats}
        if method == 'getaddressbalance':
            return [{'assetName': name, 'balance': sats} for (address, name), sats in self.ledger.items() if address in args[0]['addresses']]
        return super().call(method, *args)

    def settle(self, pair, buyer, seller, quantity, price, cut_address=None, cut_evr=Decimal(0), seller_pays_cut=False):
        total = to_sats(quantity * price)
        cut = to_sats(cut_evr)
        self.add(buyer.username, EVR, -total - (0 if seller_pays_cut else cut))
        self.add(seller.username, EVR, total - (cut if seller_pays_cut else 0))
        if cut:
            self.add(cut_address, EVR, cut)
        self.add(seller.username, pair.base_token, -to_sats(quantity))
        self.add(buyer.username, pair.base_token, to_sats(quantity))
        return f'f{next(self.settled):063x}'

    # ---------- Helpers ----------

    def found(self, coin=APPLES, title='Apple Orchard', **terms):
        """Started, and its transaction in a block."""
        company = companies.found(self.staff, coin, title, 'Food for pets', Company.FARM, {**TERMS, **terms})
        self.confirm()
        self.payers.clear()
        return company

    def offer(self, user, side, price, quantity, coin=APPLES):
        order = LimitOrder.objects.create(
            user=user, trading_pair=TradingPair.objects.get(base_token=coin, network_mode='testnet'), side=side, price=Decimal(price), quantity=Decimal(quantity),
        )
        _sync_order_balance_lock(order)
        return order

    def look(self, company):
        Term.objects.filter(company=company, ended_at=None).update(next_look_at='2020-01-01T00:00Z')
        company.refresh_from_db()
        self.assertTrue(earnings.look(company))

    def end_term(self, company):
        """The earnings day comes now."""
        self.wait(hours=1)
        Term.objects.filter(company=company, ended_at=None).update(ends_at='2020-01-08T00:00Z')
        company.refresh_from_db()
        earnings.refresh(company)
        company.refresh_from_db()
        return company.company_terms.exclude(ended_at=None).first()
