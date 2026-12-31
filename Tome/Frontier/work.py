"""Weather, gathering and salvage."""
from .options import PERCENT, Option  # noqa: F401

OPTIONS = (
    Option('helper_power', 'Work', 'What the free helper of a new player gathers', PERCENT, 25, 0, 100,
           help='An average quib gathers 100. With 0 nobody gets a helper, and a player needs a grown quib from the start.'),
)

ACTIONS = {}


def state(turn):
    return {}


def storm_now(turn):
    """The storm that is over the town at the moment, or None."""
    return None
