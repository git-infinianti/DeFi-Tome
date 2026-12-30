from django.urls import path

from . import bitcoin_views, views

urlpatterns = [
    path('', views.home, name='lightning_home'),
    path('buy/<str:token>/', views.offer, name='lightning_offer'),
    path('buy/<str:token>/total/', views.offer_total, name='lightning_offer_total'),
    path('buy/<str:token>/end/', views.end_listing, name='lightning_end'),
    path('buy/<str:token>/share/', views.share_listing, name='lightning_share'),
    path('shared/<str:offer_id>/', views.shared_offer, name='lightning_shared_offer'),
    path('shared/<str:offer_id>/total/', views.shared_offer_total, name='lightning_shared_offer_total'),
    path('purchase/<str:token>/', views.purchase, name='lightning_purchase'),
    path('purchase/<str:token>/status/', views.purchase_status, name='lightning_purchase_status'),
    path('purchase/<str:token>/cancel/', views.cancel_purchase, name='lightning_purchase_cancel'),
    path('sell/', views.sell, name='lightning_sell'),
    path('node/', views.node, name='lightning_node'),
    path('node/remove/', views.remove_node, name='lightning_node_remove'),
    path('payout/', views.payout, name='lightning_payout'),
    path('mine/', views.mine, name='lightning_mine'),
    path('wallet/', bitcoin_views.wallet, name='lightning_bitcoin'),
    path('wallet/card/', bitcoin_views.card, name='lightning_bitcoin_card'),
    path('wallet/to-node/', bitcoin_views.to_node, name='lightning_bitcoin_to_node'),
]
