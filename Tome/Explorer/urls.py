from django.urls import path

from . import api, views

urlpatterns = [
    path('', views.explorer, name='explorer'),
    path('suggest/', views.suggest, name='explorer_suggest'),
    path('blocks/', views.blocks, name='explorer_blocks'),
    path('block/<int:height>/', views.block_detail, name='block_detail'),
    path('tx/<str:txid>/', views.transaction_detail, name='transaction_detail'),
    path('waiting/', views.waiting, name='explorer_waiting'),
    path('address/<str:address>/', views.address_detail, name='explorer_address'),
    path('assets/', views.assets, name='explorer_assets'),
    path('asset/<path:asset_name>/', views.asset_detail, name='explorer_asset_detail'),
    path('network/', views.network, name='explorer_network'),
    path('tools/', views.tools, name='explorer_tools'),
    path('api/', api.guide, name='explorer_api'),
    path('api/status/', api.status, name='explorer_api_status'),
    path('api/block/<str:reference>/', api.block, name='explorer_api_block'),
    path('api/tx/<str:txid>/', api.transaction, name='explorer_api_transaction'),
    path('api/waiting/', api.waiting, name='explorer_api_waiting'),
    path('api/address/<str:address>/', api.address, name='explorer_api_address'),
    path('api/assets/', api.assets, name='explorer_api_assets'),
    path('api/asset/', api.asset, name='explorer_api_asset'),
]
