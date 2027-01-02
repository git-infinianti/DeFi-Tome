from Tome.rpc_client import get_active_network_mode

from .models import UserProfile
from .evr_price import for_request


def theme_context(request):
    """Add the theme, and which network the site is on, to all template contexts"""
    network_mode = getattr(request, 'site_network', None) or get_active_network_mode()
    network = {
        'user_network_mode': network_mode,
        'evr_market_reference': for_request(request),
        'user_network_display': 'Mainnet' if network_mode == 'mainnet' else 'Testnet',
    }
    if request.user.is_authenticated:
        # Use get_or_create to safely handle concurrent requests
        user_profile, created = UserProfile.objects.get_or_create(user=request.user)
        return {
            'user_theme': user_profile.theme,
            **network,
        }
    return {
        'user_theme': 'default',
        **network,
    }
