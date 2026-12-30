from django.urls import path, re_path
from django.views.generic import RedirectView
from Casino.urls import moved_to
from . import views

urlpatterns = [
    # Legacy listing URLs retained as compatibility redirects.
    path('', RedirectView.as_view(pattern_name='available_swap_offers', permanent=True), name='listings'),
    path('create/', RedirectView.as_view(pattern_name='create_listing', permanent=True), name='legacy_create_listing'),
    path('listing/<int:listing_id>/', views.listing_detail, name='listing_detail'),
    path('markets/', RedirectView.as_view(pattern_name='markets', permanent=True), name='legacy_markets'),
    path('dex/', RedirectView.as_view(pattern_name='markets', permanent=True), name='legacy_dex_orderbook'),
    path('dex/pair-balances/<int:pair_id>/', views.market_pair_balances),
    path('dex/limit-order/', views.place_limit_order),
    path('dex/market-order/', views.place_market_order),
    path('dex/stop-loss-order/', views.place_stop_loss_order),
    path('dex/cancel-order/<int:order_id>/', views.cancel_order),
    path('dex/cancel-stop-loss/<int:order_id>/', views.cancel_stop_loss),
    path('dex/my-orders/', RedirectView.as_view(pattern_name='my_orders', permanent=True)),
    # Markets and orders on other copies of DeFi Tome.
    path('shared/<slug:slug>/', views.shared_market, name='shared_market'),
    path('shared/<slug:slug>/balances/', views.shared_market_balances, name='shared_market_balances'),
    path('shared/<slug:slug>/limit-order/', views.shared_market_limit_order, name='shared_market_limit_order'),
    path('shared/<slug:slug>/best-offer/', views.shared_market_best_offer, name='shared_market_best_offer'),
    path('shared/order/<int:order_id>/', views.take_shared_order, name='take_shared_order'),
    path('shared/trade/<int:trade_id>/withdraw/', views.withdraw_shared_trade, name='withdraw_shared_trade'),
    # The card games moved to the arcade.
    path('dec/', moved_to('/arcade/')),
    path('dec/admin/', moved_to('/arcade/admin/')),
    re_path(r'^dec/(?P<rest>.+)$', moved_to('/arcade/dealer/')),
]
