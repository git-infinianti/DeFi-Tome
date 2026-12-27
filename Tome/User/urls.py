from django.urls import path
from django.views.generic import RedirectView
from . import social_views, views
urlpatterns = [
    path('register/', views.register, name='register'),
    path('login/', views.login, name='login'),
    path('wallet-login/', views.wallet_login, name='wallet_login'),
    path('wallet-authentication/', views.manage_evrmore_wallet_authentication, name='evrmore_wallet_authentication'),
    path('home/', RedirectView.as_view(pattern_name='home', permanent=True), name='legacy_home'),
    path('social/finish/', social_views.social_signup, name='social_signup'),
    path('social/<slug:provider_key>/start/', social_views.social_start, name='social_start'),
    path('social/<slug:provider_key>/callback/', social_views.social_callback, name='social_callback'),
    path('social/<slug:provider_key>/disconnect/', social_views.social_disconnect, name='social_disconnect'),
    path('logout/', views.logout, name='logout'),
    path('verify-email/<uuid:token>/', views.verify_email, name='verify_email'),
]  