"""The pages of the arcade. The app keeps its old name, Casino, because the database uses it."""
from urllib.parse import quote

from django.http import HttpResponsePermanentRedirect
from django.urls import path
from django.views.generic import RedirectView

from Listings import dec_views

from . import age, views


def moved_to(prefix):
    """Send an old address to the same page under a new prefix. Forms sent there arrive whole."""
    def view(request, rest=''):
        query = request.META.get('QUERY_STRING', '')
        return HttpResponsePermanentRedirect(
            prefix + quote(rest) + (f'?{query}' if query else ''), preserve_request=True,
        )
    return view


urlpatterns = [
    path('', dec_views.dec_poker_lobby, name='dec_poker_lobby'),
    path('admin/', dec_views.dec_poker_admin, name='dec_poker_admin'),
    # The dealer game ended, and its practice table with it. Old links still lead somewhere.
    path('dealer/practice/', RedirectView.as_view(pattern_name='dec_poker_lobby'), name='dec_poker_practice'),
    path('dealer/hands/', dec_views.dec_poker_hands, name='dec_poker_hands'),
    path('dealer/<int:instance_id>/', dec_views.dec_poker_instance, name='dec_poker_instance'),
    path('dealer/verify/<int:hand_id>/', dec_views.dec_poker_hand_verify, name='dec_poker_hand_verify'),
    path('age/', age.age, name='arcade_age'),
    path('stats/', views.stats, name='casino_stats'),
    path('stats/limit/', views.save_limit, name='casino_save_limit'),
    path('stats/break/', views.start_break, name='casino_start_break'),
    path('leaderboard/', views.leaderboard, name='casino_leaderboard'),
    path('leaderboard/visibility/', views.set_visibility, name='casino_visibility'),
]
