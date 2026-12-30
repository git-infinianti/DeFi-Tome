from django.urls import include, path
from Listings import views as listing_views
from Practice import lending_views, pool_views, price_views, savings_views
from Practice import views as practice_views
from . import views

urlpatterns = [
    path('testnet/', practice_views.testnet_home, name='testnet_home'),
    path('testnet/setup/', practice_views.practice_setup, name='practice_setup'),
    path('testnet/pools/open/', pool_views.open_pool, name='open_pool'),
    path('testnet/swap/', pool_views.swap, name='swap'),
    path('testnet/liquidity/', pool_views.liquidity, name='liquidity'),
    path('testnet/transactions/', practice_views.transactions, name='transactions'),
    path('testnet/claim-fees/', pool_views.claim_fees, name='claim_fees'),
    path('p2p/create/', listing_views.create_listing, name='create_listing'),
    path('p2p/create/', listing_views.create_listing, name='create_swap_offer'),
    path('p2p/create/coin-step/', listing_views.settlement_token_step, name='settlement_token_step'),
    path('p2p/create/<int:listing_id>/', views.create_swap_offer, name='create_swap_offer_for_listing'),
    path('p2p/accept/<int:offer_id>/', views.accept_swap_offer, name='accept_swap_offer'),
    path('p2p/shared/<int:shared_id>/', views.accept_shared_swap, name='accept_shared_swap'),
    path('p2p/cancel/<int:offer_id>/', views.cancel_swap_offer, name='cancel_swap_offer'),
    path('p2p/my-offers/', views.my_swap_offers, name='my_swap_offers'),
    path('p2p/available/', views.available_swap_offers, name='available_swap_offers'),
    path('p2p/history/', views.my_swap_history, name='my_swap_history'),
    path('p2p/dex/', include('Tome.market_urls')),
    path('oracle/price-feeds/', price_views.price_feeds, name='price_feeds'),
    path('oracle/submit-price/', price_views.submit_price, name='submit_price'),
    path('oracle/price-history/<path:coin>/', price_views.price_history, name='price_history'),
    path('oracle/manage/', price_views.manage_oracle, name='manage_oracle'),
    path('lending/', lending_views.lending_home, name='lending_home'),
    path('lending/open/', lending_views.open_market, name='open_lending_market'),
    path('lending/liquidate/<int:loan_id>/', lending_views.liquidate_loan, name='liquidate_loan'),
    path('lending/deposit/', lending_views.deposit_funds, name='deposit_funds'),
    path('lending/borrow/', lending_views.borrow_funds, name='borrow_funds'),
    path('lending/repay/', lending_views.repay_loan, name='repay_loan'),
    path('lending/withdraw/', lending_views.withdraw_deposit, name='withdraw_deposit'),
    path('lending/manage/', lending_views.manage_positions, name='manage_positions'),
    # Fixed/Variable Rate Instruments
    path('rates/', savings_views.rates_marketplace, name='rates_marketplace'),
    path('rates/open/', savings_views.open_desk, name='open_savings_desk'),
    path('rates/fund/', savings_views.fund_desk, name='fund_savings_desk'),
    path('rates/fixed-bond/purchase/', savings_views.purchase_fixed_bond, name='purchase_fixed_bond'),
    path('rates/variable-savings/open/', savings_views.open_variable_savings, name='open_variable_savings'),
    path('rates/bond/redeem/<int:bond_id>/', savings_views.redeem_bond, name='redeem_bond'),
    path('rates/savings/withdraw/<int:market_id>/', savings_views.withdraw_variable_savings, name='withdraw_variable_savings'),
]
