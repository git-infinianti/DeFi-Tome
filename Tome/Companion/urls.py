from django.urls import path

from . import views

urlpatterns = [
    path('', views.companion, name='companion'),
    path('code/', views.create_code, name='companion_create_code'),
    path('disconnect/', views.disconnect, name='companion_disconnect'),
]
