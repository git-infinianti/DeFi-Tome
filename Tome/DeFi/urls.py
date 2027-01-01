from django.urls import include, path, re_path
from Listings import views as listing_views
from . import views
from .moved import to_counting_house

urlpatterns = [
    # The practice area is the Counting House of Quib Frontier now. People have saved and shared the old links.
    re_path(r'^(?P<old>(?:testnet|lending|rates|oracle)(?:/.*)?)$', to_counting_house),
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
]
