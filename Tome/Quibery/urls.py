from django.urls import path

from . import views

urlpatterns = [
    path('', views.page, name='quibery'),
    path('game/', views.frame, name='quibery_frame'),
    path('api/state/', views.state, name='quibery_state'),
    path('api/act/', views.act, name='quibery_act'),
    path('record/', views.record_json, name='quibery_record'),
    path('seal/', views.seal, name='quibery_seal'),
    path('bank/', views.bank_page, name='quibery_bank'),
    path('bank/record.json', views.bank_record, name='quibery_bank_record'),
]
