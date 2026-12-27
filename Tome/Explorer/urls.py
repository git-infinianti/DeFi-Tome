from django.urls import path
from . import views

urlpatterns = [
    path('', views.explorer, name='explorer'),
    path('block/<int:height>/', views.block_detail, name='block_detail'),
    path('tx/<str:txid>/', views.transaction_detail, name='transaction_detail'),
    path('asset/<path:asset_name>/', views.asset_detail, name='explorer_asset_detail'),
]
