from django.urls import path

from . import views

urlpatterns = [
    path('stats/', views.stats, name='casino_stats'),
    path('stats/limit/', views.save_limit, name='casino_save_limit'),
    path('stats/break/', views.start_break, name='casino_start_break'),
    path('leaderboard/', views.leaderboard, name='casino_leaderboard'),
    path('leaderboard/visibility/', views.set_visibility, name='casino_visibility'),
]
