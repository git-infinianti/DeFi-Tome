"""Every casino lives on one Evrmore network, and all it does happens there."""
from functools import wraps

from Tome.rpc_client import get_current_network_mode, using_network_mode

from .models import House


def on_its_network(function):
    """Run it on the network of the casino among its arguments, or on the one in use when there is none."""
    @wraps(function)
    def run(*args, **kwargs):
        house = next((value for value in (*args, *kwargs.values()) if isinstance(value, House)), None)
        with using_network_mode(house.network_mode if house else get_current_network_mode()):
            return function(*args, **kwargs)
    return run
