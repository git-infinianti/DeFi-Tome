from django.urls import path

from . import views

urlpatterns = [
    path('', views.feed, name='announcements'),
    path('new/', views.create, name='announcement_create'),
    path('follow/', views.set_follow, name='announcement_follow'),
]
