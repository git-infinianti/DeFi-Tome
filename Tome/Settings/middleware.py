from django.shortcuts import render

from Tome.rpc_client import clear_active_network_mode, set_active_network_mode

from .networks import site_network

# Forms that mean the same on both networks, or that belong to something with a network of its own.
EITHER_NETWORK = {
    'change_network_mode', 'login', 'logout', 'register',
    'poker_act', 'poker_back', 'poker_leave', 'poker_close', 'dec_poker_instance',
    'lightning_purchase', 'lightning_purchase_status', 'lightning_purchase_cancel', 'lightning_end', 'lightning_payout',
}


class SiteNetworkMiddleware:
    """Run every request on the network the site is on."""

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
        # site.js adds the network a form was opened on. Someone who agreed to send test coins has
        # not agreed to send real ones.
        opened_on = request.POST.get('page_network') if request.method == 'POST' else None
        if opened_on and opened_on != request.site_network and request.resolver_match.url_name not in EITHER_NETWORK:
            return render(request, 'site/network_moved.html', status=409)
        return None
