"""The Counting House of Quib Frontier: token pools, lending, savings and prices on the Evrmore network.

Unlike the market, savings and loans inside a town, everything here is an Evrmore asset or transaction: pool shares, lending
receipts, loan tickets, savings certificates and price channels. They are the same as they were in the practice area, whose
pages these were. Its old addresses lead here (DeFi/urls.py).
"""
from django.urls import path

from Frontier.house import lending_views, pool_views, price_views, savings_views
from Frontier.house import views as house_views

urlpatterns = [
    path('', house_views.testnet_home, name='testnet_home'),
    path('setup/', house_views.practice_setup, name='practice_setup'),
    path('history/', house_views.transactions, name='transactions'),
    path('pools/open/', pool_views.open_pool, name='open_pool'),
    path('swap/', pool_views.swap, name='swap'),
    path('liquidity/', pool_views.liquidity, name='liquidity'),
    path('claim-fees/', pool_views.claim_fees, name='claim_fees'),
    path('prices/', price_views.price_feeds, name='price_feeds'),
    path('prices/report/', price_views.submit_price, name='submit_price'),
    path('prices/sources/', price_views.manage_oracle, name='manage_oracle'),
    path('prices/history/<path:coin>/', price_views.price_history, name='price_history'),
    path('lending/', lending_views.lending_home, name='lending_home'),
    path('lending/open/', lending_views.open_market, name='open_lending_market'),
    path('lending/liquidate/<str:loan_id>/', lending_views.liquidate_loan, name='liquidate_loan'),
    path('lending/deposit/', lending_views.deposit_funds, name='deposit_funds'),
    path('lending/borrow/', lending_views.borrow_funds, name='borrow_funds'),
    path('lending/repay/', lending_views.repay_loan, name='repay_loan'),
    path('lending/withdraw/', lending_views.withdraw_deposit, name='withdraw_deposit'),
    path('lending/manage/', lending_views.manage_positions, name='manage_positions'),
    path('savings/', savings_views.rates_marketplace, name='rates_marketplace'),
    path('savings/open/', savings_views.open_desk, name='open_savings_desk'),
    path('savings/fund/', savings_views.fund_desk, name='fund_savings_desk'),
    path('savings/fixed/', savings_views.purchase_fixed_bond, name='purchase_fixed_bond'),
    path('savings/changing/', savings_views.open_variable_savings, name='open_variable_savings'),
    path('savings/redeem/<str:bond_id>/', savings_views.redeem_bond, name='redeem_bond'),
    path('savings/withdraw/<str:market_id>/', savings_views.withdraw_variable_savings, name='withdraw_variable_savings'),
]
