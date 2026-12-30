from django.urls import path

from . import views

urlpatterns = [
    path('new/', views.new_table, name='poker_new'),
    path('new/casino/<int:house_id>/', views.new_house_table, name='poker_new_house'),
    path('<int:table_id>/', views.table, name='poker_table'),
    path('<int:table_id>/state/', views.state, name='poker_state'),
    path('<int:table_id>/join/', views.join, name='poker_join'),
    path('<int:table_id>/leave/', views.leave, name='poker_leave'),
    path('<int:table_id>/close/', views.close, name='poker_close'),
    path('<int:table_id>/start/', views.start, name='poker_start'),
    path('<int:table_id>/act/', views.act, name='poker_act'),
    path('<int:table_id>/back/', views.back, name='poker_back'),
    path('<int:table_id>/hands/<int:number>/', views.hand, name='poker_hand'),
]
