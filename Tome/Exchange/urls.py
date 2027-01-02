from django.urls import path

from . import views

urlpatterns = [
    path('', views.home, name='exchange'),
    path('how/', views.how, name='exchange_how'),
    path('found/', views.found, name='exchange_found'),
    path('basket/', views.basket, name='exchange_basket'),
    path('jobs/<int:job_id>/stop/', views.stop_job, name='exchange_stop'),
    path('jobs/<int:job_id>/lunch/', views.lunch, name='exchange_lunch'),
    path('bets/<int:bet_id>/', views.bet_step, name='exchange_bet_step'),
    path('notices/<int:notice_id>/', views.close_notice, name='exchange_notice'),
    path('<int:company_id>/', views.company, name='exchange_company'),
    path('<int:company_id>/trade/', views.trade_coin, name='exchange_trade'),
    path('<int:company_id>/job/', views.start_job, name='exchange_job'),
    path('<int:company_id>/fund-wages/', views.fund_wages, name='exchange_fund_wages'),
    path('<int:company_id>/vote/', views.vote, name='exchange_vote'),
    path('<int:company_id>/fall/', views.fall, name='exchange_fall'),
    path('<int:company_id>/run/', views.run, name='exchange_run'),
    path('<int:company_id>/run/more/', views.more, name='exchange_more'),
    path('<int:company_id>/run/hand-over/', views.hand_over, name='exchange_hand_over'),
    path('<int:company_id>/run/<slug:what>/', views.decide, name='exchange_decide'),
]
