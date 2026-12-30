"""Every game lives on one Evrmore network, and all it does happens there."""
from functools import wraps

from Tome.rpc_client import get_current_network_mode, using_network_mode

from .models import Garden


def on_its_network(function):
    """Run it on the network of the game among its arguments, or on the one in use when there is no game."""
    @wraps(function)
    def run(*args, **kwargs):
        garden = next((value for value in (*args, *kwargs.values()) if isinstance(value, Garden)), None)
        with using_network_mode(garden.network_mode if garden else get_current_network_mode()):
            return function(*args, **kwargs)
    return run
