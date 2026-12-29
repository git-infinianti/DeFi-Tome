from django.urls import path

from . import api, views

urlpatterns = [
    path('manage/', views.manage, name='quibloom_manage'),
    path('manage/new/', views.create, name='quibloom_create'),
    path('manage/<int:garden_id>/', views.manage_garden, name='quibloom_manage_garden'),
    path('proof/<int:payout_id>/', views.proof, name='quibloom_proof'),
    path('<int:garden_id>/', views.play, name='quibloom'),
    path('<int:garden_id>/frame/', views.frame, name='quibloom_frame'),
    path('<int:garden_id>/wallet/', views.wallet, name='quibloom_wallet'),
    path('<int:garden_id>/collect/', views.collect, name='quibloom_collect'),
    path('<int:garden_id>/buy/', views.buy, name='quibloom_buy'),
    path('<int:garden_id>/coin/', views.coin_page, name='quibloom_coin'),
    path('<int:garden_id>/api/state/', api.state, name='quibloom_state'),
    path('<int:garden_id>/api/act/', api.act, name='quibloom_act'),
]
