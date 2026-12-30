from Tome.rpc_client import clear_active_network_mode, set_active_network_mode

from .networks import site_network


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
