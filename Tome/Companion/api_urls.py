from django.urls import path

from . import api

urlpatterns = [
    path('link/', api.link, name='companion_api_link'),
    path('network/', api.network, name='companion_api_network'),
    path('unlink/', api.unlink, name='companion_api_unlink'),
    path('accounts/<str:discord_user_id>/', api.account, name='companion_api_account'),
    path('offers/', api.offers, name='companion_api_offers'),
    path('markets/', api.markets, name='companion_api_markets'),
    path('bitcoin-offers/', api.bitcoin_offers, name='companion_api_bitcoin_offers'),
    path('leaderboard/', api.leaderboard, name='companion_api_leaderboard'),
    path('announcements/', api.announcements, name='companion_api_announcements'),
    path('announcements/deliveries/', api.deliveries, name='companion_api_deliveries'),
    path('announcements/delivered/', api.delivered, name='companion_api_delivered'),
]
