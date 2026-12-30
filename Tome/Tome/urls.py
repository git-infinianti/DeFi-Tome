"""
URL configuration for Tome project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include, re_path
from Casino.urls import moved_to
from Lucky import elsewhere
from User import social_views, views as user_views
from Welcome.views import welcome_pool

urlpatterns = [
    path('', user_views.home, name='home'),
    path('learn/', user_views.learn, name='learn'),
    path('terms/', user_views.terms, name='terms'),
    path('privacy/', user_views.privacy, name='privacy'),
    path('discord/role/', social_views.discord_role, name='discord_role'),
    path('admin/', admin.site.urls),
    path('user/', include('User.urls')),
    path('wallet/', include('Wallet.urls')),
    path('settings/new-accounts/', welcome_pool, name='welcome_pool'),
    path('settings/', include('Settings.urls')),
    path('announcements/', include('Announcements.urls')),
    path('arcade/elsewhere/<int:casino_id>/', elsewhere.visit, name='casino_elsewhere'),
    path('arcade/elsewhere/pay/', elsewhere.pay, name='casino_elsewhere_pay'),
    path('arcade/lucky/', include('Lucky.urls')),
    path('arcade/quibloom/', include('Quibloom.urls')),
    path('arcade/holdem/', include('Poker.urls')),
    path('arcade/', include('Casino.urls')),
    # Where these pages were before the arcade. People have saved and shared the links.
    re_path(r'^casino/(?P<rest>.*)$', moved_to('/arcade/')),
    re_path(r'^poker/(?P<rest>.+)$', moved_to('/arcade/holdem/')),
    path('companion/', include('Companion.urls')),
    path('lightning/', include('Lightning.urls')),
    path('listings/', include('Listings.urls')),
    path('explorer/', include('Explorer.urls')),
    path('api/v1/companion/', include('Companion.api_urls')),
    path('api/', include('API.urls')),
    path('defi/', include('DeFi.urls')),
    path('media/', include('Media.urls')),
]
