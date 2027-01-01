from django.urls import path

from . import api, passport, showcase, views

urlpatterns = [
    path('evrmore/', showcase.page, name='quib_assets'),
    path('evrmore/act/', showcase.act, name='quib_assets_act'),
    path('evrmore/marks/', showcase.wizard, name='quib_assets_marks'),
    path('manage/', views.manage, name='quibloom_manage'),
    path('manage/new/', views.create, name='quibloom_create'),
    path('manage/<int:garden_id>/', views.manage_garden, name='quibloom_manage_garden'),
    path('manage/<int:garden_id>/rules/', views.manage_rules, name='quibloom_manage_rules'),
    path('proof/<int:payout_id>/', views.proof, name='quibloom_proof'),
    path('quib/<int:quib_id>/', views.quib_page, name='quibloom_quib'),
    path('quib/<int:quib_id>/passport/', passport.page, name='quibloom_passport'),
    path('quib/<int:quib_id>/picture.png', views.quib_picture, name='quibloom_picture'),
    path('example/<int:level>.png', views.example_picture, name='quibloom_example'),
    path('<int:garden_id>/', views.play, name='quibloom'),
    path('<int:garden_id>/frame/', views.frame, name='quibloom_frame'),
    path('<int:garden_id>/wallet/', views.wallet, name='quibloom_wallet'),
    path('<int:garden_id>/collect/', views.collect, name='quibloom_collect'),
    path('<int:garden_id>/interest/', views.collect_interest, name='quibloom_interest'),
    path('<int:garden_id>/buy/', views.buy, name='quibloom_buy'),
    path('<int:garden_id>/new/', views.new_quib, name='quibloom_new'),
    path('<int:garden_id>/reroll/', views.reroll, name='quibloom_reroll'),
    path('<int:garden_id>/quibs/', views.gallery, name='quibloom_quibs'),
    path('<int:garden_id>/upkeep/', views.pay_upkeep, name='quibloom_upkeep'),
    path('<int:garden_id>/take-out/', views.take_out, name='quibloom_take_out'),
    path('<int:garden_id>/bring-in/', views.bring_in, name='quibloom_bring_in'),
    path('<int:garden_id>/swap/', views.swap, name='quibloom_swap'),
    path('<int:garden_id>/coin/', views.coin_page, name='quibloom_coin'),
    path('<int:garden_id>/api/state/', api.state, name='quibloom_state'),
    path('<int:garden_id>/api/act/', api.act, name='quibloom_act'),
]
