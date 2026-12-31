from django.urls import path

from . import api, views

urlpatterns = [
    path('<int:land_id>/', views.page, name='frontier'),
    path('<int:land_id>/game/', views.frame, name='frontier_frame'),
    path('<int:land_id>/api/state/', api.state, name='frontier_state'),
    path('<int:land_id>/api/act/', api.act, name='frontier_act'),
    path('quib/<int:quib_id>.png', views.picture, name='frontier_picture'),
]
