from django.urls import path

from . import api, badges, caravans, guarding, manage, views

urlpatterns = [
    path('manage/', manage.manage, name='frontier_manage'),
    path('manage/new/', manage.create, name='frontier_create'),
    path('manage/<int:land_id>/', manage.manage_land, name='frontier_manage_land'),
    path('manage/<int:land_id>/go-on/', manage.go_on, name='frontier_go_on'),
    path('manage/<int:land_id>/give-up/', manage.give_up, name='frontier_give_up'),
    path('manage/<int:land_id>/supply/', manage.supply, name='frontier_supply'),
    path('manage/<int:land_id>/pause/', manage.set_paused, name='frontier_pause'),
    path('manage/<int:land_id>/share/', guarding.share, name='frontier_share'),
    path('manage/guard/', guarding.offer, name='frontier_guard'),
    path('manage/guard/<int:keeping_id>/again/', guarding.check_again, name='frontier_guard_again'),
    path('<int:land_id>/', views.page, name='frontier'),
    path('<int:land_id>/record/', guarding.record, name='frontier_record'),
    path('<int:land_id>/record/file/', guarding.record_file, name='frontier_record_file'),
    path('<int:land_id>/game/', views.frame, name='frontier_frame'),
    path('<int:land_id>/guild/', badges.page, name='frontier_guild'),
    path('<int:land_id>/how/', views.how, name='frontier_how'),
    path('<int:land_id>/wharf/', views.wharf_page, name='frontier_wharf'),
    path('<int:land_id>/wharf/bring/', views.bring, name='frontier_bring'),
    path('<int:land_id>/wharf/take/', views.take, name='frontier_take'),
    path('<int:land_id>/wharf/quib-in/', views.settle, name='frontier_settle'),
    path('<int:land_id>/wharf/quib-out/', views.leave, name='frontier_leave'),
    path('<int:land_id>/caravan/', caravans.page, name='frontier_caravan'),
    path('<int:land_id>/caravan/load/', caravans.load, name='frontier_caravan_load'),
    path('<int:land_id>/caravan/offer/', caravans.offer, name='frontier_caravan_offer'),
    path('<int:land_id>/api/state/', api.state, name='frontier_state'),
    path('<int:land_id>/api/act/', api.act, name='frontier_act'),
    path('statement/<int:shipment_id>/', views.statement, name='frontier_statement'),
    path('quib/<int:quib_id>.png', views.picture, name='frontier_picture'),
]
