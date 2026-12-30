from django.http import JsonResponse
from django.shortcuts import render

from Tome.rpc_client import clear_active_network_mode, set_active_network_mode

from .networks import site_network
from .test_only import closed_part, unfinished


class SiteNetworkMiddleware:
    """Run every request on the network the site is on, and keep test-only parts off the main network."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Read once, so that a request ends on the network it started on.
        request.site_network = site_network()
        set_active_network_mode(request.site_network)
        try:
            return self.get_response(request)
        finally:
            clear_active_network_mode()

    def process_view(self, request, view, view_args, view_kwargs):
        part = closed_part(request, view, view_kwargs)
        if part is None:
            return None
        if 'text/html' not in request.headers.get('Accept', 'text/html'):
            return JsonResponse({'error': f'{part} is closed while this site is on Mainnet.'}, status=409)
        return render(request, 'site/test_only.html', {'part': part, 'unfinished': unfinished(request.user)}, status=409)
