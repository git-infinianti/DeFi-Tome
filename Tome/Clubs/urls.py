from django.urls import path

from . import views

urlpatterns = [
    path('', views.home, name='clubs'),
    path('new/', views.new, name='club_new'),
    path('coins/', views.coins, name='member_coins'),
    path('coins/<str:coin>/', views.coin, name='member_coin'),
    path('<str:ref>/', views.club, name='club'),
    path('<str:ref>/manage/', views.manage, name='club_manage'),
]
