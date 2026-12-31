"""The pages of Quib Frontier. The game itself is games/frontier, shown in frame()."""
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import cache_control, never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from Practice.page import practice_view
from Quibloom import art
from Quibloom.models import Quib

from .api import _land
from .residents import is_grown


@require_GET
@never_cache
@practice_view
def page(request, land_id):
    return render(request, 'frontier/play.html', {'land': _land(land_id)})


@require_GET
@never_cache
@ensure_csrf_cookie
@xframe_options_sameorigin
def frame(request, land_id):
    land = _land(land_id)
    urls = {name: reverse(f'frontier_{name}', args=[land.pk]) for name in ('state', 'act')}
    # Other pages of the site that the game can open. site.go('wharf').
    pages = {'wharf': reverse('frontier', args=[land.pk]), 'login': f'{reverse("login")}?next={reverse("frontier", args=[land.pk])}'}
    return render(request, 'frontier/frame.html', {'land': land, 'site': {'urls': urls, 'pages': pages}})


@require_GET
@cache_control(public=True, max_age=86_400)
def picture(request, quib_id):
    """A grown quib without a background, 48 pixels wide or so, for the town."""
    quib = get_object_or_404(Quib.objects.exclude(status__in=Quib.UNPAID_STATUSES), pk=quib_id)
    form = quib.pet.get('form') if is_grown(quib) else quib.traits['kind']
    return HttpResponse(art.picture(quib.traits, form, scale=1, scene=False), content_type='image/png')
